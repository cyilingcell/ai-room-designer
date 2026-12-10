"""从一段文字提取房间尺寸；只返回待核对的数据，不读写方案。"""

import json
from typing import Literal

from openai import APIError, APITimeoutError, OpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agent_commands import AgentError


class RoomMeasurements(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    width_m: float | None = Field(gt=0, le=50)
    depth_m: float | None = Field(gt=0, le=50)
    height_m: float | None = Field(gt=0, le=10)
    shape: Literal["矩形", "不规则"] | None


MeasurementField = Literal["width_m", "depth_m", "height_m", "shape"]


class RoomMeasurementPatch(RoomMeasurements):
    updated_fields: list[MeasurementField] = Field(max_length=4)

    @model_validator(mode="after")
    def only_updated_values(self):
        if len(self.updated_fields) != len(set(self.updated_fields)):
            raise ValueError("本轮字段列表不能重复。")
        for name in ("width_m", "depth_m", "height_m", "shape"):
            if name not in self.updated_fields and getattr(self, name) is not None:
                raise ValueError("未列为本轮更新的字段必须填 null。")
        return self


MEASUREMENT_RULES = """
你是房间尺寸提取助手。只提取本段文字中明确给出的房间净宽、净进深和净层高。
输出单位为米；把厘米或毫米换算为米。若某个数值的单位不明确，也没有明确的上下文单位，该项填 null。
房间进深也可能被明确称为长度；若长宽指代不明，相关项填 null 等待用户确认。
没提供、不确定、尚未测量或相互矛盾而没有明确更正的尺寸，必须填 null。
明确更正后的尺寸可采用新值。不要根据面积、常见住宅、家具尺寸或其他房间猜测尺寸。
尺寸只属于本段指定的一个房间；多个房间无法区分时填 null，不要拼成一个房间。
只有明确说矩形、长方形或正方形时 shape 才填“矩形”；明确说L形、不规则等则填“不规则”；没说明填 null。
门窗、家具、预算、本段之外的已有数据均不属于本次提取内容。
文字可能是模拟数据，也可能是实测描述；不要给数据添加“已实测”或“保证准确”的结论。
"""

SYSTEM_PROMPT = MEASUREMENT_RULES + """
只输出以下 JSON，包含全部四个字段，不要添加解释或其他字段：
{"width_m":null,"depth_m":null,"height_m":null,"shape":null}
"""

PATCH_SYSTEM_PROMPT = MEASUREMENT_RULES + """
previous_measurements 是本轮对话的已有记录，供理解上下文参考，不是本段新提供的数据。
只识别本段明确补充、更正或撤回的字段，列在 updated_fields 中；未涉及的字段填 null 并且不要列入 updated_fields。
程序会保留未列入 updated_fields 的原值；不要把已有记录重新抄入本轮补丁。
用户明确表示某个字段“不清楚、没测、先清除”时，将该字段列入 updated_fields 并填 null。
不能确定用户是在改哪个字段时，不要随意更改其他字段。
本段没有任何新尺寸或形状信息时，四个值都填 null，updated_fields 填 []。
例如已有宽4米、进深4.8米而层高未知，用户只说“层高280厘米”，输出：
{"width_m":null,"depth_m":null,"height_m":2.8,"shape":null,"updated_fields":["height_m"]}
例如用户说“宽度先标为未知”，输出：
{"width_m":null,"depth_m":null,"height_m":null,"shape":null,"updated_fields":["width_m"]}
只输出这种 JSON，必须包含上述全部五个字段，不要输出解释。
"""


def _request_measurement_json(text: str, api_key: str, system_prompt: str,
                              previous: RoomMeasurements | None = None) -> str:
    text = text.strip()
    if not text or len(text) > 1000:
        raise AgentError("请输入 1～1000 个字符的房间尺寸描述。")
    if not api_key.strip():
        raise AgentError("尚未提供 DeepSeek API Key。")
    context = {"description": text}
    if previous is not None:
        context["previous_measurements"] = previous.model_dump()
    try:
        with OpenAI(api_key=api_key.strip(), base_url="https://api.deepseek.com",
                    timeout=45, max_retries=0) as client:
            response = client.chat.completions.create(
                model="deepseek-flash",
                messages=[{"role": "system", "content": system_prompt},
                          {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}}, max_tokens=512,
            )
    except APITimeoutError:
        raise AgentError("DeepSeek 请求超时，请稍后重试。") from None
    except APIError as error:
        messages = {401: "DeepSeek 密钥验证失败，请核对后重新运行。",
                    402: "DeepSeek API 余额不足，请检查开放平台账户。",
                    429: "DeepSeek 当前请求较多，请稍后重试。"}
        raise AgentError(messages.get(getattr(error, "status_code", None),
                                     "DeepSeek 请求失败，请检查网络后重试。")) from None
    if not response.choices or response.choices[0].finish_reason != "stop":
        raise AgentError("模型回复未正常结束，本次没有生成尺寸提取结果。")
    content = response.choices[0].message.content
    if not content or not content.strip():
        raise AgentError("模型返回了空回复，请补充明确的尺寸和单位后重试。")
    return content


def extract_room_measurements(text: str, api_key: str) -> RoomMeasurements:
    content = _request_measurement_json(text, api_key, SYSTEM_PROMPT)
    try:
        return RoomMeasurements.model_validate_json(content)
    except (ValidationError, TypeError):
        raise AgentError("模型回复不符合房间尺寸格式，本次结果未采用。") from None


def revise_room_measurements(text: str, previous: RoomMeasurements, api_key: str) -> RoomMeasurementPatch:
    previous = RoomMeasurements.model_validate(previous.model_dump())
    content = _request_measurement_json(text, api_key, PATCH_SYSTEM_PROMPT, previous)
    try:
        return RoomMeasurementPatch.model_validate_json(content)
    except (ValidationError, TypeError):
        raise AgentError("模型的补充或更正格式有误，已有尺寸记录保持不变。") from None


def merge_room_measurements(previous: RoomMeasurements, patch: RoomMeasurementPatch) -> RoomMeasurements:
    """只合并本轮标出的字段；null 可以明确撤回一个旧值，原模型不变。"""
    values = RoomMeasurements.model_validate(previous.model_dump()).model_dump()
    patch = RoomMeasurementPatch.model_validate(patch.model_dump())
    for name in patch.updated_fields:
        values[name] = getattr(patch, name)
    return RoomMeasurements.model_validate(values)
