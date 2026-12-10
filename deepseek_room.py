import json
from getpass import getpass
from pathlib import Path
from openai import OpenAI, APIError
from pydantic import ValidationError
from room_schema import Room

# 1. 定义 AI 的任务和用户需求
rules = """
你是房间信息提取助手。只提取用户明确提供的房间信息。
尺寸单位为米，未知信息使用 null，不要猜测。
只有用户明确说明时才填写房间形状，不要由面积推算长宽。
只输出 JSON，包含以下七个字段：
{"room_type":null,"width_m":null,"depth_m":null,"height_m":null,"shape":null,"doors":null,"windows":null}
本次门窗信息尚未提供；家具和预算以后再处理。
"""
user_input = input("请描述你的房间：").strip()

if not user_input:
    raise SystemExit("房间描述不能为空。")

# 2. 运行时输入密钥
api_key = getpass("请粘贴 DeepSeek API Key（输入隐藏）：").strip()
if not api_key:
    raise SystemExit("没有输入密钥，程序结束。")

# 3. 调用 DeepSeek
client = OpenAI(
    api_key=api_key,
    base_url="https://api.deepseek.com",
    timeout=60,
    max_retries=0,
)

try:
    print("正在请求 DeepSeek……")
    response = client.chat.completions.create(
        model="deepseek-flash",
        messages=[
            {"role": "system", "content": rules},
            {"role": "user", "content": user_input},
        ],
        response_format={"type": "json_object"},
        extra_body={"thinking": {"type": "disabled"}},
        max_tokens=1024,
    )

    # 4. 解析结果，保存为 JSON 文件
    choice = response.choices[0]
    if choice.finish_reason != "stop":
        raise ValueError("输出没有正常结束")
    room = Room.model_validate_json(choice.message.content or "")
    print("数据校验通过。")
    result = json.dumps(room.model_dump(), ensure_ascii=False, indent=2)
    output = Path(__file__).with_name("room-result.json")
    output.write_text(result, encoding="utf-8")
    print(result)
    print(f"已保存到：{output}")

except APIError as error:
    status = getattr(error, "status_code", None)
    print(f"请求失败：{type(error).__name__}，HTTP 状态：{status}")

except ValidationError as error:
    print("AI 返回的数据未通过校验，本次结果未保存。")
    for issue in error.errors(include_input=False, include_url=False):
        field = ".".join(str(part) for part in issue["loc"])
        print(f"{field}: {issue['msg']}")

except (ValueError, IndexError):
    print("没有收到完整的 JSON 对象，本次结果未保存。")

finally:
    client.close()