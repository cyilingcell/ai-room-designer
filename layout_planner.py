"""为三件演示家具生成有限的布局候选；不读写文件、不调用 AI。"""

from math import hypot

from pydantic import BaseModel, ConfigDict, Field

from furniture_schema import Furniture, validate_furniture_layout
from room_schema import Room


POSE_FIELDS = {"x_m", "z_m", "rotation_deg"}
WALL_GAP_M = 0.05  # 搜索时采用的间隔，不代表装修或人体工学标准。
MAX_SEARCH_ATTEMPTS = 5000


class LayoutMetrics(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    desk_to_window_center_m: float | None = Field(ge=0)
    total_move_m: float = Field(ge=0)
    rotated_count: int = Field(ge=0)


class LayoutCandidate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    candidate_id: str
    label: str
    furniture: list[Furniture]
    metrics: LayoutMetrics


def validate_layout_proposal(
    room: Room, original: list[Furniture], proposed: list[Furniture]
) -> list[Furniture]:
    """只允许改变位置和朝向，返回经过校验的独立副本。"""
    validate_furniture_layout(room, original)
    checked = [Furniture.model_validate(item.model_dump()) for item in proposed]
    before = {item.id: item.model_dump(exclude=POSE_FIELDS) for item in original}
    after = {item.id: item.model_dump(exclude=POSE_FIELDS) for item in checked}
    if len(checked) != len(original) or before != after:
        raise ValueError("布局提案只能移动或旋转现有家具，不能增删家具或修改尺寸。")
    validate_furniture_layout(room, checked)
    return checked


def _window_centers(room: Room) -> list[tuple[float, float]]:
    centers = []
    for window in room.windows or []:
        along = window.offset_m + window.width_m / 2
        if window.wall in ("back", "front"):
            centers.append((-room.width_m / 2 + along,
                            (-1 if window.wall == "back" else 1) * room.depth_m / 2))
        else:
            centers.append(((-1 if window.wall == "left" else 1) * room.width_m / 2,
                            -room.depth_m / 2 + along))
    return centers


def _window_distance(item: Furniture, centers: list[tuple[float, float]]) -> float | None:
    # 俯视平面上的中心距离，不能由此推断采光、屏幕眩光或窗户是否方便开关。
    return min((hypot(item.x_m - x, item.z_m - z) for x, z in centers), default=None)


def _rotation_changed(first: Furniture, second: Furniture) -> bool:
    delta = (first.rotation_deg - second.rotation_deg) % 360
    return min(delta, 360 - delta) > 0.0001


def _move_distance(first: Furniture, second: Furniture) -> float:
    return hypot(first.x_m - second.x_m, first.z_m - second.z_m)


def _layout_key(furniture: list[Furniture]) -> tuple:
    return tuple(sorted((item.id, round(item.x_m, 6), round(item.z_m, 6),
                         round(item.rotation_deg % 360, 6)) for item in furniture))


def _wall_poses(room: Room, item: Furniture) -> list[Furniture]:
    """保留原位置，再采样四面墙附近的位置；数量不随房间面积增长。"""
    options = [item.model_copy(deep=True)]
    centers = _window_centers(room)
    for rotation in (0.0, 90.0, 180.0, 270.0):
        horizontal_wall = rotation in (0, 180)
        span = room.width_m if horizontal_wall else room.depth_m
        inward_span = room.depth_m if horizontal_wall else room.width_m
        if item.depth_m + WALL_GAP_M > inward_span:
            continue
        low = -span / 2 + item.width_m / 2 + WALL_GAP_M
        high = span / 2 - item.width_m / 2 - WALL_GAP_M
        if low > high:
            continue
        current_along = item.x_m if horizontal_wall else item.z_m
        samples = [current_along, low, high, 0.0,
                   low + (high - low) / 4, low + (high - low) * 3 / 4]
        samples.extend(x if horizontal_wall else z for x, z in centers)
        inward = inward_span / 2 - item.depth_m / 2 - WALL_GAP_M
        for along in samples:
            along = min(high, max(low, along))
            if horizontal_wall:
                x, z = along, (-inward if rotation == 0 else inward)
            else:
                x, z = (-inward if rotation == 90 else inward), along
            candidate = Furniture.model_validate({**item.model_dump(), "x_m": round(x, 6),
                "z_m": round(z, 6), "rotation_deg": rotation})
            try:
                validate_furniture_layout(room, [candidate])
            except ValueError:
                continue
            options.append(candidate)
    unique = {_layout_key([pose]): pose for pose in options}
    return list(unique.values())


def _search(
    room: Room, original: list[Furniture], options: dict[str, list[Furniture]],
    order: list[str], *, turn_bed: bool,
) -> list[Furniture] | None:
    attempts = 0
    by_id = {item.id: item for item in original}

    def visit(index: int, placed: list[Furniture]) -> list[Furniture] | None:
        nonlocal attempts
        if index == len(order):
            found = {item.id: item for item in placed}
            return [found[item.id] for item in original]
        item_id = order[index]
        for pose in options[item_id]:
            if turn_bed and pose.type == "bed" and not _rotation_changed(pose, by_id[item_id]):
                continue
            attempts += 1
            if attempts > MAX_SEARCH_ATTEMPTS:
                return None
            try:
                validate_furniture_layout(room, [*placed, pose])
            except ValueError:
                continue
            result = visit(index + 1, [*placed, pose])
            if result is not None:
                return result
        return None

    return visit(0, [])


def generate_layout_candidates(room: Room, furniture: list[Furniture]) -> list[LayoutCandidate]:
    """当前布局 + 两种有限搜索策略；不承诺穷举或找到最优布局。"""
    validate_furniture_layout(room, furniture)
    if len(furniture) != 3 or {item.type for item in furniture} != {"bed", "wardrobe", "desk"}:
        raise ValueError("当前整间布局建议需要各一件床、衣柜和书桌；可先在家具清单中补齐，或继续单件调整。")
    if room.doors is None or room.windows is None:
        raise ValueError("请先确认门窗信息；空列表表示已确认没有，null 表示尚未确认。")

    centers = _window_centers(room)
    by_type = {item.type: item for item in furniture}
    options = {}
    for item in furniture:
        def priority(pose: Furniture) -> tuple:
            movement = _move_distance(item, pose)
            rotation = int(_rotation_changed(item, pose))
            if item.type == "desk" and centers:
                return (round(_window_distance(pose, centers), 6), movement, rotation)
            return (movement, rotation)
        options[item.id] = sorted(_wall_poses(room, item), key=priority)

    candidates = []
    seen = set()

    def add(candidate_id: str, label: str, proposed: list[Furniture] | None) -> None:
        if proposed is None or _layout_key(proposed) in seen:
            return
        checked = validate_layout_proposal(room, furniture, proposed)
        desk = next(item for item in checked if item.type == "desk")
        metrics = LayoutMetrics(
            desk_to_window_center_m=_window_distance(desk, centers),
            total_move_m=sum(_move_distance(first, second) for first, second in zip(furniture, checked)),
            rotated_count=sum(_rotation_changed(first, second) for first, second in zip(furniture, checked)),
        )
        candidates.append(LayoutCandidate(candidate_id=candidate_id, label=label,
                                          furniture=checked, metrics=metrics))
        seen.add(_layout_key(checked))

    add("layout-current", "当前布局", furniture)
    order = [by_type[kind].id for kind in ("desk", "bed", "wardrobe")]
    add("layout-window-desk", "优先让书桌接近窗户" if centers else "沿墙摆放候选",
        _search(room, furniture, options, order, turn_bed=False))
    order = [by_type[kind].id for kind in ("bed", "desk", "wardrobe")]
    add("layout-bed-turn", "床换个朝向的候选",
        _search(room, furniture, options, order, turn_bed=True))
    return candidates
