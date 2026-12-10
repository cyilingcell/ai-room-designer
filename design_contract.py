"""DeepSeek supplies interpretations, numeric goals and poses; no local Chinese parsing."""
from typing import Literal
from pydantic import Field, model_validator
from knowledge_schema import StrictModel
from render_contract import DesignGoal
from spatial_commands import SpatialConstraint
from furniture_schema import DimensionName, FurnitureType, FurnitureModelSpec, validate_representation


class UnderstoodRequirement(StrictModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    source_text: str = Field(min_length=1,max_length=1000)
    description: str = Field(min_length=2,max_length=300)
    strength: Literal["required","preferred"] = "required"
    verification: Literal["geometry","styling","inventory"]


class AddedFurniture(StrictModel):
    furniture_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,200}$")
    requirement_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    source_text: str = Field(min_length=1,max_length=1000)
    type: FurnitureType
    name: str = Field(min_length=1,max_length=80)
    width_m: float = Field(gt=0,le=50)
    depth_m: float = Field(gt=0,le=50)
    height_m: float = Field(gt=0,le=10)
    estimated_dimensions: list[DimensionName] = Field(default_factory=lambda:["width_m","depth_m","height_m"],max_length=3)
    provided_dimensions: dict[DimensionName,str] = Field(default_factory=dict,max_length=3)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    model_spec: FurnitureModelSpec | None = None

    @model_validator(mode="after")
    def dimension_origins(self):
        estimated=set(self.estimated_dimensions); provided=set(self.provided_dimensions)
        if len(estimated)!=len(self.estimated_dimensions) or estimated&provided or estimated|provided!={"width_m","depth_m","height_m"}:
            raise ValueError("每个尺寸须且只能标记为暂定或用户给定；给定尺寸需引用含单位的连续原文。")
        return validate_representation(self)


class RemovedFurniture(StrictModel):
    furniture_id: str = Field(min_length=1,max_length=200)
    requirement_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    source_text: str = Field(min_length=1,max_length=1000)


class SuggestionChange(StrictModel):
    type: Literal["nightstand","chair"]
    hidden: bool
    requirement_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    source_text: str = Field(min_length=1,max_length=1000)


class InventoryChange(StrictModel):
    additions: list[AddedFurniture] = Field(default_factory=list,max_length=12)
    removals: list[RemovedFurniture] = Field(default_factory=list,max_length=12)
    suggestions: list[SuggestionChange] = Field(default_factory=list,max_length=2)
    rearrange_source_text: str | None = Field(default=None,min_length=1,max_length=1000)


class FurniturePose(StrictModel):
    furniture_id: str = Field(min_length=1,max_length=200)
    x_m: float = Field(ge=-50,le=50)
    z_m: float = Field(ge=-50,le=50)
    rotation_deg: float = Field(ge=-360,le=360)


class DesignCheck(StrictModel):
    requirement_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    kind: Literal["individual","group_center","group_compact","group_wall_clearance"]
    constraint: SpatialConstraint | None = None
    furniture_ids: list[str] = Field(default_factory=list,max_length=12)
    tolerance_m: float | None = Field(default=None,ge=0,le=1)
    max_gap_m: float | None = Field(default=None,ge=0,le=5)
    distance_m: float | None = Field(default=None,ge=0,le=5)

    @model_validator(mode="after")
    def arguments(self):
        if self.kind == "individual":
            if self.constraint is None or self.furniture_ids or any(x is not None for x in (self.tolerance_m,self.max_gap_m,self.distance_m)):
                raise ValueError("individual外层只填写requirement_id、kind、constraint；furniture_ids须省略或为空，距离/容差须写在constraint内部的适用字段。")
        else:
            needed = {"group_center":"tolerance_m","group_compact":"max_gap_m","group_wall_clearance":"distance_m"}[self.kind]
            if self.constraint is not None or len(self.furniture_ids)<2 or len(set(self.furniture_ids))!=len(self.furniture_ids):
                raise ValueError("组合检查需要至少两件不重复的现有家具。")
            if getattr(self,needed) is None or any(getattr(self,name) is not None for name in {"tolerance_m","max_gap_m","distance_m"}-{needed}):
                raise ValueError("组合检查参数不完整或不适用。")
        return self


class ProposedDesign(StrictModel):
    candidate_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    label: str = Field(min_length=2,max_length=50)
    description: str = Field(min_length=4,max_length=500)
    design_goal: DesignGoal = "rest"
    poses: list[FurniturePose] = Field(default_factory=list,max_length=12)
    checks: list[DesignCheck] = Field(default_factory=list,max_length=40)
    tradeoffs: list[str] = Field(default_factory=list,max_length=8)
    styling: list[str] = Field(default_factory=list,max_length=8)


class QuestionOption(StrictModel):
    value: str = Field(min_length=1,max_length=80)
    label: str = Field(min_length=1,max_length=200)


class DesignQuestion(StrictModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    question: str = Field(min_length=2,max_length=300)
    source_text: str = Field(min_length=1,max_length=1000)
    options: list[QuestionOption] = Field(default_factory=list,max_length=4)
    allow_free_text: bool = True

    @model_validator(mode="after")
    def options_are_usable(self):
        values=[o.value for o in self.options]
        if len(set(values))!=len(values) or not self.options and not self.allow_free_text:
            raise ValueError("确认问题需要有效且不重复的选项，或允许文字回答。")
        return self


class LayoutDesignReply(StrictModel):
    status: Literal["ready","clarification_required","unsupported"]
    summary: str = Field(min_length=2,max_length=800)
    requirements: list[UnderstoodRequirement] = Field(default_factory=list,max_length=20)
    inventory: InventoryChange = Field(default_factory=InventoryChange)
    candidates: list[ProposedDesign] = Field(default_factory=list,max_length=3)
    preferred_candidate_id: str | None = Field(default=None,max_length=60)
    questions: list[DesignQuestion] = Field(default_factory=list,max_length=4)
    unhandled_requests: list[str] = Field(default_factory=list,max_length=8)

    @model_validator(mode="after")
    def consistent_status(self):
        for collection in (self.requirements,self.questions):
            if len({item.id for item in collection})!=len(collection): raise ValueError("需求或问题ID重复。")
        if self.status == "ready":
            ids=[c.candidate_id for c in self.candidates]
            if not ids or len(set(ids))!=len(ids) or self.preferred_candidate_id not in ids or not self.requirements or self.questions or self.unhandled_requests:
                raise ValueError("ready回复需要完整需求和有效候选，不能同时包含未解决的问题。")
        elif self.candidates or self.preferred_candidate_id is not None:
            raise ValueError("未确认或未支持的需求不能带可执行候选。")
        if self.status!="ready" and (self.inventory.additions or self.inventory.removals or self.inventory.suggestions or self.inventory.rearrange_source_text):
            raise ValueError("待确认或不支持的回复不能包含可执行的家具变更。")
        if self.status == "clarification_required" and not self.questions:
            raise ValueError("需要确认时必须提供具体问题。")
        if self.status == "unsupported" and self.questions:
            raise ValueError("unsupported回复不应包含确认问题。")
        return self
