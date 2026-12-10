"""多目标卧室设计候选。尺寸与检查来自现有几何规则，评分仅为比较启发式。"""
from math import cos, hypot, radians, sin
from pathlib import Path
import json
from types import SimpleNamespace

from pydantic import Field
from door_schema import get_door_clearances
from furniture_schema import footprints_overlap, validate_furniture_layout
from knowledge_schema import DocumentInput, StrictModel
from knowledge_store import KnowledgeStore
from layout_planner import (LayoutCandidate, LayoutMetrics, _layout_key, _rotation_changed,
                            _wall_poses, _window_centers, _window_distance, validate_layout_proposal)
from render_contract import DesignGoal
from spatial_commands import SpatialConstraint
from spatial_solver import assert_required, checks as spatial_checks, solve as solve_spatial


class DesignDirection(StrictModel):
    goal: DesignGoal
    name: str = Field(min_length=2, max_length=40)
    description: str = Field(min_length=4, max_length=240)


class DesignIntent(StrictModel):
    preferred_goal: DesignGoal
    directions: list[DesignDirection] = Field(min_length=3, max_length=4)
    unmet_requests: list[str] = Field(default_factory=list, max_length=8)
    spatial_constraints: list[SpatialConstraint] = Field(default_factory=list, max_length=16)
    unsupported_spatial_requests: list[str] = Field(default_factory=list, max_length=8)


class DesignCandidate(LayoutCandidate):
    design_goal: DesignGoal = "rest"
    description: str = ""
    tradeoffs: list[str] = Field(default_factory=list)
    styling: list[str] = Field(default_factory=list)
    instruction_checks: list[dict] = Field(default_factory=list)


DEFAULTS = [
    ("rest", "安静休息", "以床与床侧留白为重点，让睡眠区成为空间中心，搭配织物、床头灯和柔和层次。"),
    ("work", "窗边工作", "以书桌与窗的位置关系和桌前空间为重点，搭配阅读灯、椅子和书桌上的生活物品。"),
    ("open", "松弛留白", "减少家具对房间中心的占用，以地毯和柔软织物组织空白，而不是把空地填满。"),
    ("storage", "收纳有序", "优先比较衣柜前方余量与家具关系，让收纳区和休息区各有位置。"),
]
STYLING = {"rest": ["窗帘与床品", "床头灯（有位置时）", "地毯与挂画"],
           "work": ["窗帘与床品", "书桌椅与阅读灯（有位置时）", "书籍与绿植"],
           "open": ["窗帘与床品", "轻量地毯与挂画", "少量绿植"],
           "storage": ["窗帘与床品", "收纳色彩与柜门细节", "地毯与阅读灯"]}


def default_intent(brief):
    preferred = "rest"
    for words, goal in [(('办公', '工作', '学习'), 'work'), (('收纳', '储物', '衣服很多'), 'storage'),
                        (('宽敞', '留白', '松弛', '空旷'), 'open'), (('睡眠', '休息', '安静'), 'rest')]:
        if any(word in brief for word in words):
            preferred = goal
    if ("书桌" in brief or "工作区" in brief) and any(word in brief for word in ("靠窗", "近窗", "窗边")):
        preferred = "work"
    return DesignIntent(preferred_goal=preferred, directions=[
        DesignDirection(goal=goal, name=name, description=text) for goal, name, text in DEFAULTS])


def locked_furniture_ids(furniture, brief):
    aliases = {"bed": ("床", "床位"), "wardrobe": ("衣柜", "柜子"), "desk": ("书桌", "桌子")}
    locked = set()
    for item in furniture:
        for name in (*aliases.get(item.type, (item.category or item.name,)), item.name):
            if any(phrase in brief for phrase in (name + "不动", name + "不移动", name + "不挪动",
                    name + "位置不变", name + "的位置不变", "保留" + name + "的位置", "不要移动" + name)):
                locked.add(item.id)
    return locked


def design_evidence(folder: Path, brief: str, style_name: str):
    """Same server-bound local scope and reviewed-only store as the knowledge UI."""
    store = KnowledgeStore(folder / "knowledge" / "library.sqlite3")
    for seed in json.loads(Path(__file__).with_name("knowledge-seed.json").read_text(encoding="utf-8")):
        store.add(DocumentInput.model_validate(seed["document"]), seed_id=seed["id"])
    query = f"{brief} {style_name} 软装 材质 布局 卧室"
    hits = store.search(query, "style", limit=3) + store.search(query, "cases", limit=2)
    return hits


def fresh_evidence(folder: Path, hits):
    store = KnowledgeStore(folder / "knowledge" / "library.sqlite3")
    fresh = []
    for hit in hits:
        try:
            record = store.get(hit["document_id"])
            if record["status"] == "reviewed" and record["revision"] == hit["revision"]:
                fresh.append(hit)
        except KeyError:
            continue
    return fresh


def region(item, *, forward=0.0, side=0.0, width=.55, depth=.55):
    a = radians(item.rotation_deg)
    return SimpleNamespace(x_m=item.x_m + cos(a) * side + sin(a) * forward,
                           z_m=item.z_m - sin(a) * side + cos(a) * forward,
                           width_m=width, depth_m=depth, rotation_deg=item.rotation_deg)


def inside(room, area):
    a = radians(area.rotation_deg)
    hx = (abs(cos(a)) * area.width_m + abs(sin(a)) * area.depth_m) / 2
    hz = (abs(sin(a)) * area.width_m + abs(cos(a)) * area.depth_m) / 2
    return abs(area.x_m) + hx <= room.width_m / 2 and abs(area.z_m) + hz <= room.depth_m / 2


def functional_front_clear(room, items, check_ids=None):
    """Reject fronts immediately facing a wall/object; not a full opening-clearance test."""
    for item in items:
        if check_ids is not None and item.id not in check_ids:
            continue
        if item.type not in ("wardrobe", "desk"):
            continue
        # A small sample identifies inaccessible orientation, not an ergonomic minimum.
        front = region(item, forward=item.depth_m / 2 + .05, width=min(.45, item.width_m * .8), depth=.1)
        if not inside(room, front) or any(footprints_overlap(front, other) for other in items if other.id != item.id):
            return False
    return True


def characteristics(room, items, centers, doors):
    by_type = {item.type: item for item in items}
    bed, desk, wardrobe = (by_type[key] for key in ("bed", "desk", "wardrobe"))
    def clear(area, owner):
        return inside(room, area) and not any(footprints_overlap(area, other) for other in items if other.id != owner.id) \
            and not any(footprints_overlap(area, door) for door in doors)
    # These sample rectangles compare options; they are not manufacturer or ergonomic requirements.
    bed_sides = sum(clear(region(bed, side=sign * (bed.width_m / 2 + .28), width=.5,
                                depth=min(1.0, bed.depth_m * .6)), bed) for sign in (-1, 1))
    desk_front = clear(region(desk, forward=desk.depth_m / 2 + .36, width=min(.7, desk.width_m), depth=.65), desk)
    wardrobe_front = clear(region(wardrobe, forward=wardrobe.depth_m / 2 + .35,
                                  width=wardrobe.width_m * .85, depth=.6), wardrobe)
    diagonal = hypot(room.width_m, room.depth_m)
    central = sum((item.width_m * item.depth_m) * max(0, 1 - hypot(item.x_m, item.z_m) / (diagonal / 2)) for item in items)
    window_distance = _window_distance(desk, centers)
    bed_door = min((hypot(bed.x_m - door.x_m, bed.z_m - door.z_m) for door in doors), default=diagonal / 2)
    return {"rest": bed_sides * 2 + bed_door / diagonal,
            "work": desk_front * 2 - (window_distance or 0) / diagonal * 4 + bed_sides * .15,
            "open": -central + desk_front * .2 + wardrobe_front * .2,
            "storage": wardrobe_front * 3 + desk_front * .4 + bed_sides * .2,
            "bed_sides": bed_sides, "desk_front": desk_front, "wardrobe_front": wardrobe_front}


def substantially_different(first, second):
    before = {item.id: item for item in first}
    return any(hypot(item.x_m - before[item.id].x_m, item.z_m - before[item.id].z_m) >= .45
               or _rotation_changed(item, before[item.id]) for item in second)


def generate_design_candidates(room, furniture, brief, intent, *, spatial=None, allow_rearrange=False):
    validate_furniture_layout(room, furniture)
    if len(furniture) != 3 or {item.type for item in furniture} != {"bed", "wardrobe", "desk"}:
        raise ValueError("当前设计需要各一件床、衣柜和书桌；其他家具类型待扩展。")
    if room.doors is None or room.windows is None:
        raise ValueError("请先确认门窗信息，再生成设计方案。")
    centers = _window_centers(room)
    doors = get_door_clearances(room.width_m, room.depth_m, room.doors)
    candidates = []
    def make(key, direction, proposed, values):
        checked = validate_layout_proposal(room, furniture, proposed)
        desk = next(item for item in checked if item.type == "desk")
        metrics = LayoutMetrics(desk_to_window_center_m=_window_distance(desk, centers),
            total_move_m=sum(hypot(a.x_m - b.x_m, a.z_m - b.z_m) for a, b in zip(furniture, checked)),
            rotated_count=sum(_rotation_changed(a, b) for a, b in zip(furniture, checked)))
        tradeoffs = []
        if not functional_front_clear(room, checked):
            tradeoffs.append("当前桌前或柜门方向紧贴墙体／其他家具，建议重新核对朝向。")
        if values["bed_sides"] < 2: tradeoffs.append("床侧余量有限，需要按实际使用方式核对。")
        if not values["desk_front"]: tradeoffs.append("桌前活动余量有限，椅子可能无法补充。")
        if not values["wardrobe_front"]: tradeoffs.append("柜前活动余量有限，需按真实柜门和抽屉核对。")
        proof = assert_required(room, furniture, checked, spatial) if spatial else []
        candidates.append(DesignCandidate(candidate_id=key, label=direction.name, furniture=checked, metrics=metrics,
            design_goal=direction.goal, description=direction.description, styling=STYLING[direction.goal], tradeoffs=tradeoffs,
            instruction_checks=proof))
    original = characteristics(room, furniture, centers, doors)
    original_direction = DesignDirection(goal=intent.preferred_goal, name="保留现有布局",
        description="保留现有三件家具的位置，通过材质、床品、窗帘和可放置的软装改善氛围。")
    if spatial:
        pool = solve_spatial(room, furniture, spatial, allow_rearrange=allow_rearrange)
        before = {item.id: item for item in furniture}
        scored = []
        for proposed in pool:
            changed = {item.id for item in proposed if item != before[item.id]}
            if not functional_front_clear(room, proposed, changed):
                continue
            values = characteristics(room, proposed, centers, doors)
            movement = sum(hypot(a.x_m-b.x_m,a.z_m-b.z_m) + .1 * _rotation_changed(a,b) for a,b in zip(furniture,proposed))
            preferred = sum(check["passed"] for check in spatial_checks(room,furniture,proposed,spatial) if not check["required"])
            scored.append((proposed,values,movement,preferred))
        seen = set()
        directions = sorted(intent.directions, key=lambda direction: direction.goal != intent.preferred_goal)
        for direction in directions:
            ranked = sorted(scored, key=lambda entry: (-entry[3], entry[2] if not allow_rearrange else -entry[1][direction.goal], entry[2]))
            for proposed,values,_,_ in ranked:
                key = _layout_key(proposed)
                if key in seen or any(not substantially_different(c.furniture,proposed) for c in candidates):
                    continue
                make("spatial-"+direction.goal, direction, proposed, values)
                seen.add(key)
                break
        return candidates
    make("layout-current", original_direction, furniture, original)
    locks = locked_furniture_ids(furniture, brief)
    if any(word in brief for word in ("保留布局", "只改风格", "所有家具不动", "全部不挪动")) or \
            (not locks and any(word in brief for word in ("位置不变", "不挪动"))):
        return candidates
    options = [[item.model_copy(deep=True)] if item.id in locks else _wall_poses(room, item) for item in furniture]
    # Precompute collisions, then sample across the whole finite product rather than taking its first solution.
    conflicts = {}
    for left in range(3):
        for right in range(left + 1, 3):
            conflicts[left, right] = {(i, j) for i, a in enumerate(options[left]) for j, b in enumerate(options[right])
                                      if footprints_overlap(a, b)}
    total = len(options[0]) * len(options[1]) * len(options[2])
    stride = max(1, (total + 11999) // 12000)
    scored = []
    for serial in range(0, total, stride):
        i, remaining = divmod(serial, len(options[1]) * len(options[2]))
        j, k = divmod(remaining, len(options[2]))
        if (i, j) in conflicts[0, 1] or (i, k) in conflicts[0, 2] or (j, k) in conflicts[1, 2]:
            continue
        proposed = [options[0][i], options[1][j], options[2][k]]
        if not functional_front_clear(room, proposed):
            continue
        values = characteristics(room, proposed, centers, doors)
        movement = sum(hypot(a.x_m - b.x_m, a.z_m - b.z_m) for a, b in zip(furniture, proposed))
        scored.append((proposed, values, movement))
    seen = {_layout_key(furniture)}
    directions = sorted(intent.directions, key=lambda direction: direction.goal != intent.preferred_goal)
    for direction in directions:
        ranked = sorted(scored, key=lambda entry: (-entry[1][direction.goal], entry[2]))
        for proposed, values, _ in ranked:
            key = _layout_key(proposed)
            if key in seen or not all(substantially_different(candidate.furniture, proposed) for candidate in candidates):
                continue
            make("design-" + direction.goal, direction, proposed, values)
            seen.add(key)
            break
    return candidates
