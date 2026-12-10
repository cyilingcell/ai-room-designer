"""让模型提出受约束的家具操作；此模块不修改数据文件。"""

import json
from typing import Literal

from openai import APIError, APITimeoutError, OpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from furniture_schema import Furniture, validate_furniture_layout
from room_schema import Room


class MoveFurnitureCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    furniture_id: str = Field(min_length=1, description="现有家具的 ID")
    dx_m: float = Field(description="沿房间 X 方向移动的米数，向右为正，未移动填 0")
    dz_m: float = Field(description="沿房间 Z 方向移动的米数，向前为正，未移动填 0")
    turn_deg: float = Field(description="相对旋转角度，正值与网页旋转按钮相同，未旋转填 0")


class ResizeFurnitureCommand(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    furniture_id: str = Field(min_length=1, description="现有家具的 ID")
    width_m: float | None = Field(gt=0, description="新的外部总宽度，单位米；未要求修改填 null")
    depth_m: float | None = Field(gt=0, description="新的外部总进深，单位米；未要求修改填 null")
    height_m: float | None = Field(gt=0, description="新的整体高度，包含床头等最高部分，单位米；未修改填 null")

    @model_validator(mode="after")
    def require_dimension(self):
        if self.width_m is None and self.depth_m is None and self.height_m is None:
            raise ValueError("至少需要指定一个要修改的尺寸。")
        return self


FurnitureCommand = MoveFurnitureCommand | ResizeFurnitureCommand


class InstructionResult(BaseModel):
    kind: Literal["command", "reply"]
    message: str
    tool_name: Literal["move_furniture", "resize_furniture"] | None = None
    command: FurnitureCommand | None = None

    @model_validator(mode="after")
    def match_tool(self):
        if self.kind == "reply":
            if self.command is not None or self.tool_name is not None:
                raise ValueError("文字回复不能同时包含待执行操作。")
        else:
            if self.command is None:
                raise ValueError("操作回复必须包含参数。")
            expected = "move_furniture" if isinstance(self.command, MoveFurnitureCommand) else "resize_furniture"
            if self.tool_name is None:
                self.tool_name = expected
            elif self.tool_name != expected:
                raise ValueError("操作名称与参数类型不匹配。")
        return self


class AgentError(Exception):
    """可展示给用户的模型请求或回复错误，不包含密钥和原始请求。"""


SYSTEM_PROMPT = """
你是 AI Room Designer 的家具调整助手。
当前支持一件现有家具的相对移动、水平旋转，或外部尺寸修改。
移动和旋转使用 move_furniture；修改外部宽深高使用 resize_furniture。
程序负责校验与执行，不要输出代码或文件操作。
床、衣柜和书桌都按落地家具的外部宽深高检查；最终位置不得超出房间或与其他家具重叠。
已录入房门按向内开门处理，门内侧留出门宽见方的预留区，家具不得进入。
门的 offset_m 沿前后墙从左墙起量，沿左右墙从后墙起量，量到洞口起边。
窗的 offset_m 使用同一规则，sill_height_m 是窗洞底边离地高度。
演示版在窗内侧留20厘米的预留区，家具高过窗台时不能进入，低于或齐平窗台时允许。
房间 X 负方向为左、正方向为右；Z 负方向为后、正方向为前。
厘米换算成米；正旋转角度与页面的“旋转90°”按钮一致。
使用数据中真实存在的家具 ID；未点名家具时使用 selected_id。
移动和旋转可以合并为一次 move_furniture 调用，未要求的位移或旋转填 0。
resize_furniture 的尺寸是新的绝对尺寸，不是增量；未要求修改的尺寸必须填 null。
至少提供一个新的尺寸。把厘米换算成米，不要补出未要求的尺寸。
用户明确提到外部总宽度、外部进深或整体高度时可以直接提出尺寸操作。
如果只说床的规格且不能确定是床垫尺寸还是外部总尺寸，先简短确认。
每次最多一次工具调用；同时要求改尺寸和移动时，请用户分成两步。
移动或旋转指令缺少所需距离或角度时，简短追问；尺寸指令缺少明确的新尺寸时也先追问。
指令依赖尚未知晓的门窗位置时，简短追问。
新增或移除家具请引导使用网页“家具清单：添加与移除”入口；本组工具仍只处理已有家具的移动、旋转和尺寸。
修改房间尺寸请引导使用尺寸表单或文字尺寸录入区。
风格设计尚未接入这组 AI 工具，请说明并引导到当前功能。
不要编造信息，不要声称已经执行或保存操作。
"""


def interpret_instruction(
    text: str,
    room: Room,
    furniture: list[Furniture],
    selected_id: str | None,
    api_key: str,
) -> InstructionResult:
    text = text.strip()
    if not text or len(text) > 1000:
        raise AgentError("请输入 1～1000 个字符的调整指令。")
    validate_furniture_layout(room, furniture)
    ids = [item.id for item in furniture]
    if not ids:
        return InstructionResult(kind="reply", message="请先添加家具，再进行调整。")
    if selected_id is not None and selected_id not in ids:
        raise AgentError("当前选中的家具不存在。")
    if not api_key.strip():
        raise AgentError("尚未提供 DeepSeek API Key。")

    command_models = {"move_furniture": MoveFurnitureCommand, "resize_furniture": ResizeFurnitureCommand}
    descriptions = {
        "move_furniture": "提出对一件现有家具的相对移动及旋转，等待程序校验。",
        "resize_furniture": "提出一件现有家具的新外部总尺寸，未修改的尺寸填 null，等待程序校验。",
    }
    tools = []
    for name, command_model in command_models.items():
        parameters = command_model.model_json_schema()
        parameters["properties"]["furniture_id"]["enum"] = ids
        tools.append({"type": "function", "function": {
            "name": name, "description": descriptions[name], "parameters": parameters,
        }})
    context = {
        "room": room.model_dump(),
        "furniture": [item.model_dump() for item in furniture],
        "selected_id": selected_id,
        "instruction": text,
    }

    try:
        with OpenAI(
            api_key=api_key.strip(),
            base_url="https://api.deepseek.com",
            timeout=45,
            max_retries=0,
        ) as client:
            response = client.chat.completions.create(
                model="deepseek-flash",
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
                ],
                tools=tools,
                extra_body={"thinking": {"type": "disabled"}},
                max_tokens=1024,
            )
    except APITimeoutError:
        raise AgentError("DeepSeek 请求超时，请稍后重试。") from None
    except APIError as error:
        status = getattr(error, "status_code", None)
        messages = {
            401: "DeepSeek 密钥验证失败，请核对后重新运行。",
            402: "DeepSeek API 余额不足，请检查开放平台账户。",
            429: "DeepSeek 当前请求较多，请稍后重试。",
        }
        raise AgentError(messages.get(status, "DeepSeek 请求失败，请检查网络后重试。")) from None

    if not response.choices:
        raise AgentError("模型没有返回可用的回复。")
    choice = response.choices[0]
    if choice.finish_reason not in ("stop", "tool_calls"):
        raise AgentError("模型回复未正常结束，本次操作没有执行。")
    calls = choice.message.tool_calls or []
    if not calls:
        message = (choice.message.content or "").strip()
        if not message:
            raise AgentError("模型返回了空回复，请换一种明确的表达。")
        return InstructionResult(kind="reply", message=message)
    if len(calls) != 1:
        raise AgentError("本阶段每次处理一次家具调整，请将指令拆开。")
    call = calls[0]
    if call.type != "function" or call.function.name not in command_models:
        raise AgentError("模型提出了当前不支持的操作，本次操作没有执行。")
    try:
        command = command_models[call.function.name].model_validate_json(call.function.arguments)
    except (ValidationError, TypeError):
        raise AgentError("模型提出的操作参数不符合约定，本次操作没有执行。") from None
    if command.furniture_id not in ids:
        raise AgentError("模型引用了不存在的家具，本次操作没有执行。")
    return InstructionResult(
        kind="command", message="已生成候选操作，等待程序校验。",
        tool_name=call.function.name, command=command
    )


def preview_command(
    room: Room, furniture: list[Furniture], command: FurnitureCommand
) -> list[Furniture]:
    """在数据副本上检查候选结果，原清单和文件都保持原状。"""
    candidate = [item.model_copy(deep=True) for item in furniture]
    for index, item in enumerate(candidate):
        if item.id == command.furniture_id:
            values = item.model_dump()
            if isinstance(command, MoveFurnitureCommand):
                values["x_m"] += command.dx_m
                values["z_m"] += command.dz_m
                values["rotation_deg"] = (
                    item.rotation_deg % 360 + command.turn_deg % 360
                ) % 360
            elif isinstance(command, ResizeFurnitureCommand):
                for field in ("width_m", "depth_m", "height_m"):
                    if getattr(command, field) is not None:
                        values[field] = getattr(command, field)
            else:
                raise ValueError("不支持这种家具操作。")
            candidate[index] = Furniture.model_validate(values)
            validate_furniture_layout(room, candidate)
            return candidate
    raise ValueError("操作指定的家具不存在。")


def preview_move(room: Room, furniture: list[Furniture], command: MoveFurnitureCommand) -> list[Furniture]:
    return preview_command(room, furniture, command)


def preview_resize(room: Room, furniture: list[Furniture], command: ResizeFurnitureCommand) -> list[Furniture]:
    return preview_command(room, furniture, command)
