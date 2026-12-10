"""家具的尺寸规则，以及房间边界、家具占地重叠检查。"""

from math import cos, radians, sin
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from door_schema import DoorClearance, get_door_clearances
from room_schema import Room
from window_schema import WindowClearance, get_window_clearances
from furniture_definitions import FURNITURE_NAMES, FAMILIES, DEFINITIONS, validate_parts


FurnitureType = Literal[tuple(FURNITURE_NAMES)]
DimensionName = Literal["width_m", "depth_m", "height_m"]
ModelFamily = Literal[tuple(FAMILIES)]


class FurnitureModelPart(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    size: list[float] = Field(min_length=3, max_length=3)
    center: list[float] = Field(min_length=3, max_length=3)
    material: Literal[tuple(DEFINITIONS["materials"])]


class FurnitureModelSpec(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    family: ModelFamily
    parts: list[FurnitureModelPart] = Field(default_factory=list, max_length=36)

    @model_validator(mode="after")
    def bounded_parts(self):
        if self.parts:
            validate_parts([part.model_dump() for part in self.parts])
        return self


def validate_representation(item):
    if item.type == "custom":
        if not item.category or not item.category.strip() or item.model_spec is None:
            raise ValueError("自定义落地家具须提供明确类别category和简化模型model_spec。")
    elif item.category is not None or item.model_spec is not None:
        raise ValueError("目录家具使用统一分类模型，不接受自定义类别或模型覆盖。")
    return item


class Furniture(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    type: FurnitureType
    width_m: float = Field(gt=0)
    depth_m: float = Field(gt=0)
    height_m: float = Field(gt=0)
    x_m: float
    z_m: float
    rotation_deg: float
    estimated_dimensions: list[DimensionName] = Field(default_factory=list,max_length=3)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    model_spec: FurnitureModelSpec | None = None

    @model_validator(mode="after")
    def unique_estimates(self):
        if len(set(self.estimated_dimensions))!=len(self.estimated_dimensions):
            raise ValueError("暂定尺寸字段不能重复。")
        return validate_representation(self)

    @model_serializer(mode="wrap")
    def legacy_compatible_dump(self,handler):
        value=handler(self)
        if not self.estimated_dimensions: value.pop("estimated_dimensions",None)
        for field in ("category", "model_spec"):
            if value.get(field) is None: value.pop(field, None)
        return value


def footprints_overlap(first: Furniture | DoorClearance | WindowClearance,
                       second: Furniture | DoorClearance | WindowClearance, eps: float = 0.0001) -> bool:
    """检查两个可旋转的占地矩形；贴边允许，穿入超过容差则拒绝。"""
    def axes(item):
        angle = radians(item.rotation_deg % 360)
        c, s = cos(angle), sin(angle)
        # 与 Three.js 绕 Y 轴旋转相同：局部 X 对应 (cos, -sin)。
        return ((c, -s), (s, c))

    first_axes, second_axes = axes(first), axes(second)
    delta = (second.x_m - first.x_m, second.z_m - first.z_m)

    def radius(item, item_axes, axis):
        return (
            abs(item_axes[0][0] * axis[0] + item_axes[0][1] * axis[1]) * item.width_m / 2
            + abs(item_axes[1][0] * axis[0] + item_axes[1][1] * axis[1]) * item.depth_m / 2
        )

    # 只要沿任意一条矩形边的方向能分开，两件家具就没有重叠。
    for axis in (*first_axes, *second_axes):
        distance = abs(delta[0] * axis[0] + delta[1] * axis[1])
        combined_radius = radius(first, first_axes, axis) + radius(second, second_axes, axis)
        if distance >= combined_radius - eps:
            return False
    return True


def validate_furniture_layout(room: Room, furniture: list[Furniture]) -> None:
    """数据不符合规则时抛出 ValueError；通过后才允许保存。"""
    dimensions = [room.width_m, room.depth_m, room.height_m]
    if room.shape != "矩形" or any(value is None for value in dimensions):
        raise ValueError("请先确认矩形房间的宽度、进深和层高。")

    ids: set[str] = set()
    eps = 0.0001
    for item in furniture:
        if not item.id.strip() or item.id in ids:
            raise ValueError("家具 ID 必须非空且唯一。")
        ids.add(item.id)

        # 旋转后，家具沿房间 X、Z 方向各占多宽。
        angle = radians(item.rotation_deg % 360)
        half_x = (abs(cos(angle)) * item.width_m + abs(sin(angle)) * item.depth_m) / 2
        half_z = (abs(sin(angle)) * item.width_m + abs(cos(angle)) * item.depth_m) / 2
        outside = (
            item.x_m - half_x < -room.width_m / 2 - eps
            or item.x_m + half_x > room.width_m / 2 + eps
            or item.z_m - half_z < -room.depth_m / 2 - eps
            or item.z_m + half_z > room.depth_m / 2 + eps
            or item.height_m > room.height_m + eps
        )
        if outside:
            raise ValueError(f"{item.name}超出房间边界，请调整尺寸或位置。")

    for index, first in enumerate(furniture):
        for second in furniture[index + 1:]:
            if footprints_overlap(first, second, eps):
                raise ValueError(f"{first.name}与{second.name}重叠，请调整位置。")

    for zone in get_door_clearances(room.width_m, room.depth_m, room.doors):
        for item in furniture:
            if footprints_overlap(item, zone, eps):
                raise ValueError(f"{item.name}进入房门 {zone.door_id} 的开门预留区，请调整位置。")

    for zone in get_window_clearances(room.width_m, room.depth_m, room.windows):
        for item in furniture:
            # 本原型的家具都从地面起放；低于或齐平窗台的家具允许放窗下。
            if item.height_m > zone.sill_height_m + eps and footprints_overlap(item, zone, eps):
                raise ValueError(f"{item.name}高过窗台并进入窗户 {zone.window_id} 的窗前预留区，请调整位置。")

