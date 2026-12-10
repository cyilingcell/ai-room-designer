"""五类资料共享的输入契约。来源事实与几何参数分开保存。"""
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from furniture_schema import Furniture
from room_schema import Room

Domain = Literal["layout", "handover", "style", "furniture", "cases"]
DOMAINS = {"layout": "布局与使用空间", "handover": "精装房交付资料",
           "style": "风格与材质搭配", "furniture": "家具选型资料", "cases": "相似房间案例"}


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False,
                             str_strip_whitespace=True)


class ProductSpec(StrictModel):
    model: str = Field(min_length=1, max_length=160)
    type: Literal["bed", "wardrobe", "desk"]
    width_m: float = Field(gt=0, le=50)
    depth_m: float = Field(gt=0, le=50)
    height_m: float = Field(gt=0, le=10)
    min_ceiling_m: float | None = Field(default=None, gt=0, le=10)
    configuration: str = Field(min_length=1, max_length=600)


class RoomCase(StrictModel):
    room: Room
    furniture: list[Furniture] = Field(max_length=30)
    simulated: bool
    feedback: Literal["未现场验证", "已现场核对", "用户试用反馈"]


class DocumentInput(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    domain: Domain
    source: str = Field(min_length=1, max_length=500)
    source_url: str | None = Field(default=None, max_length=1800)
    source_date: str = Field(min_length=1, max_length=80)
    applicable_to: str = Field(min_length=1, max_length=1000)
    usage_rights: str = Field(min_length=1, max_length=500)
    text: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(min_length=1, max_length=80000)
    product: ProductSpec | None = None
    case: RoomCase | None = None

    @model_validator(mode="after")
    def check_source(self):
        if not self.text.strip():
            raise ValueError("资料正文不能只有空白。")
        if self.source_url:
            url = urlparse(self.source_url)
            if url.scheme not in ("https", "http") or not url.netloc or url.username or url.password:
                raise ValueError("来源链接只接受无账号密码的 HTTP(S) 地址。")
        if self.product and self.domain not in ("furniture", "layout"):
            raise ValueError("家具规格只用于家具或布局知识域。")
        if self.case and self.domain != "cases":
            raise ValueError("案例数据必须归类到相似房间案例。")
        if self.case:
            from furniture_schema import validate_furniture_layout
            validate_furniture_layout(self.case.room, self.case.furniture)
            if self.case.simulated and self.case.feedback != "未现场验证":
                raise ValueError("模拟案例不能标为已现场核对或真人反馈。")
        return self


class ReviewRequest(StrictModel):
    expected_revision: int = Field(ge=1)
    status: Literal["reviewed", "draft", "archived"]
    note: str = Field(min_length=1, max_length=1000)


class RevisionRequest(StrictModel):
    expected_revision: int = Field(ge=1)
    document: DocumentInput


class QuestionRequest(StrictModel):
    question: str = Field(min_length=2, max_length=1000)
    domain: Domain | None = None
    expected_room: Room
    furniture: list[Furniture] = Field(max_length=30)
    use_ai: bool = False


class SpaceRequest(StrictModel):
    expected_room: Room
    furniture: list[Furniture] = Field(max_length=30)
    furniture_id: str = Field(min_length=1, max_length=200)
    side: Literal["front", "back", "left", "right"]
    required_m: float = Field(gt=0, le=10)
    basis: str = Field(min_length=1, max_length=500)


class ProductFilter(StrictModel):
    type: Literal["bed", "wardrobe", "desk"] | None = None
    max_width_m: float | None = Field(default=None, gt=0, le=50)
    max_depth_m: float | None = Field(default=None, gt=0, le=50)
    max_height_m: float | None = Field(default=None, gt=0, le=10)


def today_cn():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()
