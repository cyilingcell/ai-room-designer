"""Typed inventory changes and numeric size provenance; no language-driven layout search."""
from collections import Counter
from math import isclose
from uuid import uuid4

from furniture_schema import Furniture, FURNITURE_NAMES, validate_furniture_layout
from furniture_catalog import TEMPLATES
from spatial_commands import quantity
from furniture_definitions import CATALOG, FAMILIES, estimate_ranges, category_label

AXES=("width_m","depth_m","height_m")
# Product guardrails for estimates, not standards or real product specifications.
ESTIMATE_LIMITS={kind:entry["estimate_ranges"] for kind,entry in CATALOG.items()}
POSE_FIELDS={"x_m","z_m","rotation_deg"}


def inventory_changed(change):
    return bool(change.additions or change.removals or change.suggestions)


def size_context():
    result = {kind:{"name":FURNITURE_NAMES[kind],"default_dimensions_m":{a:template[a] for a in AXES},
                  "estimate_ranges_m":dict(zip(AXES,ESTIMATE_LIMITS[kind]))}
            for kind,template in TEMPLATES.items()}
    result["custom"] = {"name":"自定义落地家具（简化示意）", "families":{
        kind:{"name":entry["name"],"default_dimensions_m":dict(zip(AXES,entry["defaults"])),
              "estimate_ranges_m":dict(zip(AXES,entry["estimate_ranges"])), "front_probe":entry["front"]}
        for kind,entry in FAMILIES.items()}}
    return result


def validate_inventory(reply,original,source_texts,*,operation_sources=None):
    change=reply.inventory; by_id={i.id:i for i in original}
    requirements={r.id:r for r in reply.requirements}
    operation_sources=source_texts if operation_sources is None else operation_sources
    added=[a.furniture_id for a in change.additions]; removed=[r.furniture_id for r in change.removals]
    if len(set(added))!=len(added) or len(set(removed))!=len(removed) or set(added)&set(by_id):
        raise ValueError("新增家具ID须唯一且不能复用已有ID；同一件家具不能重复删除。")
    if not set(removed)<=set(by_id): raise ValueError("只能删除本次已有清单中的家具，不能猜测或伪造删除ID。")
    if len(original)-len(removed)+len(added)>12: raise ValueError("当前房间最多支持12件正式家具。")
    if len({s.type for s in change.suggestions})!=len(change.suggestions):
        raise ValueError("同类自动搭配设置不能重复。")
    covered=set()
    for action in [*change.additions,*change.removals,*change.suggestions]:
        requirement=requirements.get(action.requirement_id)
        if requirement is None or requirement.verification!="inventory":
            raise ValueError("家具增删／搭配设置必须关联inventory需求，不能藏在风格说明中。")
        if not any(action.source_text in text for text in operation_sources):
            raise ValueError("本次家具变更须引用本次原话或本次确认回答，不能重复执行历史增删。")
        covered.add(requirement.id)
    if reply.status=="ready" and {r.id for r in reply.requirements if r.verification=="inventory"}-covered:
        raise ValueError("每项inventory需求须包含对应的明确增删或自动搭配设置。")
    if change.rearrange_source_text and not any(change.rearrange_source_text in t for t in operation_sources):
        raise ValueError("调整其他家具需要引用用户本次允许整体调整的原文。")
    for item in change.additions:
        for axis,bounds in zip(AXES,estimate_ranges(item)):
            value=getattr(item,axis)
            if axis in item.estimated_dimensions:
                if not bounds[0]<=value<=bounds[1]:
                    raise ValueError(f"{item.name}的暂定{axis}须在{bounds[0]}～{bounds[1]}米的产品估算范围内，不能用失真尺寸凑合摆放。")
            else:
                quote=item.provided_dimensions[axis]
                if not quote or len(quote)>500 or not any(quote in text for text in operation_sources):
                    raise ValueError("用户给定尺寸须引用本次原话中含单位的连续原文。")
                parsed=quantity(quote)
                if parsed is None or not isclose(parsed,value,abs_tol=1e-6):
                    raise ValueError(f"{item.name}的{axis}与引用的用户尺寸不一致；保留用户数值，仅估算缺失尺寸。")
    result=[item.model_copy(deep=True) for item in original if item.id not in set(removed)]
    result += [Furniture(id=a.furniture_id,name=a.name,type=a.type,width_m=a.width_m,depth_m=a.depth_m,height_m=a.height_m,
                        x_m=0.,z_m=0.,rotation_deg=0.,estimated_dimensions=list(a.estimated_dimensions),
                        category=a.category,model_spec=a.model_spec) for a in change.additions]
    return result


def validate_inventory_proposal(room,original,target,proposed):
    before={i.id:i.model_dump(exclude=POSE_FIELDS) for i in target}
    after={i.id:i.model_dump(exclude=POSE_FIELDS) for i in proposed}
    if len(proposed)!=len(target) or before!=after:
        raise ValueError("布局家具清单、尺寸或暂定标记与本次已声明的增删不一致。")
    validate_furniture_layout(room,proposed)


def kept_pose_issues(change,original,proposed):
    if not inventory_changed(change) or change.rearrange_source_text: return []
    before={i.id:i for i in original}
    issues=[]
    for item in proposed:
        old=before.get(item.id)
        if old and (abs(item.x_m-old.x_m)>.0001 or abs(item.z_m-old.z_m)>.0001 or abs((item.rotation_deg-old.rotation_deg+180)%360-180)>.05):
            issues.append({"code":"unrequested_movement","furniture_ids":[item.id],
                           "message":item.name+"在本次增删中被额外移动或转向；未收到允许重新摆放的原文，请保留原位或追问。"})
    return issues


def inventory_checks(reply,original):
    by_id={i.id:i for i in original}; results=[]
    for r in reply.requirements:
        if r.verification!="inventory": continue
        added=[a for a in reply.inventory.additions if a.requirement_id==r.id]
        removed=[a for a in reply.inventory.removals if a.requirement_id==r.id]
        suggestions=[s for s in reply.inventory.suggestions if s.requirement_id==r.id]
        labels=[]
        for label,count in Counter(category_label(a) for a in added).items(): labels.append(f"新增{count}件{label}")
        labels += ["移除"+by_id[a.furniture_id].name for a in removed]
        labels += [("隐藏" if s.hidden else "恢复")+"自动搭配"+FURNITURE_NAMES[s.type] for s in suggestions]
        results.append({"requirement_id":r.id,"requirement":r.description,"required":r.strength=="required","passed":True,
                        "detail":"；".join(labels),"metrics":{"added_count":len(added),"removed_count":len(removed)},"source_text":r.source_text})
    return results


def suggestion_state(change,original,baseline=()):
    hidden=set(baseline); by_id={i.id:i for i in original}
    hidden.update(by_id[r.furniture_id].type for r in change.removals if by_id[r.furniture_id].type in ("nightstand","chair"))
    for setting in change.suggestions:
        if setting.hidden: hidden.add(setting.type)
        else: hidden.discard(setting.type)
    return sorted(hidden)


def resolve_added_ids(reply):
    """Allocate stable real IDs once, after successful geometry; never on every retry."""
    from design_contract import LayoutDesignReply
    mapping={a.furniture_id:a.type+"-"+uuid4().hex for a in reply.inventory.additions}
    if not mapping: return reply
    value=reply.model_dump()
    for addition in value["inventory"]["additions"]: addition["furniture_id"]=mapping[addition["furniture_id"]]
    for c in value["candidates"]:
        for pose in c["poses"]: pose["furniture_id"]=mapping.get(pose["furniture_id"],pose["furniture_id"])
        for check in c["checks"]:
            check["furniture_ids"]=[mapping.get(i,i) for i in check["furniture_ids"]]
            if check["constraint"]:
                for key in ("furniture_id","reference_id","second_reference_id"):
                    ref=check["constraint"].get(key)
                    if ref in mapping: check["constraint"][key]=mapping[ref]
    return LayoutDesignReply.model_validate(value)


def inventory_repair_violations(locked,reply):
    from design_repair import requirement_key
    def signature(run):
        reqs={r.id:r for r in run.requirements}
        def action(a):
            result=a.model_dump()
            result["requirement_id"]=requirement_key(reqs[a.requirement_id])
            if "estimated_dimensions" in result:
                for axis in result["estimated_dimensions"]: result.pop(axis,None)
                result["estimated_dimensions"]=sorted(result["estimated_dimensions"])
            return result
        import json
        c=run.inventory
        return ([sorted(json.dumps(action(a),ensure_ascii=False,sort_keys=True) for a in group)
                 for group in (c.additions,c.removals,c.suggestions)],c.rearrange_source_text)
    if signature(locked)!=signature(reply):
        return [{"code":"inventory_changed_in_repair","message":"修正位置时须保留本次增删对象、数量、临时ID、用户给定尺寸和允许移动范围；只可在产品范围内微调已标记的暂定尺寸。"}]
    return []
