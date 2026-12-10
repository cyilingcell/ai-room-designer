"""人工记录人民币预算；存储整数“分”，空价格与零元分别处理。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_SAFE_FEN = 9_007_199_254_740_991


class BudgetItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    furniture_id: str = Field(min_length=1, pattern=r"\S")
    price_fen: int | None = Field(ge=0, le=MAX_SAFE_FEN)


class Budget(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    currency: Literal["CNY"]
    total_fen: int | None = Field(ge=0, le=MAX_SAFE_FEN)
    items: list[BudgetItem]

    @model_validator(mode="after")
    def unique_ids(self):
        ids = [item.furniture_id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("同一件家具只能记录一次价格。")
        return self


def align_budget(budget: Budget | None, furniture_ids: list[str]) -> Budget:
    """按当前家具生成预算视图；新家具价格待填，读取时不修改文件。"""
    prices = {item.furniture_id: item.price_fen for item in budget.items} if budget else {}
    return Budget(
        currency="CNY",
        # 初次使用沿用演示案例的 10000 元预算。
        total_fen=budget.total_fen if budget else 1_000_000,
        items=[BudgetItem(furniture_id=item_id, price_fen=prices.get(item_id)) for item_id in furniture_ids],
    )
