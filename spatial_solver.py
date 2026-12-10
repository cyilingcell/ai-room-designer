"""Bounded, deterministic pose search and independent spatial requirement checks.

Search coordinates are engineering targets, not ergonomic/code compliance claims.
All required checks run again on stored layouts before rendering/adoption.
"""
from itertools import product
from math import cos, hypot, radians, sin

from furniture_schema import footprints_overlap, validate_furniture_layout
from layout_planner import _layout_key, _wall_poses
from spatial_commands import describe

POSITION_TOLERANCE_M = .0001
ANGLE_TOLERANCE_DEG = .05
MAX_ATTEMPTS = 120000
MAX_SOLUTIONS = 1200
VECTORS = {"left": (-1, 0), "right": (1, 0), "back": (0, -1), "front": (0, 1)}
BACK_ROTATION = {"back": 0, "left": 90, "front": 180, "right": 270}


def extents(item):
    c, s = abs(cos(radians(item.rotation_deg))), abs(sin(radians(item.rotation_deg)))
    return (c * item.width_m + s * item.depth_m) / 2, (s * item.width_m + c * item.depth_m) / 2


def angle_distance(first, second):
    return abs((first - second + 180) % 360 - 180)


def wall_gap(room, item, wall):
    hx, hz = extents(item)
    return {"left": room.width_m / 2 + item.x_m - hx, "right": room.width_m / 2 - item.x_m - hx,
            "back": room.depth_m / 2 + item.z_m - hz, "front": room.depth_m / 2 - item.z_m - hz}[wall]


def window_metrics(room, item, window):
    horizontal = window.wall in ("back", "front")
    half = extents(item)[0 if horizontal else 1]
    center = item.x_m if horizontal else item.z_m
    start = -(room.width_m if horizontal else room.depth_m) / 2 + window.offset_m
    overlap = min(center + half, start + window.width_m) - max(center - half, start)
    along_gap = max(0, start - center - half, center - half - start - window.width_m)
    return wall_gap(room, item, window.wall), overlap, along_gap


def corners(item):
    a = radians(item.rotation_deg); c, s = cos(a), sin(a)
    return [(item.x_m + c*x + s*z, item.z_m - s*x + c*z)
            for x, z in [(-item.width_m/2, -item.depth_m/2), (item.width_m/2, -item.depth_m/2),
                         (item.width_m/2, item.depth_m/2), (-item.width_m/2, item.depth_m/2)]]


def footprint_distance(first, second):
    if footprints_overlap(first, second): return 0.
    def point_segment(p, a, b):
        dx, dz = b[0]-a[0], b[1]-a[1]
        t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dz)/(dx*dx+dz*dz)))
        return hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dz)
    a, b = corners(first), corners(second)
    return min(point_segment(p, poly[i], poly[(i+1)%4]) for points, poly in ((a,b),(b,a)) for p in points for i in range(4))


def movement_target(original, constraints):
    dx = dz = 0.
    for c in constraints:
        if c.kind == "move" and c.furniture_id == original.id:
            vx, vz = VECTORS[c.side]; dx += vx*c.distance_m; dz += vz*c.distance_m
    return original.x_m+dx, original.z_m+dz


def rotation_target(original, constraints):
    angle = original.rotation_deg
    for c in constraints:
        if c.kind == "rotate" and c.furniture_id == original.id:
            angle = c.angle_deg if c.rotation_mode == "to" else angle+c.angle_deg
    return angle % 360


def check_one(c, room, poses, originals, constraints):
    item, before = poses[c.furniture_id], originals[c.furniture_id]
    tol = POSITION_TOLERANCE_M
    distance = c.distance_m
    if c.kind == "center":
        error = hypot(item.x_m, item.z_m)
        return error <= tol, f"中心偏差 {error*100:.1f} 厘米"
    if c.kind == "center_axis":
        error = abs(item.x_m if c.axis == "x" else item.z_m)
        return error <= tol, f"居中偏差 {error*100:.1f} 厘米"
    if c.kind == "wall":
        gap = wall_gap(room, item, c.wall)
        aligned = c.contact != "back" or angle_distance(item.rotation_deg, BACK_ROTATION[c.wall]) <= ANGLE_TOLERANCE_DEG
        return abs(gap - (distance if distance is not None else .05)) <= tol and aligned, f"距墙 {gap*100:.1f} 厘米" + ("，背面朝向已核对" if aligned and c.contact == "back" else "")
    if c.kind == "away_wall":
        gap = min(wall_gap(room, item, side) for side in ([c.wall] if c.wall else VECTORS))
        return gap+tol >= (distance if distance is not None else .2), f"最近指定墙面间距 {gap*100:.1f} 厘米"
    if c.kind in ("window", "away_window"):
        windows = [w for w in room.windows or [] if c.window_id is None or w.id == c.window_id]
        if not windows: return False, "房间没有已确认的窗户，无法满足靠窗／避窗要求"
        values = [window_metrics(room, item, w) for w in windows]
        limit = distance if distance is not None else .2
        if c.kind == "window":
            passed = any(-tol <= gap <= limit+tol and overlap > tol for gap, overlap, _ in values)
        else:
            passed = all(hypot(max(0,gap), along)+tol >= limit for gap, _, along in values)
        return passed, "窗墙间距 " + " / ".join(f"{gap*100:.1f}厘米" for gap, _, _ in values) + "（同时检查沿窗范围）"
    if c.kind == "relative":
        reference = poses[c.reference_id]; hx,hz = extents(item); rx,rz = extents(reference)
        gap = {"left": reference.x_m-rx-item.x_m-hx, "right": item.x_m-hx-reference.x_m-rx,
               "back": reference.z_m-rz-item.z_m-hz, "front": item.z_m-hz-reference.z_m-rz}[c.side]
        cross = abs(item.z_m-reference.z_m) if c.side in ("left","right") else abs(item.x_m-reference.x_m)
        aligned = c.align != "center" or cross <= tol
        passed = gap >= -tol if distance is None else abs(gap-distance) <= tol and abs(footprint_distance(item,reference)-distance) <= tol
        return passed and aligned, f"指定方向边缘间距 {gap*100:.1f} 厘米"
    if c.kind == "between":
        a,b = poses[c.reference_id], poses[c.second_reference_id]
        dx,dz = b.x_m-a.x_m,b.z_m-a.z_m; length2 = dx*dx+dz*dz
        t = ((item.x_m-a.x_m)*dx+(item.z_m-a.z_m)*dz)/length2 if length2 > 1e-8 else -1
        perpendicular = hypot(item.x_m-a.x_m-t*dx,item.z_m-a.z_m-t*dz)
        return 0 < t < 1 and perpendicular <= tol, f"中心连线投影比例 {t:.2f}，垂直偏差 {perpendicular*100:.1f} 厘米"
    if c.kind == "separation":
        gap = footprint_distance(item, poses[c.reference_id])
        return gap+tol >= distance, f"占地最短间距 {gap*100:.1f} 厘米"
    if c.kind == "move":
        x,z = movement_target(before, [s for s in constraints if s.strength == c.strength]); error = hypot(item.x_m-x,item.z_m-z)
        return error <= tol, f"合并本次移动后，位置偏差 {error*100:.1f} 厘米"
    if c.kind == "rotate":
        error = angle_distance(item.rotation_deg,rotation_target(before,[s for s in constraints if s.strength == c.strength]))
        other_position = any(s.furniture_id == item.id and s.kind not in ("rotate","keep") for s in constraints)
        still = c.keep_position is False or other_position or hypot(item.x_m-before.x_m,item.z_m-before.z_m) <= tol
        return error <= ANGLE_TOLERANCE_DEG and still, f"当前朝向 {item.rotation_deg%360:g}°，角度偏差 {error:.2f}°"
    if c.kind == "keep":
        scope = c.keep_scope or "pose"
        position = scope == "rotation" or hypot(item.x_m-before.x_m,item.z_m-before.z_m) <= tol
        rotation = scope == "position" or angle_distance(item.rotation_deg,before.rotation_deg) <= ANGLE_TOLERANCE_DEG
        return position and rotation, "对照本次调整前的位置与朝向"
    if c.kind == "zone":
        vx,vz = VECTORS[c.side]; offset = item.x_m*vx+item.z_m*vz
        return offset > tol, f"距房间中线 {offset*100:.1f} 厘米"
    raise ValueError("未知空间要求。")


def checks(room, original, proposed, constraints):
    poses = {item.id:item for item in proposed}; before = {item.id:item for item in original}
    return [dict(requirement=describe(c,original), required=c.strength == "required", passed=passed, detail=detail)
            for c in constraints for passed,detail in [check_one(c,room,poses,before,constraints)]]


def assert_required(room, original, proposed, constraints):
    result = checks(room,original,proposed,constraints)
    if any(item["required"] and not item["passed"] for item in result):
        raise ValueError("所选方案没有满足已确认的空间要求，请重新生成。")
    return result


def obvious_conflicts(room, original, constraints):
    """Explain only direct contradictions; bounded-search failure is reported separately."""
    issues = []
    before = {item.id:item for item in original}
    required = [c for c in constraints if c.strength == "required"]
    for item in original:
        own = [c for c in required if c.furniture_id == item.id]
        coordinates = {"x":[],"z":[]}; angles = []
        for c in own:
            label = describe(c,original)
            if c.kind == "center":
                coordinates["x"].append((0.,label)); coordinates["z"].append((0.,label))
            elif c.kind == "center_axis": coordinates[c.axis].append((0.,label))
            elif c.kind == "move":
                x,z=movement_target(item,own)
                coordinates["x"].append((x,label)); coordinates["z"].append((z,label))
            elif c.kind == "keep":
                if c.keep_scope != "rotation":
                    coordinates["x"].append((item.x_m,label)); coordinates["z"].append((item.z_m,label))
                if c.keep_scope != "position": angles.append((item.rotation_deg,label))
            elif c.kind == "rotate": angles.append((rotation_target(item,own),label))
            if c.kind in ("window","away_window") and not room.windows:
                issues.append(f"{item.name}的要求涉及窗户，但当前房间已记录为没有窗户。请先核对门窗信息。")
        for values in coordinates.values():
            if values and any(abs(value-values[0][0]) > POSITION_TOLERANCE_M for value,_ in values[1:]):
                issues.append("位置要求冲突："+"；".join(dict.fromkeys(label for _,label in values))+"。")
        if angles and any(angle_distance(a,angles[0][0]) > ANGLE_TOLERANCE_DEG for a,_ in angles[1:]):
            issues.append("朝向要求冲突："+"；".join(dict.fromkeys(label for _,label in angles))+"。")
        # A fully fixed pose can be checked without making a search/global feasibility claim.
        fixed = next((c for c in own if c.kind == "keep" and c.keep_scope in (None,"pose")),None)
        if fixed:
            for c in own:
                if c.kind in ("center","center_axis","move","keep","rotate"): continue
                if c.reference_id is None and not check_one(c,room,before,before,required)[0]:
                    issues.append(f"{item.name}要求保持原位，但同时要求“{describe(c,original)}”；当前原位不满足这一要求。")
    centered = [c for c in required if c.kind == "center"]
    if len({c.furniture_id for c in centered}) > 1:
        issues.append("多件家具不能同时占据房间正中央，否则占地会重叠。")
    return list(dict.fromkeys(issues))


def solve(room, furniture, constraints, *, allow_rearrange=False):
    """Returns a bounded pool. An empty result is not a proof of global infeasibility."""
    originals = {item.id:item for item in furniture}
    required = [c for c in constraints if c.strength == "required"]
    targeted = {c.furniture_id for c in constraints if c.kind != "keep"}
    options = {}
    for item in furniture:
        own = [c for c in constraints if c.furniture_id == item.id]
        hard = [c for c in required if c.furniture_id == item.id]
        if item.id not in targeted and not allow_rearrange:
            options[item.id] = [item.model_copy(deep=True)]; continue
        generated = _wall_poses(room,item)
        rotations = [item.rotation_deg]
        if allow_rearrange: rotations += [0.,90.,180.,270.]
        rotations += [rotation_target(item,own)] + [BACK_ROTATION[c.wall] for c in own if c.kind == "wall" and c.contact == "back"]
        rotations = list(dict.fromkeys(rotations))
        generated = [p for p in generated if any(angle_distance(p.rotation_deg,a) <= ANGLE_TOLERANCE_DEG for a in rotations)]
        for a in rotations:
            pose = item.model_copy(update={"rotation_deg":a}); hx,hz = extents(pose)
            lx,hxmax = -room.width_m/2+hx+.05,room.width_m/2-hx-.05
            lz,hzmax = -room.depth_m/2+hz+.05,room.depth_m/2-hz-.05
            xs = [item.x_m,0.,lx,hxmax,lx*.5,hxmax*.5]
            zs = [item.z_m,0.,lz,hzmax,lz*.5,hzmax*.5]
            mx,mz = movement_target(item,own); xs.append(mx); zs.append(mz)
            for c in own:
                if c.kind in ("wall","away_wall"):
                    for side in ([c.wall] if c.wall else VECTORS):
                        gap = c.distance_m if c.distance_m is not None else (.05 if c.kind == "wall" else .2)
                        value = {"left":-room.width_m/2+hx+gap,"right":room.width_m/2-hx-gap,
                                 "back":-room.depth_m/2+hz+gap,"front":room.depth_m/2-hz-gap}[side]
                        (xs if side in ("left","right") else zs).append(value)
                if c.kind in ("window","away_window"):
                    for w in room.windows or []:
                        if c.window_id is not None and w.id != c.window_id: continue
                        gap = c.distance_m if c.distance_m is not None else .2
                        horizontal = w.wall in ("back","front")
                        along = -(room.width_m if horizontal else room.depth_m)/2+w.offset_m+w.width_m/2
                        value = {"left":-room.width_m/2+hx+gap,"right":room.width_m/2-hx-gap,
                                 "back":-room.depth_m/2+hz+gap,"front":room.depth_m/2-hz-gap}[w.wall]
                        (xs if horizontal else zs).append(along)
                        (zs if horizontal else xs).append(value)
            for x,z in product(xs,zs):
                proposed = pose.model_copy(update={"x_m":x,"z_m":z})
                # Apply exact absolute targets instead of hoping a grid hits them.
                for c in hard:
                    if c.kind == "center": proposed = proposed.model_copy(update={"x_m":0.,"z_m":0.})
                    elif c.kind == "center_axis": proposed = proposed.model_copy(update={"x_m" if c.axis == "x" else "z_m":0.})
                    elif c.kind == "move":
                        mx,mz = movement_target(item,hard); proposed = proposed.model_copy(update={"x_m":mx,"z_m":mz})
                    elif c.kind == "rotate":
                        proposed = proposed.model_copy(update={"rotation_deg":rotation_target(item,hard)})
                        if c.keep_position is not False and not any(s.kind not in ("keep","rotate") for s in hard):
                            proposed = proposed.model_copy(update={"x_m":item.x_m,"z_m":item.z_m})
                    elif c.kind == "keep":
                        values = {}
                        if c.keep_scope != "rotation": values.update(x_m=item.x_m,z_m=item.z_m)
                        if c.keep_scope != "position": values["rotation_deg"] = item.rotation_deg
                        proposed = proposed.model_copy(update=values)
                generated.append(proposed)
        options[item.id] = generated

    # Relative anchors include actual reference poses, including moved/rotated ones.
    # Two passes cover short chains with three pieces; search remains explicitly bounded.
    for _ in range(2):
        for c in constraints:
            if c.kind not in ("relative","between","separation"): continue
            item = originals[c.furniture_id]; extra = []
            refs = options[c.reference_id][:180]
            permitted = [item.rotation_deg] + ([0.,90.,180.,270.] if allow_rearrange else [])
            permitted += [rotation_target(item,constraints)] + [BACK_ROTATION[s.wall] for s in constraints if s.furniture_id == item.id and s.kind == "wall" and s.contact == "back"]
            for rotation in dict.fromkeys(permitted):
                prototype = item.model_copy(update={"rotation_deg":rotation}); hx,hz = extents(prototype)
                if c.kind == "between":
                    # Include midpoint and interior fractions; collision checks decide whether they fit.
                    pairs = product(refs[:35],options[c.second_reference_id][:35])
                    for a,b in pairs:
                        for t in (.5,.35,.65):
                            extra.append(prototype.model_copy(update={"x_m":a.x_m+(b.x_m-a.x_m)*t,"z_m":a.z_m+(b.z_m-a.z_m)*t}))
                else:
                    for reference in refs:
                        rx,rz = extents(reference); gap = c.distance_m if c.distance_m is not None else .1
                        for side in ([c.side] if c.kind == "relative" else VECTORS):
                            vx,vz = VECTORS[side]
                            x = reference.x_m+vx*(hx+rx+gap); z = reference.z_m+vz*(hz+rz+gap)
                            extra.append(prototype.model_copy(update={"x_m":x,"z_m":z}))
            options[item.id].extend(extra)
        # Independent constraints filter before the next expansion and search.
        for item in furniture:
            independent = [c for c in required if c.furniture_id == item.id and not c.reference_id]
            unique = {}
            for pose in options[item.id]:
                try: validate_furniture_layout(room,[pose])
                except ValueError: continue
                if not all(check_one(c,room,{item.id:pose},originals,required)[0] for c in independent): continue
                unique[_layout_key([pose])] = pose
            options[item.id] = sorted(unique.values(),key=lambda p:(hypot(p.x_m-item.x_m,p.z_m-item.z_m),angle_distance(p.rotation_deg,item.rotation_deg)))[:360]
    order = sorted(furniture,key=lambda item:len(options[item.id]))
    solutions = []; attempts = 0
    def visit(index, placed):
        nonlocal attempts
        if attempts >= MAX_ATTEMPTS or len(solutions) >= MAX_SOLUTIONS: return
        if index == len(order):
            solutions.append([placed[item.id] for item in furniture]); return
        item = order[index]
        for pose in options[item.id]:
            attempts += 1
            if attempts > MAX_ATTEMPTS: break
            if any(footprints_overlap(pose,other) for other in placed.values()): continue
            proposed = {**placed,item.id:pose}
            available = [c for c in required if c.furniture_id in proposed and (c.reference_id is None or c.reference_id in proposed) and (c.second_reference_id is None or c.second_reference_id in proposed)]
            if any(not check_one(c,room,proposed,originals,required)[0] for c in available): continue
            visit(index+1,proposed)
    visit(0,{})
    return solutions
