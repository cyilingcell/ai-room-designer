"""Compare executable obligations, independent of model labels and list order."""
from collections import Counter
import json


def requirement_key(requirement):
    return json.dumps([requirement.source_text, requirement.strength, requirement.verification], ensure_ascii=False)


def normalized_check(check, requirements):
    result = check.model_dump(exclude_none=True)
    result["requirement_id"] = requirement_key(requirements[check.requirement_id])
    if check.kind != "individual":
        result["furniture_ids"] = sorted(check.furniture_ids)
    else:
        constraint = result["constraint"]
        constraint.pop("source_text")  # Already represented by requirement_key.
        kind = constraint["kind"]
        if kind in ("wall", "away_wall", "window", "away_window"):
            constraint.setdefault("distance_m", .05 if kind == "wall" else .2)
        if kind == "wall": constraint.setdefault("contact", "edge")
        if kind == "relative": constraint.setdefault("align", "any")
        if kind == "keep": constraint.setdefault("keep_scope", "pose")
        if kind == "rotate":
            constraint.setdefault("rotation_mode", "by")
            constraint.setdefault("keep_position", True)
    return result


def retains_check(before, after):
    """Only known inequality bounds may tighten. All other arguments stay exact."""
    before = json.loads(json.dumps(before)); after = json.loads(json.dumps(after))
    if before["kind"] != after["kind"]: return False
    upper = {"group_center": "tolerance_m", "group_compact": "max_gap_m"}
    lower = {"group_wall_clearance": "distance_m"}
    container_before, container_after = before, after
    if before["kind"] == "individual":
        container_before, container_after = before["constraint"], after["constraint"]
        kind = container_before["kind"]
        if kind != container_after["kind"]: return False
        key = "distance_m" if kind in ("window", "away_wall", "away_window", "separation") else None
        direction = "upper" if kind == "window" else "lower"
    else:
        key = upper.get(before["kind"], lower.get(before["kind"]))
        direction = "upper" if before["kind"] in upper else "lower"
    if key:
        old, new = container_before.pop(key), container_after.pop(key, None)
        if new is None or (new > old if direction == "upper" else new < old): return False
    return before == after


def rotation_effects(candidate):
    # Reordering ordinary checks is harmless; `to 90; by 20` is not `by 20; to 90`.
    effects = {}
    for check in candidate.checks:
        c = check.constraint
        if check.kind != "individual" or c.kind != "rotate": continue
        key = (c.furniture_id, c.strength)
        mode, angle = effects.get(key, ("by", 0.))
        effects[key] = ("to", c.angle_deg % 360) if c.rotation_mode == "to" else (mode, (angle + c.angle_deg) % 360)
    return effects


def candidate_retains(before, after, old_requirements, new_requirements):
    if rotation_effects(before) != rotation_effects(after): return False
    old = [normalized_check(c, old_requirements) for c in before.checks]
    new = [normalized_check(c, new_requirements) for c in after.checks]
    if len(old) != len(new): return False
    # Bipartite matching handles repeated obligations without reusing one weaker check.
    matches = {}
    def match(index, visited):
        for target, check in enumerate(new):
            if target in visited or not retains_check(old[index], check): continue
            visited.add(target)
            if target not in matches or match(matches[target], visited):
                matches[target] = index
                return True
        return False
    return all(match(i, set()) for i in range(len(old)))


def repair_violations(locked, reply):
    from furniture_inventory import inventory_repair_violations
    old_requirements = {r.id: r for r in locked.requirements}
    new_requirements = {r.id: r for r in reply.requirements}
    if Counter(map(requirement_key, locked.requirements)) != Counter(map(requirement_key, reply.requirements)):
        return [{"code": "requirements_changed", "message": "修正不能删除需求、改变原文依据或软硬级别，也不能把几何要求改成搭配说明。"}]
    issues = inventory_repair_violations(locked,reply)
    for candidate in reply.candidates:
        # An unchanged ID anchors the candidate; a renamed ID must retain a complete baseline contract.
        baselines = [c for c in locked.candidates if c.candidate_id == candidate.candidate_id] or locked.candidates
        if not any(candidate_retains(c, candidate, old_requirements, new_requirements) for c in baselines):
            issues.append({"code": "checks_weakened", "candidate_id": candidate.candidate_id,
                           "message": "修正不能删除检查、改变检查对象／类型或放宽目标数值。候选编号、说明及无关顺序可以变化。",
                           "expected_checks": [[c.model_dump(exclude_none=True) for c in b.checks] for b in baselines],
                           "received_checks": [c.model_dump(exclude_none=True) for c in candidate.checks]})
    return issues


def structured_diff(before, after):
    """Snapshots retain all data; the bounded diff is a human-readable convenience."""
    changes = []
    def visit(old, new, path):
        if old == new: return
        if isinstance(old, dict) and isinstance(new, dict):
            for key in sorted(old.keys() | new.keys()): visit(old.get(key), new.get(key), path + "/" + key)
        elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
            for index, (left, right) in enumerate(zip(old, new)): visit(left, right, path + "/" + str(index))
        else: changes.append({"path": path, "before": old, "after": new})
    visit(before, after, "")
    return {"count": len(changes), "changes": changes[:200], "truncated": len(changes) > 200}
