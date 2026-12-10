"""演示房门：本阶段按向内开门处理，预留一块门宽见方的区域。"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Door(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1, pattern=r"\S")
    wall: Literal["back", "front", "left", "right"]
    # 前后墙：从左墙起量；左右墙：从后墙起量。距离量到洞口起边。
    offset_m: float = Field(ge=0)
    width_m: float = Field(gt=0)
    height_m: float = Field(gt=0)


def validate_door_positions(width, depth, height, shape, doors: list[Door] | None) -> None:
    """尺寸尚未确认时保留未知；已有尺寸则检查门是否超出对应墙面。"""
    if not doors:
        return
    if shape == "不规则":
        raise ValueError("当前门的位置规则仅支持矩形房间。")
    eps = 0.0001
    ids = set()
    intervals = {wall: [] for wall in ("back", "front", "left", "right")}
    for door in doors:
        if door.id in ids:
            raise ValueError("房门 ID 必须唯一。")
        ids.add(door.id)
        length = width if door.wall in ("back", "front") else depth
        inward_length = depth if door.wall in ("back", "front") else width
        if length is not None and door.offset_m + door.width_m > length + eps:
            raise ValueError(f"房门 {door.id} 的洞口超出墙面。")
        if height is not None and door.height_m > height + eps:
            raise ValueError(f"房门 {door.id} 的高度超出层高。")
        if inward_length is not None and door.width_m > inward_length + eps:
            raise ValueError(f"房门 {door.id} 的开门预留区超出房间。")
        intervals[door.wall].append((door.offset_m, door.offset_m + door.width_m))
    for spans in intervals.values():
        spans.sort()
        if any(current[0] < previous[1] - eps for previous, current in zip(spans, spans[1:])):
            raise ValueError("同一面墙上的门洞不能重叠。")


@dataclass(frozen=True)
class DoorClearance:
    door_id: str
    x_m: float
    z_m: float
    width_m: float
    depth_m: float
    rotation_deg: float = 0.0


def get_door_clearances(width: float, depth: float, doors: list[Door] | None) -> list[DoorClearance]:
    zones = []
    for door in doors or []:
        size = door.width_m
        if door.wall in ("back", "front"):
            x = -width / 2 + door.offset_m + size / 2
            z = (-depth / 2 + size / 2) if door.wall == "back" else (depth / 2 - size / 2)
        else:
            x = (-width / 2 + size / 2) if door.wall == "left" else (width / 2 - size / 2)
            z = -depth / 2 + door.offset_m + size / 2
        zones.append(DoorClearance(door.id, x, z, size, size))
    return zones
