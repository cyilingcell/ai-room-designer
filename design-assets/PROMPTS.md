# 历史风格参考图

整理日期：2026-12-01。

本目录图片是**历史生成的风格参考，不是当前方案渲染结果**。它仅用于说明材质、配色和自然光氛围，不代表按当前房间尺寸、门窗、家具位置或预算精确还原。

当前产品运行方案：仅接入 DeepSeek API；装修效果图由用户租用的 GPU 服务器运行 Blender 渲染。本历史图片不构成产品运行依赖，也不意味着需要其他生图 API。

## 已完成资产

- 文件：`warm-contemporary.png`
- 尺寸：1536 × 1024 像素，PNG。
- 风格：温暖现代；浅橡木、米白、少量鼠尾草绿。
- 历史生成方式：Codex 内置 image_gen 工具，非 CLI、非项目运行时 API。
- 图像检查：包含一张双人床、一个双门衣柜、一张书桌；横向单幅普通住宅卧室，无文字、水印或人物。图中装饰与家具造型为参考生成内容，没有与当前方案建立尺寸映射。
- 原始文件：`C:\Users\user\.codex\generated_images\01a23033-c986-73f0-82ee-0538d8c0abbb\exec-6f2022f9-56ef-430e-97d4-2bf650955e5c.png`，已原样复制，未编辑。

## 最终提示词（原样记录）

```text
Use case: photorealistic-natural.
Asset type: warm-contemporary style reference photograph for a Chinese room-design app.
Primary request: one exceptionally polished but believable ordinary apartment bedroom, approximately 4.2 by 4.8 metres, ceiling 2.8 metres. This is a style reference, not a measured construction drawing.
Scene: a single comfortable double bed centred against the rear wall, one freestanding two-door wardrobe on the left wall, and one compact functional writing desk beneath or near the daylight window on the right wall. Show all three furniture categories clearly within the same room.
Style: warm contemporary, light oak wood, warm ivory walls, oatmeal linen bedding, a restrained sage-green accent blanket. Coordinated surfaces and tactile realistic materials. Ordinary attainable furniture, quiet uncluttered styling.
Composition: one horizontal landscape image, aspect ratio 3:2, eye-level architectural interior photograph from near the bedroom entrance toward the bed and window, about a 28mm full-frame lens, natural straight verticals. No split screen, no collage, no wide-angle distortion.
Lighting: beautiful soft daylight from the window, subtle warm practical light, realistic bounce light, physically believable shadows, balanced photographic exposure. High-end residential editorial photography, rich but natural texture.
Constraints: exactly one double bed, one two-door wardrobe, and one writing desk. No sofa, no luxury chandelier, no hotel scale, no people, no brands, no letters, no captions, no watermark, no UI. Keep the room calm and practical.
```

## 未完成的原计划

- `quiet-natural`：调用被中断，未取得可恢复的完成结果；没有重新生成。
- `urban-monochrome`：未发起调用。

本次资产整理没有新增图像生成调用，没有修改业务代码。

