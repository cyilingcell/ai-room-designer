# AI 房间设计工作台

用中文描述家具布局需求，在浏览器里核对和编辑方案，再用 Blender 生成效果图。以「加一个宽 1.1 米的玄关台，其他家具不动」为例，系统保留指定的宽度和原有家具的位置，把补出的深度和高度标记为估算值。

**[打开交互演示](https://room-layout-showcase.allegramarzan93.chatgpt.site/)**

演示页使用公开样例，可以旋转三维房间、点选家具、回放添加玄关台的过程，以及对比简化沙发和精细绒面模型。案例和效果图已提前准备。

![公开样例的 Blender 效果图，玄关台位于灰色沙发左侧](docs/demo-room.webp)

## 从一句话到效果图

1. **理解需求。** DeepSeek 根据中文指令和房间数据，给出结构化的家具变更、坐标和朝向。
2. **核对布局。** Python 校验家具是否越界、重叠或侵占门窗预留区。发生冲突时，把具体原因反馈给模型修正。用户查看候选方案后决定是否采用。
3. **编辑和出图。** Three.js 提供三维预览、尺寸编辑和视角切换。Blender Cycles 按同一份布局，在独立的 GPU 渲染服务上生成效果图。精细沙发在浏览器和 Blender 中共用同一份 GLB 模型。

## 在 Windows 本地运行

准备 Python 3 和支持 WebGL 的浏览器。在仓库根目录打开 PowerShell，用下面的命令创建环境并启动服务。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r render_worker/requirements.txt openai
.\.venv\Scripts\python.exe server.py
```

启动时可以直接按回车，用仓库自带的模拟主卧体验手动编辑和三维预览。要生成新的 AI 布局，在启动提示处输入自己的 DeepSeek API Key。

- 在浏览器打开 `http://127.0.0.1:8000/studio.html` 进入设计工作台。
- 在浏览器打开 `http://127.0.0.1:8000/room-3d.html` 查看和编辑三维房间。

### 接入 GPU 渲染

将源码放到可通过 SSH 登录的 NVIDIA GPU Linux 主机。安装 Blender 4.5 LTS 后，在服务器项目根目录运行 `bash render_worker/setup-server.sh`，将生成的 `.render-env` 中的 `BLENDER_BIN` 指向 Blender，然后运行 `bash render_worker/start-server.sh`。服务监听服务器的 `127.0.0.1:8091`。

在 Windows 的本地项目根目录创建 `gpu-connection.local.json`。按照下方示例填入自己的 SSH 主机、端口、用户名和服务器项目路径。

```json
{
  "host": "gpu.example.com",
  "user": "ubuntu",
  "port": 22,
  "remote_dir": "/home/ubuntu/room-designer"
}
```

双击 `START_GPU_STUDIO.cmd`，按提示通过 SSH 连接。将 API Key、渲染令牌和本机连接配置保存在各自的运行环境中。

## 源码导航

| 文件 | 用途 |
| --- | --- |
| [server.py](server.py) · [studio_api.py](studio_api.py) | 本地 FastAPI 服务、候选方案和渲染任务 |
| [ai_layout_designer.py](ai_layout_designer.py) · [design_geometry.py](design_geometry.py) | DeepSeek 布局提案、几何核验与修正反馈 |
| [studio.html](studio.html) · [room-3d.html](room-3d.html) | 设计工作台和可编辑的三维房间 |
| [furniture-definitions.json](furniture-definitions.json) · [furniture-models.js](furniture-models.js) | 目录、自定义家具定义与网页模型 |
| [render_worker/](render_worker/) | Blender 场景构建与 Cycles GPU 服务 |

## 素材署名

- Three.js 采用 MIT 许可证。 [许可证](vendor/THREE-LICENSE.txt)
- 精细沙发来自 Eric Chadwick 为 Wayfair 制作的 GlamVelvetSofa，采用 CC BY 4.0。 [来源与改动说明](vendor/furniture/CREDITS.txt)
