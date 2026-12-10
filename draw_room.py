from html import escape
from pathlib import Path
import webbrowser
from pydantic import ValidationError
from room_schema import Room

# 1. 读取并校验已经保存的房间信息
folder = Path(__file__).resolve().parent
try:
    room = Room.model_validate_json(
        (folder / "room-result.json").read_text(encoding="utf-8")
    )
except (OSError, ValidationError):
    raise SystemExit("读取或校验失败，请先运行 room_schema.py 检查数据。")

if room.width_m is None or room.depth_m is None or room.shape is None:
    raise SystemExit("请先补充房间宽度、进深和形状。")
if room.shape != "矩形":
    raise SystemExit("当前预览支持矩形房间，不规则房间需要轮廓数据。")

# 2. 将宽度和进深按同一比例缩放
longest = max(room.width_m, room.depth_m)
draw_width = 460 * (room.width_m / longest)
draw_depth = 460 * (room.depth_m / longest)
margin = 70
name = escape(room.room_type or "房间")
height = "待补充" if room.height_m is None else f"{room.height_m:g} 米"
area = room.width_m * room.depth_m

# 3. 生成 HTML 页面和 SVG 图形
page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name} · 房间平面预览</title>
<style>
body {{ margin: 0; background: #f3f6f4; color: #273e34;
       font: 16px/1.7 "Microsoft YaHei", sans-serif; }}
main {{ max-width: 680px; margin: 24px auto; padding: 24px;
       background: white; border-radius: 12px; }}
h1 {{ font-size: 24px; margin: 0; }}
p {{ color: #65746b; }}
svg {{ display: block; width: 100%; max-height: 65vh; }}
</style>
</head>
<body>
<main>
<h1>{name} · 空房间平面图</h1>
<p>宽 {room.width_m:g} 米 · 进深 {room.depth_m:g} 米 · 层高 {height}</p>
<svg xmlns="http://www.w3.org/2000/svg"
     viewBox="0 0 {draw_width + 2 * margin} {draw_depth + 2 * margin}"
     role="img" aria-label="宽{room.width_m:g}米、进深{room.depth_m:g}米的矩形房间">
  <rect x="{margin}" y="{margin}" width="{draw_width}" height="{draw_depth}"
        fill="#e9f1eb" stroke="#315b45" stroke-width="3"/>
  <text x="{margin + draw_width / 2}" y="45"
        text-anchor="middle" font-size="18">{room.width_m:g} 米</text>
  <text transform="translate(30 {margin + draw_depth / 2}) rotate(-90)"
        text-anchor="middle" font-size="18">{room.depth_m:g} 米</text>
  <text x="{margin + draw_width / 2}" y="{margin + draw_depth / 2}"
        text-anchor="middle" dominant-baseline="middle"
        font-size="24" fill="#315b45">{area:.2f} ㎡</text>
</svg>
<p>图形按输入宽深比例缩放显示。门窗尚未录入。</p>
</main>
</body>
</html>
"""

# 4. 保存页面，并用默认浏览器打开
output = folder / "room-preview.html"
output.write_text(page, encoding="utf-8")
print(f"已生成房间预览：{output}")
webbrowser.open(output.as_uri())