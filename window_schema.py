"""窗洞尺寸与演示窗前区域；20厘米是本原型的摆放规则。"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from door_schema import Door

WINDOW_CLEARANCE_M = 0.2


class Window(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1, pattern=r"\S")
    wall: Literal["back", "front", "left", "right"]
    offset_m: float = Field(ge=0)
    width_m: float = Field(gt=0)
    height_m: float = Field(gt=0)
    sill_height_m: float = Field(ge=0)


def validate_window_positions(width, depth, height, shape, doors: list[Door] | None,
                              windows: list[Window] | None) -> None:
    if not windows:
        return
    if shape == "不规则":
        raise ValueError("当前窗的位置规则仅支持矩形房间。")
    eps = 0.0001
    ids = {door.id for door in doors or []}
    openings = {wall: [] for wall in ("back", "front", "left", "right")}
    for door in doors or []:
        openings[door.wall].append((door.offset_m, door.offset_m + door.width_m, 0.0, door.height_m))
    for window in windows:
        if window.id in ids:
            raise ValueError("门窗 ID 必须非空且互不重复。")
        ids.add(window.id)
        length = width if window.wall in ("back", "front") else depth
        if length is not None and window.offset_m + window.width_m > length + eps:
            raise ValueError(f"窗户 {window.id} 的洞口超出墙面。")
        top = window.sill_height_m + window.height_m
        if height is not None and top > height + eps:
            raise ValueError(f"窗户 {window.id} 的窗顶超出层高。")
        rectangle = (window.offset_m, window.offset_m + window.width_m, window.sill_height_m, top)
        for other in openings[window.wall]:
            if min(rectangle[1], other[1]) - max(rectangle[0], other[0]) > eps and \
               min(rectangle[3], other[3]) - max(rectangle[2], other[2]) > eps:
                raise ValueError("同一面墙上的门窗洞口不能重叠。")
        openings[window.wall].append(rectangle)


@dataclass(frozen=True)
class WindowClearance:
    window_id: str
    sill_height_m: float
    x_m: float
    z_m: float
    width_m: float
    depth_m: float
    rotation_deg: float = 0.0


def get_window_clearances(width: float, depth: float, windows: list[Window] | None) -> list[WindowClearance]:
    zones = []
    for window in windows or []:
        horizontal = window.wall in ("back", "front")
        inward = min(WINDOW_CLEARANCE_M, depth if horizontal else width)
        if horizontal:
            x = -width / 2 + window.offset_m + window.width_m / 2
            z = (-depth / 2 + inward / 2) if window.wall == "back" else (depth / 2 - inward / 2)
        else:
            x = (-width / 2 + inward / 2) if window.wall == "left" else (width / 2 - inward / 2)
            z = -depth / 2 + window.offset_m + window.width_m / 2
        zones.append(WindowClearance(
            window.id, window.sill_height_m, x, z,
            window.width_m if horizontal else inward,
            inward if horizontal else window.width_m,
        ))
    return zones
