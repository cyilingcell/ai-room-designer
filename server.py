"""本地后端：提供页面、理解调整指令，并在校验后保存家具清单。"""

import json
import os
import tempfile
from functools import wraps
from getpass import getpass
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from agent_commands import AgentError, InstructionResult, interpret_instruction, preview_command
from budget_schema import Budget, align_budget
from door_schema import Door
from furniture_catalog import propose_demo_desk, propose_catalog_furniture, list_furniture_templates
from furniture_schema import Furniture, FurnitureType, validate_furniture_layout
from layout_agent import choose_layout
from layout_planner import LayoutCandidate, generate_layout_candidates, validate_layout_proposal
from room_schema import Room
from room_agent import (MeasurementField, RoomMeasurements, extract_room_measurements,
                        revise_room_measurements, merge_room_measurements)
from window_schema import Window
from knowledge_api import knowledge_router
from studio_api import studio_router


PROJECT_DIR = Path(__file__).resolve().parent
PUBLIC_FILES = {
    "room-3d.html",
    "room-preview.html",
    "furniture-controls.js",
    "furniture-editor.js",
    "furniture-library.js",
    "ai-controls.js",
    "furniture-models.js",
    "furniture-definitions.js",
    "furniture-definitions.json",
    "layout-rules.js",
    "door-rules.js",
    "window-rules.js",
    "room-shell.js",
    "budget-controls.js",
    "walk-rules.js",
    "walk-controls.js",
    "room-controls.js",
    "layout-controls.js",
    "openings-controls.js",
    "room-intake.js",
    "knowledge-controls.js",
    "knowledge.css",
    "studio.html",
    "studio.css",
    "studio-type.css",
    "studio.js",
    "room-result.json",
    "furniture.json",
}


class DesignCommandRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    furniture: list[Furniture]
    selected_id: str | None = None


class RoomDimensionsRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    # 限制当前网页单间预览的范围，避免创建过大的网格。
    width_m: float = Field(gt=0, le=50)
    depth_m: float = Field(gt=0, le=50)
    height_m: float = Field(gt=0, le=10)
    expected_room: Room


class AddDeskRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    expected_room: Room
    expected_furniture: list[Furniture]


class AddFurnitureRequest(AddDeskRequest):
    type: FurnitureType
    width_m: float = Field(gt=0, le=50)
    depth_m: float = Field(gt=0, le=50)
    height_m: float = Field(gt=0, le=10)


class RemoveFurnitureRequest(AddDeskRequest):
    furniture_id: str = Field(min_length=1, pattern=r"\S")


class RoomOpeningsRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    doors: list[Door] | None = Field(max_length=16)
    windows: list[Window] | None = Field(max_length=16)
    expected_room: Room
    expected_furniture: list[Furniture]


class LayoutProposalRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    expected_room: Room
    furniture: list[Furniture]


class LayoutProposalResponse(BaseModel):
    kind: Literal["proposal"] = "proposal"
    base_room: Room
    base_furniture: list[Furniture]
    candidate: LayoutCandidate
    candidate_count: int
    reason: str
    unmet_requests: list[str]


class RoomMeasurementsRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    expected_room: Room
    previous_measurements: RoomMeasurements | None = None


class RoomMeasurementsResponse(BaseModel):
    kind: Literal["room_measurements"] = "room_measurements"
    base_room: Room
    measurements: RoomMeasurements
    updated_fields: list[MeasurementField] = Field(default_factory=list)


def write_furniture_file(target: Path, furniture: list[Furniture]) -> None:
    # Manual deletion must respect the same "do not auto-add it back" policy as AI deletion.
    if target.name=="furniture.json" and target.exists():
        try: previous=TypeAdapter(list[Furniture]).validate_json(target.read_text(encoding="utf-8"))
        except ValueError: previous=[]
        retained={f.id for f in furniture}
        hidden={f.type for f in previous if f.id not in retained and f.type in ("nightstand","chair")}
        if hidden:
            from inventory_storage import read_state,commit
            state=read_state(target.parent)
            state["suppressed_suggestions"]=sorted(set(state["suppressed_suggestions"])|hidden)
            commit(target.parent,{"furniture.json":[f.model_dump() for f in furniture],"studio-data/inventory-state.json":state},write_json_file)
            return
    write_json_file(target, [item.model_dump() for item in furniture])


def write_json_file(target: Path, data) -> None:
    """先写完整的临时文件，再替换正式文件，避免留下半份 JSON。"""
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.stem}-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, target)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def save_library_change(folder: Path, room: Room, previous: list[Furniture], updated: list[Furniture]):
    """先保留修改前的方案，再保存新清单；预算文件由原预算接口单独管理。"""
    budget_path = folder / "budget.json"
    budget = Budget.model_validate_json(budget_path.read_text(encoding="utf-8")) if budget_path.exists() else None
    backup_dir = folder / "backups"
    backup_dir.mkdir(exist_ok=True)
    write_json_file(backup_dir / "furniture-before-library-change.json", {
        "room": room.model_dump(), "furniture": [item.model_dump() for item in previous],
        "budget": None if budget is None else budget.model_dump(),
    })
    write_furniture_file(folder / "furniture.json", updated)


def create_app(project_dir: Path = PROJECT_DIR, *, api_key: str = "", renderer=None) -> FastAPI:
    folder = Path(project_dir).resolve()
    application = FastAPI(title="AI Room Designer · 本地原型")
    # 密钥只保留在本次 Python 进程里，不发送给网页或写进方案文件。
    application.state.deepseek_api_key = api_key.strip()
    # 同一进程内，房间和家具的写入逐个完成，避免交叉保存破坏约束。
    plan_write_lock = Lock()

    def serialized_plan_write(handler):
        @wraps(handler)
        def locked(*args, **kwargs):
            with plan_write_lock:
                return handler(*args, **kwargs)
        return locked

    # 浏览器访问这个地址，可以检查后端是否已经启动。
    @application.get("/api/health")
    def health():
        return {"status": "ok", "service": "room-designer"}

    @application.get("/api/furniture-catalog")
    def furniture_catalog(response: Response, extended: bool=False):
        response.headers["Cache-Control"] = "no-store"
        return {"items": list_furniture_templates(extended=extended), "max_per_type": 1}

    def read_library_plan(request: AddDeskRequest):
        try:
            room = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
            furniture = TypeAdapter(list[Furniture]).validate_json((folder / "furniture.json").read_text(encoding="utf-8"))
            validate_furniture_layout(room, furniture)
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取有效的房间或家具方案。") from None
        if room.model_dump() != request.expected_room.model_dump() or \
            [item.model_dump() for item in furniture] != [item.model_dump() for item in request.expected_furniture]:
            raise HTTPException(409, "方案已变化，请重新载入页面后增删家具。")
        return room, furniture

    @application.post("/api/furniture/add")
    @serialized_plan_write
    def add_furniture(request: AddFurnitureRequest):
        room, furniture = read_library_plan(request)
        try:
            sizes = {field: getattr(request, field) for field in ("width_m", "depth_m", "height_m")}
            item = propose_catalog_furniture(room, furniture, request.type, request.type + "-" + uuid4().hex, sizes)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        try:
            save_library_change(folder, room, furniture, [*furniture, item])
        except (OSError, ValueError):
            raise HTTPException(500, "未能备份并保存家具清单，请检查方案文件后重试。") from None
        return {"status": "saved", "item": item.model_dump(), "count": len(furniture) + 1, "backup_saved": True}

    @application.post("/api/furniture/remove")
    @serialized_plan_write
    def remove_furniture(request: RemoveFurnitureRequest):
        room, furniture = read_library_plan(request)
        if not any(item.id == request.furniture_id for item in furniture):
            raise HTTPException(400, "当前所选家具不存在，请重新载入页面后核对。")
        updated = [item for item in furniture if item.id != request.furniture_id]
        try:
            validate_furniture_layout(room, updated)
            save_library_change(folder, room, furniture, updated)
        except (OSError, ValueError):
            raise HTTPException(500, "未能备份并保存家具清单，请检查方案文件后重试。") from None
        return {"status": "saved", "removed_id": request.furniture_id, "count": len(updated), "backup_saved": True}

    @application.post("/api/room-measurements", response_model=RoomMeasurementsResponse)
    def room_measurements(request: RoomMeasurementsRequest):
        text = request.text.strip()
        if not text:
            raise HTTPException(400, "请输入房间尺寸描述。")
        try:
            current = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取有效的房间信息，请先检查房间数据。") from None
        if current.model_dump() != request.expected_room.model_dump():
            raise HTTPException(409, "房间信息已变化，请重新载入页面后提取尺寸。")
        key = application.state.deepseek_api_key
        if not key:
            raise HTTPException(503, "尚未设置 DeepSeek 密钥，请重新运行 server.py 并在终端输入密钥。")
        try:
            if request.previous_measurements is None:
                measurements = extract_room_measurements(text, key)
                updated_fields = [name for name, value in measurements.model_dump().items() if value is not None]
            else:
                patch = revise_room_measurements(text, request.previous_measurements, key)
                measurements = merge_room_measurements(request.previous_measurements, patch)
                updated_fields = patch.updated_fields
        except AgentError as error:
            raise HTTPException(502, str(error)) from None
        except ValueError:
            raise HTTPException(502, "本轮尺寸更新未通过校验，已有记录保持不变。") from None
        try:
            latest = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(409, "房间信息无法复核，请重新载入页面后重试。") from None
        if latest.model_dump() != current.model_dump():
            raise HTTPException(409, "等待期间房间信息已变化，请重新载入页面后重试。")
        # 这里只提取和返回信息；现有尺寸表单负责人工补充、布局校验与保存。
        return RoomMeasurementsResponse(base_room=current, measurements=measurements, updated_fields=updated_fields)

    @application.post("/api/layout-proposal", response_model=LayoutProposalResponse)
    def layout_proposal(request: LayoutProposalRequest):
        text = request.text.strip()
        if not text:
            raise HTTPException(400, "请输入完整的布局需求。")
        try:
            room = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取有效的房间信息，请先检查房间数据。") from None
        if room.model_dump() != request.expected_room.model_dump():
            raise HTTPException(409, "房间信息已变化，请重新载入页面后生成布局建议。")
        try:
            # 当前网页清单可以包含尚未保存、但已经应用的手动调整。
            candidates = generate_layout_candidates(room, request.furniture)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if len(candidates) < 2:
            raise HTTPException(400, "本次有限搜索只找到当前布局，请调整家具后重试；没有请求 AI。")
        key = application.state.deepseek_api_key
        if not key:
            raise HTTPException(503, "尚未设置 DeepSeek 密钥，请重新运行 server.py 并在终端输入密钥。")
        try:
            choice = choose_layout(text, room, request.furniture, candidates, key)
        except AgentError as error:
            raise HTTPException(502, str(error)) from None
        selected = next((candidate for candidate in candidates if candidate.candidate_id == choice.candidate_id), None)
        if selected is None:
            raise HTTPException(502, "AI 选择了不存在的布局候选，本次结果未采用。")
        try:
            selected = selected.model_copy(update={"furniture":
                validate_layout_proposal(room, request.furniture, selected.furniture)})
        except ValueError:
            raise HTTPException(400, "布局提案未通过复核，请重新生成。") from None
        # 等待 AI 期间，另一个页面可能修改了房间；这时不能返回旧房间的提案。
        try:
            latest = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(409, "房间信息无法复核，请重新载入页面后重试。") from None
        if latest.model_dump() != room.model_dump():
            raise HTTPException(409, "等待期间房间信息已变化，请重新载入页面后生成建议。")
        # 生成和应用都不写文件；仍由“保存方案”决定何时保留调整。
        return LayoutProposalResponse(base_room=room, base_furniture=request.furniture,
            candidate=selected, candidate_count=len(candidates), reason=choice.reason,
            unmet_requests=choice.unmet_requests)

    @application.post("/api/furniture/add-desk")
    def add_demo_desk(request: AddDeskRequest):
        with plan_write_lock:
            try:
                room = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
                furniture = TypeAdapter(list[Furniture]).validate_json(
                    (folder / "furniture.json").read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                raise HTTPException(409, "无法读取有效的房间或家具数据。") from None
            if room.model_dump() != request.expected_room.model_dump() or \
                [item.model_dump() for item in furniture] != [item.model_dump() for item in request.expected_furniture]:
                raise HTTPException(409, "方案已变化，请重新载入页面后再添加书桌。")
            if any(item.type == "desk" for item in furniture):
                raise HTTPException(409, "演示书桌已经存在，请在家具列表中选择它编辑。")
            try:
                desk = propose_demo_desk(room, furniture, "desk-" + uuid4().hex)
            except ValueError as error:
                raise HTTPException(400, str(error)) from None
            try:
                write_furniture_file(folder / "furniture.json", [*furniture, desk])
            except OSError:
                raise HTTPException(500, "书桌添加失败，家具文件未能更新，请重试。") from None
            return {"status": "saved", "item": desk.model_dump(), "count": len(furniture) + 1}

    @application.post("/api/room-dimensions")
    @serialized_plan_write
    def save_room_dimensions(request: RoomDimensionsRequest):
        try:
            current = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
            furniture = TypeAdapter(list[Furniture]).validate_json(
                (folder / "furniture.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取有效的房间或家具信息，请先检查项目数据。") from None
        if current.model_dump() != request.expected_room.model_dump():
            raise HTTPException(409, "房间信息已变化，请重新载入页面后再修改尺寸。")
        if current.shape != "矩形":
            raise HTTPException(400, "当前尺寸表单只支持矩形房间。")
        try:
            candidate = Room.model_validate({**current.model_dump(), "width_m": request.width_m,
                "depth_m": request.depth_m, "height_m": request.height_m})
            validate_furniture_layout(candidate, furniture)
        except ValidationError as error:
            detail = "；".join(issue["msg"] for issue in error.errors(include_input=False, include_url=False))
            raise HTTPException(400, "尺寸修改未通过检查：" + detail) from None
        except ValueError as error:
            raise HTTPException(400, "尺寸修改未通过检查：" + str(error)) from None
        try:
            write_json_file(folder / "room-result.json", candidate.model_dump())
        except OSError:
            raise HTTPException(500, "房间尺寸保存失败，请检查项目目录的写入权限。") from None
        return {"status": "saved", "room": candidate.model_dump()}

    @application.post("/api/room-openings")
    @serialized_plan_write
    def save_room_openings(request: RoomOpeningsRequest):
        try:
            room = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
            furniture = TypeAdapter(list[Furniture]).validate_json(
                (folder / "furniture.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取有效的房间或家具数据。") from None
        if room.model_dump() != request.expected_room.model_dump() or \
                [item.model_dump() for item in furniture] != [item.model_dump() for item in request.expected_furniture]:
            raise HTTPException(409, "方案已变化，请重新载入页面后修改门窗。")
        try:
            candidate = Room.model_validate({**room.model_dump(),
                "doors": None if request.doors is None else [item.model_dump() for item in request.doors],
                "windows": None if request.windows is None else [item.model_dump() for item in request.windows]})
            validate_furniture_layout(candidate, furniture)
        except ValidationError as error:
            detail = "；".join(issue["msg"] for issue in error.errors(include_input=False, include_url=False))
            raise HTTPException(400, "门窗修改未通过检查：" + detail) from None
        except ValueError as error:
            raise HTTPException(400, "门窗修改未通过检查：" + str(error)) from None
        try:
            write_json_file(folder / "room-result.json", candidate.model_dump())
        except OSError:
            raise HTTPException(500, "门窗保存失败，请检查项目目录的写入权限。") from None
        return {"status": "saved", "room": candidate.model_dump()}

    def budget_furniture_ids():
        try:
            furniture = TypeAdapter(list[Furniture]).validate_json(
                (folder / "furniture.json").read_text(encoding="utf-8")
            )
            ids = [item.id for item in furniture]
            if any(not item_id.strip() for item_id in ids) or len(set(ids)) != len(ids):
                raise ValueError("家具 ID 无效")
            return ids
        except (OSError, ValueError):
            raise HTTPException(409, "无法读取有效的家具清单，请先检查 furniture.json。") from None

    @application.get("/api/budget", response_model=Budget)
    def read_budget(response: Response):
        response.headers["Cache-Control"] = "no-store"
        ids = budget_furniture_ids()
        try:
            saved = Budget.model_validate_json((folder / "budget.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = None
        except (OSError, ValueError):
            raise HTTPException(409, "预算文件无法读取或格式有误，请检查 budget.json。") from None
        return align_budget(saved, ids)

    @application.post("/api/budget")
    def save_budget(budget: Budget):
        if {item.furniture_id for item in budget.items} != set(budget_furniture_ids()):
            raise HTTPException(409, "家具清单已变化，本次预算未保存，请刷新页面后重新填写。")
        try:
            write_json_file(folder / "budget.json", budget.model_dump())
        except OSError:
            raise HTTPException(500, "预算保存失败，请检查项目目录的写入权限。") from None
        return {"status": "saved", "budget": budget.model_dump()}

    # 网页会将当前家具清单作为 JSON 发送到这里。
    @application.post("/api/furniture")
    @serialized_plan_write
    def save_furniture(furniture: list[Furniture]):
        try:
            room = Room.model_validate_json(
                (folder / "room-result.json").read_text(encoding="utf-8")
            )
        except (OSError, ValidationError) as error:
            raise HTTPException(409, "无法读取有效的房间信息，请先检查房间数据。") from error

        try:
            validate_furniture_layout(room, furniture)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

        try:
            write_furniture_file(folder / "furniture.json", furniture)
        except OSError as error:
            raise HTTPException(500, "文件保存失败，请检查项目目录的写入权限。") from error
        return {"status": "saved", "count": len(furniture)}

    @application.post("/api/design-command", response_model=InstructionResult)
    def design_command(request: DesignCommandRequest):
        text = request.text.strip()
        if not text:
            raise HTTPException(400, "请输入完整的家具调整指令。")
        try:
            room = Room.model_validate_json(
                (folder / "room-result.json").read_text(encoding="utf-8")
            )
        except (OSError, ValidationError) as error:
            raise HTTPException(409, "无法读取有效的房间信息，请先检查房间数据。") from error

        # 使用网页提交的当前清单，包含用户尚未保存的手动调整。
        try:
            validate_furniture_layout(room, request.furniture)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if request.selected_id is not None and not any(
            item.id == request.selected_id for item in request.furniture
        ):
            raise HTTPException(400, "当前选中的家具不存在，请刷新页面后重试。")

        key = application.state.deepseek_api_key
        if not key:
            raise HTTPException(503, "尚未设置 DeepSeek 密钥，请重新运行 server.py 并在终端输入密钥。")
        try:
            result = interpret_instruction(
                text, room, request.furniture, request.selected_id, key
            )
        except AgentError as error:
            raise HTTPException(502, str(error)) from None

        if result.command is not None:
            try:
                preview_command(room, request.furniture, result.command)
            except ValidationError:
                raise HTTPException(400, "候选操作参数无效，本次调整已取消。") from None
            except ValueError as error:
                raise HTTPException(400, str(error) + "本次调整已取消。") from None
            result.message = "候选操作通过校验，等待网页应用。"
        # 此接口只返回已校验的操作；原来的保存接口负责写文件。
        return result

    application.include_router(knowledge_router(folder))
    application.include_router(studio_router(folder, plan_write_lock, write_json_file, renderer=renderer))

    @application.get("/design-assets/{filename}")
    def design_asset(filename: str):
        # 仅公开维护者加入的参考资产，不开放任意目录。
        if filename not in {"warm-contemporary.png"} or not (folder / "design-assets" / filename).is_file():
            raise HTTPException(404, "参考图片不存在。")
        return FileResponse(folder / "design-assets" / filename)

    # 同一个服务继续提供三维页面与引擎文件。
    @application.get("/")
    def home():
        return RedirectResponse("/studio.html")

    application.mount(
        "/vendor", StaticFiles(directory=folder / "vendor"), name="vendor"
    )

    @application.get("/{filename}")
    def public_file(filename: str):
        if filename not in PUBLIC_FILES or not (folder / filename).is_file():
            raise HTTPException(404, "文件不存在。")
        return FileResponse(
            folder / filename, headers={"Cache-Control": "no-store"}
        )

    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    app.state.deepseek_api_key = getpass(
        "请粘贴 DeepSeek API Key（输入隐藏；回车仅查看历史与手动工具，不生成新AI布局）："
    ).strip()
    print("DeepSeek布局设计、AI指令与知识摘录已启用。" if app.state.deepseek_api_key else "本次启用历史、手动工具和本地知识检索；生成新布局需要DeepSeek密钥。")
    uvicorn.run(app, host="127.0.0.1", port=8000)
