"""Numeric checks only. Candidate coordinates and requirement meanings come from DeepSeek."""
from itertools import combinations
from math import cos, hypot, radians, sin

from design_contract import DesignCheck, LayoutDesignReply, ProposedDesign, UnderstoodRequirement
from door_schema import get_door_clearances
from furniture_schema import Furniture, footprints_overlap, validate_furniture_layout
from layout_planner import LayoutMetrics, _layout_key, _rotation_changed, _window_centers, _window_distance, validate_layout_proposal
from spatial_commands import validate_constraints
from spatial_solver import ANGLE_TOLERANCE_DEG, BACK_ROTATION, angle_distance, check_one, corners, extents, footprint_distance, wall_gap
from window_schema import get_window_clearances
from furniture_inventory import (validate_inventory, validate_inventory_proposal, inventory_checks, kept_pose_issues, suggestion_state)
from furniture_definitions import requires_front_probe


def materialize(candidate, original):
    by_id={item.id:item for item in original}
    poses={pose.furniture_id:pose for pose in candidate.poses}
    if len(poses)!=len(candidate.poses) or set(poses)!=set(by_id):
        raise ValueError("候选必须为每件现有家具提供且只提供一次坐标，不能增删或替换家具。")
    return [Furniture.model_validate({**item.model_dump(),**poses[item.id].model_dump(exclude={"furniture_id"})}) for item in original]


def physical_issues(room, items):
    """Return explicit engineering geometry evidence to the model, not a replacement layout."""
    issues=[]
    for item in items:
        hx,hz=extents(item)
        excess={"left":max(0,-room.width_m/2-item.x_m+hx),"right":max(0,item.x_m+hx-room.width_m/2),
                "back":max(0,-room.depth_m/2-item.z_m+hz),"front":max(0,item.z_m+hz-room.depth_m/2)}
        if max(excess.values())>.0001 or item.height_m>room.height_m+.0001:
            issues.append({"code":"outside_room","furniture_ids":[item.id],"overrun_m":excess,"message":item.name+"超出房间边界或层高。"})
    for a,b in combinations(items,2):
        if footprints_overlap(a,b):
            issues.append({"code":"overlap","furniture_ids":[a.id,b.id],"centers_m":[[a.x_m,a.z_m],[b.x_m,b.z_m]],"message":a.name+"与"+b.name+"占地重叠。"})
    for zone in get_door_clearances(room.width_m,room.depth_m,room.doors):
        for item in items:
            if footprints_overlap(item,zone):
                issues.append({"code":"door_clearance","furniture_ids":[item.id],"door_id":zone.door_id,"message":item.name+"进入现有程序的门前预留区。"})
    for zone in get_window_clearances(room.width_m,room.depth_m,room.windows):
        for item in items:
            if item.height_m>zone.sill_height_m+.0001 and footprints_overlap(item,zone):
                issues.append({"code":"window_clearance","furniture_ids":[item.id],"window_id":zone.window_id,"message":item.name+"高过窗台并进入窗前预留区。"})
    # This 10cm front sample detects an immediately obstructed face; it is not a door swing/ergonomic rule.
    from design_planner import inside,region
    for item in items:
        if not requires_front_probe(item): continue
        front=region(item,forward=item.depth_m/2+.05,width=min(.45,item.width_m*.8),depth=.1)
        blocked=[other.id for other in items if other.id!=item.id and footprints_overlap(front,other)]
        if not inside(room,front) or blocked:
            angle=radians(item.rotation_deg)
            outside=[]
            for wall,axis,limit,sign in (("left",0,room.width_m/2,-1),("right",0,room.width_m/2,1),
                                         ("back",1,room.depth_m/2,-1),("front",1,room.depth_m/2,1)):
                if max(sign*point[axis] for point in corners(front))>limit+1e-7: outside.append(wall)
            issues.append({"code":"front_obstructed","furniture_ids":[item.id,*blocked],
                "pose":{"x_m":item.x_m,"z_m":item.z_m,"rotation_deg":item.rotation_deg},
                "front_direction_xz":[round(sin(angle),6),round(cos(angle),6)],
                "probe":{"center_xz_m":[round(front.x_m,6),round(front.z_m,6)],"width_m":front.width_m,"depth_m":front.depth_m,
                         "corners_xz_m":[[round(x,6),round(z,6)] for x,z in corners(front)]},
                "outside_walls":outside,"blocked_by":blocked,
                "message":item.name+"的正面使用区域紧贴墙或被家具阻挡（10厘米工程采样）。"})
    return issues


def validate_reply_references(reply, room, original, source_texts, *, operation_sources=None):
    target=validate_inventory(reply,original,source_texts,operation_sources=operation_sources)
    requirements={r.id:r for r in reply.requirements}; ids={item.id for item in target}
    new_ids={a.furniture_id for a in reply.inventory.additions}
    for r in reply.requirements:
        if not any(r.source_text in text for text in source_texts): raise ValueError("需求依据必须引用用户原话或已确认回答。")
    for q in reply.questions:
        if not any(q.source_text in text for text in source_texts): raise ValueError("追问必须对应用户原话或已确认回答。")
    for index, text in enumerate(reply.unhandled_requests):
        if not text.strip() or not any(text in source for source in source_texts):
            raise ValueError(f"unhandled_requests[{index}]须逐字复制用户输入中的连续原文，保留标点；把解释移入summary。")
    for candidate in reply.candidates:
        materialize(candidate,target)
        covered=set()
        for check in candidate.checks:
            r=requirements.get(check.requirement_id)
            if r is None or r.verification!="geometry": raise ValueError("几何检查必须关联一个有效的几何需求。")
            covered.add(r.id)
            if check.kind=="individual":
                validate_constraints([check.constraint],room,target)
                c=check.constraint
                if c.furniture_id in new_ids and (c.kind in ("keep","move") or c.kind=="rotate" and c.rotation_mode!="to"):
                    raise ValueError("新家具没有原始位置；请用绝对位置／朝向及相对关系检查，不能使用固定或相对位移。")
                if check.constraint.source_text!=r.source_text or check.constraint.strength!=r.strength:
                    raise ValueError("检查的原文和软硬级别必须与对应需求一致。")
            elif not set(check.furniture_ids)<=ids:
                raise ValueError("组合检查引用了不存在的家具。")
        if {r.id for r in reply.requirements if r.verification=="geometry"}-covered:
            raise ValueError("每套候选都必须为全部几何需求提供可计算的检查，不能仅在文字里声称满足。")


def evaluate_checks(room, original, proposed, check_specs, requirements):
    by_id={item.id:item for item in proposed}; before={item.id:item for item in original}
    reqs={r.id:r for r in requirements}
    individual=[c.constraint for c in check_specs if c.kind=="individual"]
    results=[]
    for check in check_specs:
        r=reqs[check.requirement_id]; metrics={}
        if check.kind=="individual":
            passed,detail=check_one(check.constraint,room,by_id,before,individual)
            c=check.constraint; item=by_id[c.furniture_id]
            metrics={"furniture_id":item.id,"pose":{"x_m":item.x_m,"z_m":item.z_m,"rotation_deg":item.rotation_deg}}
            if c.kind=="wall":
                target=c.distance_m if c.distance_m is not None else .05
                gap=wall_gap(room,item,c.wall)
                metrics.update(wall=c.wall,actual_wall_gap_m=round(gap,6),target_wall_gap_m=target,tolerance_m=.0001)
                detail+=f"；目标间距 {target*100:g}厘米，允许偏差 0.01厘米。"
                if c.contact=="back":
                    expected=BACK_ROTATION[c.wall]; angle_error=angle_distance(item.rotation_deg,expected)
                    metrics.update(expected_rotation_deg=expected,actual_rotation_deg=item.rotation_deg%360,
                                   rotation_error_deg=round(angle_error,6),angle_tolerance_deg=ANGLE_TOLERANCE_DEG)
                    detail+=f" 背面朝墙要求 {expected:g}°，当前 {item.rotation_deg%360:g}°，角度偏差 {angle_error:g}°（允许 {ANGLE_TOLERANCE_DEG:g}°）。"
        else:
            items=[by_id[id] for id in check.furniture_ids]
            if check.kind=="group_center":
                points=[p for item in items for p in corners(item)]
                x=(min(p[0] for p in points)+max(p[0] for p in points))/2
                z=(min(p[1] for p in points)+max(p[1] for p in points))/2
                deviation=hypot(x,z); passed=deviation<=check.tolerance_m+.0001
                metrics={"group_center_m":[round(x,6),round(z,6)],"deviation_m":round(deviation,6),"tolerance_m":check.tolerance_m}
                detail=f"整组占地外框中心偏差 {deviation*100:.1f}厘米；允许偏差 {check.tolerance_m*100:g}厘米。"
            elif check.kind=="group_compact":
                connected={items[0].id}; largest=0.
                while len(connected)<len(items):
                    gap,next_id=min((footprint_distance(a,b),b.id) for a in items if a.id in connected for b in items if b.id not in connected)
                    largest=max(largest,gap); connected.add(next_id)
                passed=largest<=check.max_gap_m+.0001
                metrics={"connecting_max_gap_m":round(largest,6),"max_gap_m":check.max_gap_m}
                detail=f"连接整组家具所需的最大占地间距 {largest*100:.1f}厘米；目标不超过 {check.max_gap_m*100:g}厘米。"
            else:
                gap=min(wall_gap(room,item,wall) for item in items for wall in ("left","right","back","front"))
                passed=gap+.0001>=check.distance_m
                metrics={"minimum_wall_gap_m":round(gap,6),"target_wall_gap_m":check.distance_m}
                detail=f"整组家具距四面墙的最小间距 {gap*100:.1f}厘米；目标至少 {check.distance_m*100:g}厘米。"
        results.append({"requirement_id":r.id,"requirement":r.description,"required":r.strength=="required","passed":passed,"detail":detail,"metrics":metrics,"source_text":r.source_text,
                        "check_spec":check.model_dump(exclude_none=True)})
    return results


def assess_reply(reply, room, original, source_texts, *, diagnostics=None, operation_sources=None):
    """All proposed coordinates are retained; local code never searches/replaces a layout."""
    validate_reply_references(reply,room,original,source_texts,operation_sources=operation_sources)
    target=validate_inventory(reply,original,source_texts,operation_sources=operation_sources)
    feedback=[]; candidates=[]; seen=set()
    for candidate in reply.candidates:
        proposed=materialize(candidate,target)
        issues=physical_issues(room,proposed)+kept_pose_issues(reply.inventory,original,proposed)
        proof=evaluate_checks(room,target,proposed,candidate.checks,reply.requirements)+inventory_checks(reply,original)
        for check in proof:
            if check["required"] and not check["passed"]:
                issues.append({"code":"requirement_not_met","requirement_id":check["requirement_id"],"message":check["requirement"]+"："+check["detail"],"metrics":check["metrics"],"check_spec":check.get("check_spec")})
        if _layout_key(proposed) in seen:
            issues.append({"code":"duplicate_layout","message":"候选坐标与另一套相同，请合并成一套或提出有实际差异的摆法。"})
        seen.add(_layout_key(proposed))
        if diagnostics is not None:
            diagnostics.append({"candidate_id":candidate.candidate_id,"physical_issues":[i for i in issues if i["code"]!="requirement_not_met"],
                                "instruction_checks":proof,"passed":not issues})
        if issues: feedback.append({"candidate_id":candidate.candidate_id,"issues":issues}); continue
        validate_inventory_proposal(room,original,target,proposed)
        desk=next((item for item in proposed if item.type=="desk"),None)
        before={i.id:i for i in original}; pairs=[(before[b.id],b) for b in proposed if b.id in before]
        metrics=LayoutMetrics(desk_to_window_center_m=_window_distance(desk,_window_centers(room)) if desk else None,
            total_move_m=sum(hypot(a.x_m-b.x_m,a.z_m-b.z_m) for a,b in pairs),
            rotated_count=sum(_rotation_changed(a,b) for a,b in pairs))
        candidates.append({"candidate_id":candidate.candidate_id,"label":candidate.label,"description":candidate.description,
            "design_goal":candidate.design_goal,"furniture":[i.model_dump() for i in proposed],"metrics":metrics.model_dump(),
            "tradeoffs":candidate.tradeoffs,"styling":candidate.styling,"instruction_checks":proof,
            "geometry_checks":[c.model_dump(exclude_none=True) for c in candidate.checks]})
    return candidates,feedback


def recheck_stored_candidate(plan,candidate):
    """Do not trust saved green checkmarks when rendering/adopting history."""
    from room_schema import Room
    room=Room.model_validate(plan["base_room"])
    original=[Furniture.model_validate(i) for i in plan.get("instruction_base_furniture",plan["base_furniture"])]
    proposed=[Furniture.model_validate(i) for i in candidate["furniture"]]
    specs=[DesignCheck.model_validate(c) for c in candidate["geometry_checks"]]
    requirements=[UnderstoodRequirement.model_validate(r) for r in plan["understanding"]]
    model_candidate=ProposedDesign(candidate_id=candidate["candidate_id"],label=candidate["label"],description=candidate["description"],
        design_goal=candidate["design_goal"],poses=[{"furniture_id":p.id,"x_m":p.x_m,"z_m":p.z_m,"rotation_deg":p.rotation_deg} for p in proposed],checks=specs)
    reply=LayoutDesignReply(status="ready",summary=plan["reason"],requirements=requirements,candidates=[model_candidate],preferred_candidate_id=model_candidate.candidate_id,
                           inventory=plan.get("inventory",{}))
    if plan.get("inventory_version"):
        hidden=suggestion_state(reply.inventory,original,plan.get("instruction_base_suppressed_suggestions",[]))
        if candidate.get("suppressed_suggestions",[])!=hidden:
            raise ValueError("所选方案的自动搭配设置与增删记录不一致，请重新生成。")
    target=validate_inventory(reply,original,plan["requirement_sources"],operation_sources=plan.get("operation_sources"))
    validate_inventory_proposal(room,original,target,proposed)
    valid,feedback=assess_reply(reply,room,original,plan["requirement_sources"],operation_sources=plan.get("operation_sources"))
    if not valid or feedback: raise ValueError("所选方案未通过空间要求或物理检查，请重新生成。")
    return valid[0]["instruction_checks"]
