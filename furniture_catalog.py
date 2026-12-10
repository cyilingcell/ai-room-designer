"""基础家具目录与有限的初始位置搜索，不修改任何文件。"""

from math import ceil

from furniture_schema import Furniture, validate_furniture_layout
from room_schema import Room
from furniture_definitions import CATALOG


TEMPLATES = {kind: dict(type=kind, name=entry.get("template_name", entry["name"]),
                      **dict(zip(("width_m", "depth_m", "height_m"), entry["defaults"])))
             for kind, entry in CATALOG.items()}


def list_furniture_templates(*,extended=False) -> list[dict]:
    return [dict(template) for kind,template in TEMPLATES.items() if extended or kind in ("bed","wardrobe","desk")]


def propose_catalog_furniture(room: Room, furniture: list[Furniture], kind: str, furniture_id: str,
                              dimensions: dict | None = None) -> Furniture:
    validate_furniture_layout(room, furniture)
    if len(furniture) >= 12:
        raise ValueError("当前房间最多支持12件正式家具。")
    if kind not in TEMPLATES:
        raise ValueError("请从当前目录选择家具；自定义落地家具可在设计工作台用文字添加。")
    name = TEMPLATES[kind]["name"]
    if any(item.type == kind for item in furniture):
        raise ValueError(name + "已经存在，请在家具列表中选择它编辑。")
    if furniture_id in {item.id for item in furniture}:
        raise ValueError("新家具 ID 与现有家具重复。")
    if dimensions is not None and set(dimensions) != {"width_m", "depth_m", "height_m"}:
        raise ValueError("请提供完整的外部宽度、进深和整体高度。")
    base = Furniture.model_validate({"id": furniture_id, **TEMPLATES[kind], **(dimensions or {}),
                                     "x_m": 0.0, "z_m": 0.0, "rotation_deg": 0.0})
    if base.height_m > room.height_m:
        raise ValueError(name + "的整体高度超出层高，请修改添加尺寸。")
    template = base.model_dump()
    for rotation in (0.0, 90.0):
        half_x, half_z = (base.width_m / 2, base.depth_m / 2) if rotation == 0 else (base.depth_m / 2, base.width_m / 2)
        if room.width_m < half_x * 2 or room.depth_m < half_z * 2:
            continue
        min_x, max_x = -room.width_m / 2 + half_x, room.width_m / 2 - half_x
        min_z, max_z = -room.depth_m / 2 + half_z, room.depth_m / 2 - half_z
        # 先试后墙附近的空位，再在有限网格上搜索。
        preferred = [(0.0, min_z + min(0.05, (max_z - min_z) / 2)),
                     (min_x, min_z), (max_x, min_z), (0.0, max_z)]
        nx = min(30, max(1, ceil((max_x - min_x) / 0.15)))
        nz = min(30, max(1, ceil((max_z - min_z) / 0.15)))
        grid = [(min_x + (max_x - min_x) * i / nx, min_z + (max_z - min_z) * j / nz)
                for j in range(nz + 1) for i in range(nx + 1)]
        for x, z in [*preferred, *grid]:
            candidate = Furniture.model_validate({**template, "x_m": x, "z_m": z, "rotation_deg": rotation})
            try:
                validate_furniture_layout(room, [*furniture, candidate])
            except ValueError:
                continue
            return candidate
    raise ValueError("暂未找到符合约束的" + name + "初始位置，请调整现有家具或修改添加尺寸后重试。")


def propose_demo_desk(room: Room, furniture: list[Furniture], furniture_id: str) -> Furniture:
    return propose_catalog_furniture(room, furniture, "desk", furniture_id)
