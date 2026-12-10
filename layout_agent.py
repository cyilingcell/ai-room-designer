"""让 DeepSeek 在已经通过程序检查的候选中选择一份布局。"""

import json

from openai import APIError, APITimeoutError, OpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent_commands import AgentError
from furniture_schema import Furniture
from layout_planner import LayoutCandidate, validate_layout_proposal
from room_schema import Room


class LayoutChoice(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)

    candidate_id: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=1200)
    unmet_requests: list[str] = Field(max_length=10)


SYSTEM_PROMPT = """
你是 AI Room Designer 的布局建议助手。
程序提供有限数量的候选。根据用户需求，从给定 candidate_id 中选择一份并解释取舍。
你不能生成新坐标，不能增删家具、改变尺寸、房间、门窗或价格；这些需求应记入 unmet_requests。
这些候选只通过了房间边界、家具占地不重叠、演示开门预留区和高家具避让窗前区域的检查。
不能声称通道宽度、椅子拉出空间、柜门开启、行走可达性、采光或装修规范已验证。
desk_to_window_center_m 是书桌中心到最近窗户中心的俯视平面距离，不是家具边缘距离。
候选标签表示搜索策略，不保证满足所有需求；比较实际数据与 metrics 后再作选择。
如果没有候选完全满足要求，选择最接近的一份，并在 unmet_requests 中写明未满足或无法验证的要求。
所有家具的 ID、名称、尺寸和价格保持不变；不要声称已经应用或保存提案。
只输出以下 JSON，包含全部三个字段，不要添加字段：
{"candidate_id":"给定候选ID", "reason":"简短说明推荐理由与取舍", "unmet_requests":[]}
"""


def choose_layout(
    text: str, room: Room, furniture: list[Furniture],
    candidates: list[LayoutCandidate], api_key: str,
) -> LayoutChoice:
    text = text.strip()
    if not text or len(text) > 1000:
        raise AgentError("请输入 1～1000 个字符的布局需求。")
    ids = [candidate.candidate_id for candidate in candidates]
    if not ids or len(ids) != len(set(ids)):
        raise AgentError("没有可用的布局候选，或候选 ID 重复。")
    for candidate in candidates:
        validate_layout_proposal(room, furniture, candidate.furniture)
    if not api_key.strip():
        raise AgentError("尚未提供 DeepSeek API Key。")
    context = {
        "request": text, "room": room.model_dump(),
        "current_furniture": [item.model_dump() for item in furniture],
        "allowed_candidate_ids": ids,
        "candidates": [candidate.model_dump() for candidate in candidates],
    }
    try:
        with OpenAI(api_key=api_key.strip(), base_url="https://api.deepseek.com",
                    timeout=45, max_retries=0) as client:
            response = client.chat.completions.create(
                model="deepseek-flash",
                messages=[{"role": "system", "content": SYSTEM_PROMPT},
                          {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
                response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
                max_tokens=1024,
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
        raise AgentError("模型回复未正常结束，本次没有生成布局建议。")
    content = response.choices[0].message.content
    if not content or not content.strip():
        raise AgentError("模型返回了空回复，请稍后重试。")
    try:
        choice = LayoutChoice.model_validate_json(content)
    except (ValidationError, TypeError):
        raise AgentError("模型回复不符合布局提案格式，本次结果未采用。") from None
    if choice.candidate_id not in ids:
        raise AgentError("模型选择了不存在的布局候选，本次结果未采用。")
    return choice
