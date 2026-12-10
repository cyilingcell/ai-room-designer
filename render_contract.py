"""网页、任务服务和 Blender 共用的白名单场景契约。模型不能提交脚本。"""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from furniture_schema import Furniture, validate_furniture_layout
from room_schema import Room

StyleId = Literal["warm-contemporary", "quiet-natural", "urban-monochrome"]
DesignGoal = Literal["rest", "work", "open", "storage"]
STYLES = {
    "warm-contemporary": {"id": "warm-contemporary", "name": "温暖现代", "subtitle": "浅橡木 · 米白 · 柔绿",
        "description": "温润木色与轻柔织物，让日常生活明亮、放松。", "colors": ["#d7bd96", "#f0eae0", "#788f7d"],
        "wall": [0.83, 0.80, 0.73], "wood": [0.49, 0.31, 0.15], "fabric": [0.70, 0.73, 0.62], "metal": [0.12, 0.14, 0.12]},
    "quiet-natural": {"id": "quiet-natural", "name": "自然静谧", "subtitle": "原木 · 亚麻 · 雾灰",
        "description": "以自然肌理和安静的层次，留出舒缓的空间。", "colors": ["#b8a68a", "#d8d3c9", "#8b8e84"],
        "wall": [0.76, 0.75, 0.70], "wood": [0.38, 0.28, 0.18], "fabric": [0.61, 0.59, 0.52], "metal": [0.14, 0.13, 0.12]},
    "urban-monochrome": {"id": "urban-monochrome", "name": "都市简约", "subtitle": "暖灰 · 胡桃木 · 炭黑",
        "description": "利落轮廓与深浅对比，让卧室更有秩序和个性。", "colors": ["#3d4144", "#bcb8af", "#80634d"],
        "wall": [0.59, 0.59, 0.56], "wood": [0.20, 0.10, 0.055], "fabric": [0.20, 0.23, 0.25], "metal": [0.035, 0.04, 0.045]},
}
PRESETS = {"preview": {"width": 1280, "height": 960, "samples": 64},
           "final": {"width": 1920, "height": 1440, "samples": 256}}


class RenderScene(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    room: Room
    furniture: list[Furniture] = Field(max_length=12)
    style_id: StyleId
    quality: Literal["preview", "final"] = "preview"
    viewpoint: Literal["overview", "reverse"] = "overview"
    design_goal: DesignGoal = "rest"
    suppressed_suggestions: list[Literal["nightstand","chair"]] = Field(default_factory=list,max_length=2)

    @model_validator(mode="after")
    def valid_scene(self):
        if len(set(self.suppressed_suggestions))!=len(self.suppressed_suggestions):
            raise ValueError("自动搭配设置不能重复。")
        validate_furniture_layout(self.room, self.furniture)
        if not (1 <= self.room.width_m <= 20 and 1 <= self.room.depth_m <= 20 and 2 <= self.room.height_m <= 5):
            raise ValueError("首版真实渲染支持宽深1–20米、层高2–5米的矩形房间。")
        if self.room.doors is None or self.room.windows is None:
            raise ValueError("请先确认门窗；未知与确认没有不能混用。")
        return self


class WorkerSubmit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    scene: RenderScene
