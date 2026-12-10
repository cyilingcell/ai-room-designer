"""效果图工作台：空间要求与设计方向 → 几何求解／核验 → 自有GPU渲染 → 显式采用。"""
import hashlib
import json
import re
import sqlite3
import time
from typing import Literal
from pathlib import Path
from threading import Event,RLock
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import Field, TypeAdapter

from budget_schema import Budget, align_budget
from furniture_schema import Furniture, validate_furniture_layout
from furniture_definitions import LEGACY_TYPES
from knowledge_schema import StrictModel
from layout_planner import validate_layout_proposal
from ai_layout_designer import AIPlanningError,generate_ai_layouts
from design_geometry import recheck_stored_candidate
from design_planner import design_evidence, fresh_evidence
from render_client import RenderClient, RenderConnectionError
from render_contract import PRESETS, RenderScene, STYLES, StyleId
from render_worker.service import atomic_json, validate_png
from room_schema import Room
from spatial_commands import validate_constraints
from spatial_solver import assert_required
from furniture_inventory import suggestion_state
from inventory_storage import read_state, read_budget, commit, recover, restored_budget


class ProposalRequest(StrictModel):
    request_id: str | None = Field(default=None,pattern=r"^[a-f0-9]{32}$")
    brief: str = Field(min_length=2, max_length=1000)
    style_id: StyleId
    expected_room: Room
    expected_furniture: list[Furniture] = Field(max_length=12)
    expected_suppressed_suggestions: list[Literal["nightstand","chair"]] | None = Field(default=None,max_length=2)
    use_deepseek: bool = True  # Legacy client compatibility; new studio always uses DeepSeek.
    spatial_answers: dict[str, str] = Field(default_factory=dict, max_length=20)
    clarification_id: str | None = Field(default=None,pattern=r"^[a-f0-9]{32}$")
    answers: dict[str,str] = Field(default_factory=dict,max_length=4)
    context_plan_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    context_candidate_id: str | None = Field(default=None, min_length=1, max_length=100)


class RenderRequest(StrictModel):
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    quality: str = Field(pattern=r"^(preview|final)$", default="preview")
    viewpoint: str = Field(pattern=r"^(overview|reverse)$", default="overview")
    candidate_id: str = Field(min_length=1, max_length=100)


class AdoptRequest(StrictModel):
    candidate_id: str = Field(min_length=1, max_length=100)
    expected_room: Room
    expected_furniture: list[Furniture] = Field(max_length=12)
    expected_suppressed_suggestions: list[Literal["nightstand","chair"]] | None = Field(default=None,max_length=2)


def studio_router(folder, plan_write_lock, writer, *, renderer=None):
    folder = Path(folder)
    root = folder / "studio-data"
    with plan_write_lock: recover(folder)
    client = renderer or RenderClient()
    state_lock = RLock()
    design_executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix="deepseek-layout")
    active_designs = {}
    active_diagnostics = set()
    closing = Event()
    @asynccontextmanager
    async def design_lifespan(app):
        try: yield
        finally:
            closing.set()
            design_executor.shutdown(wait=False,cancel_futures=True)
    router = APIRouter(prefix="/api/studio", tags=["studio"],lifespan=design_lifespan)

    def safe_path(kind, item_id):
        if not re.fullmatch(r"[a-f0-9]{32}", item_id):
            raise HTTPException(404, "记录不存在。")
        return root / kind / (item_id + ".json")

    def load(kind, item_id):
        try:
            return json.loads(safe_path(kind, item_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(404, "记录不存在。") from None

    def current():
        try:
            room = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
            furniture = TypeAdapter(list[Furniture]).validate_json((folder / "furniture.json").read_text(encoding="utf-8"))
            validate_furniture_layout(room, furniture)
            return room, furniture
        except (ValueError, OSError):
            raise HTTPException(409, "当前房间信息不完整，请先在房间设置中核对。") from None

    def same(room, items, expected_room, expected_furniture):
        try:
            return room.model_dump() == Room.model_validate(expected_room).model_dump() and [f.model_dump() for f in items] == [Furniture.model_validate(f).model_dump() for f in expected_furniture]
        except ValueError: return False

    def plan_matches(room,items,plan,chosen):
        state=read_state(folder)
        return (same(room,items,plan["base_room"],plan["base_furniture"]) and state==plan.get("base_inventory_state",{"suppressed_suggestions":[]})) or \
               (same(room,items,plan["base_room"],chosen["furniture"]) and state=={"suppressed_suggestions":chosen.get("suppressed_suggestions",[])})

    def candidate(plan, candidate_id):
        result = next((c for c in plan["candidates"] if c["candidate_id"] == candidate_id), None)
        if not result:
            raise HTTPException(400, "布局候选不存在。")
        original = [Furniture.model_validate(f) for f in plan["base_furniture"]]
        proposed = [Furniture.model_validate(f) for f in result["furniture"]]
        room = Room.model_validate(plan["base_room"])
        try:
            if plan.get("spatial_version")=="deepseek-layout-v1":
                recheck_stored_candidate(plan,result)
                return result
            validate_layout_proposal(room, original, proposed)
            constraints = validate_constraints(plan.get("constraints", {}).get("spatial", []), room, original)
            baseline = [Furniture.model_validate(f) for f in plan.get("instruction_base_furniture",plan["base_furniture"])]
            assert_required(room, baseline, proposed, constraints)
            # Preserve untouched pieces for a targeted edit, including after stored-plan corruption.
            if constraints and not plan.get("constraints", {}).get("allow_rearrange",False):
                targeted = {c.furniture_id for c in constraints if c.kind != "keep"}
                if any(a != b for a,b in zip(baseline,proposed) if a.id not in targeted):
                    raise ValueError("所选方案移动了未授权调整的家具，请重新生成。")
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        except (KeyError,TypeError):
            raise HTTPException(409,"这套历史方案缺少核验信息，请重新生成后再渲染或采用。") from None
        return result

    @router.get("/bootstrap")
    def bootstrap(response: Response, http: Request):
        response.headers["Cache-Control"] = "no-store"
        with plan_write_lock:
            room, items = current()
            inventory_state=read_state(folder)
        try:
            budget = Budget.model_validate_json((folder / "budget.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            budget = None
        aligned = align_budget(budget, [f.id for f in items])
        return {"room": room.model_dump(), "furniture": [f.model_dump() for f in items],
                "budget": aligned.model_dump(), "styles": list(STYLES.values()),
                "inventory_state":inventory_state,
                "data_status": "demo" if any(f.name.startswith(("演示", "模拟")) for f in items) else "unverified",
                "renderer_configured": client.configured,
                "ai_configured": bool(http.app.state.deepseek_api_key),
                "ai_required":True,"ai_test_mode":bool(getattr(http.app.state,"layout_test_mode",False)),
                "layout_revision":"open-furniture-v1",
                "rendering": "自有GPU服务器 · Blender Cycles · 无生图模型API"}

    @router.get("/connection")
    def connection():
        try:
            return {"connected": True, **client.health()}
        except RenderConnectionError as error:
            return {"connected": False, "message": str(error)}

    def prepare_proposal(request, http, progress=None, *, diagnostics_id=None):
        with plan_write_lock:
            room,furniture=current()
            base_inventory_state=read_state(folder)
            if not same(room,furniture,request.expected_room.model_dump(),[f.model_dump() for f in request.expected_furniture]):
                raise HTTPException(409,"房间或家具已经变化，请刷新后重新生成。")
            if request.expected_suppressed_suggestions is not None and sorted(request.expected_suppressed_suggestions)!=base_inventory_state["suppressed_suggestions"]:
                raise HTTPException(409,"自动搭配设置已经变化，请刷新后重新生成。")
        try:
            RenderScene(room=room,furniture=furniture,style_id=request.style_id)
        except ValueError:
            raise HTTPException(400,"请先确认矩形房间尺寸和门窗信息，再生成设计。") from None
        def pending(status,message,**fields):
            return {"status":status,"message":message,"candidates":[],"questions":[],**fields}
        if not http.app.state.deepseek_api_key:
            return pending("ai_not_configured","本工作台由DeepSeek理解需求并生成布局。请重启启动窗口并输入DeepSeek API Key；当前可继续查看历史与手动工具。")
        if request.spatial_answers:
            raise HTTPException(409,"确认问题的协议已更新，请按Ctrl+F5刷新页面后重试。")
        if bool(request.context_plan_id)!=bool(request.context_candidate_id):
            raise HTTPException(400,"继续调整需要指定方案及候选。")
        planning_furniture=furniture; parent_context=None; planning_suppressed=base_inventory_state["suppressed_suggestions"]
        if request.context_plan_id:
            parent=load("plans",request.context_plan_id); chosen=candidate(parent,request.context_candidate_id)
            if not plan_matches(room,furniture,parent,chosen):
                raise HTTPException(409,"原方案对应的房间已改变，请从当前布局重新生成。")
            planning_furniture=[Furniture.model_validate(f) for f in chosen["furniture"]]
            planning_suppressed=chosen.get("suppressed_suggestions",[])
            parent_context={"brief":parent["brief"],"furniture":chosen["furniture"],
                "requirements":[r for r in parent.get("understanding",[]) if r.get("verification")!="inventory"],
                "suppressed_suggestions":planning_suppressed,
                "requirement_sources":parent.get("requirement_sources",[parent["brief"]])}
        binding={"brief":request.brief,"style_id":request.style_id,"base_room":room.model_dump(),
            "base_furniture":[f.model_dump() for f in furniture],"context_plan_id":request.context_plan_id,
            "inventory_state":base_inventory_state,
            "context_candidate_id":request.context_candidate_id}
        signature=hashlib.sha256(json.dumps(binding,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        clarifications=[]; clarification_record=None
        if request.clarification_id:
            clarification_record=load("clarifications",request.clarification_id)
            if clarification_record["signature"]!=signature or time.time()-clarification_record["created_at"]>7200:
                raise HTTPException(409,"这组确认已过期或需求已经改变，请重新生成。")
            questions=clarification_record["questions"]; by_id={q["id"]:q for q in questions}
            if set(request.answers)-set(by_id) or any(not value.strip() or len(value)>500 for value in request.answers.values()):
                raise HTTPException(400,"确认回答无效，请回答当前问题。")
            answers={**clarification_record.get("answers",{}),**request.answers}
            for key,value in answers.items():
                q=by_id[key]
                if not q["allow_free_text"] and value not in {o["value"] for o in q["options"]}:
                    raise HTTPException(400,"请使用当前问题提供的选项。")
            if clarification_record.get("completed_answers")==answers and "result" in clarification_record:
                return clarification_record["result"]
            clarification_record["answers"]=answers
            atomic_json(safe_path("clarifications",request.clarification_id),clarification_record)
            remaining=[q for q in questions if q["id"] not in answers]
            if remaining:
                return pending("clarification_required",clarification_record["message"],questions=remaining,clarification_id=request.clarification_id)
            clarifications=list(clarification_record["clarifications"])
            for q in questions:
                value=answers[q["id"]]
                label=next((o["label"] for o in q["options"] if o["value"]==value),value.strip())
                clarifications.append({"question":q["question"],"answer":label,"source_text":q["source_text"]})
            if len(clarifications)>12:
                return pending("clarification_limit","本次确认轮次较多，请把已确定的要求整理为一句新需求后重新生成。")
        elif request.answers:
            raise HTTPException(400,"回答需要对应当前确认记录，请重新生成。")
        sources=[]; notes=[]
        try:
            sources=design_evidence(folder,request.brief,STYLES[request.style_id]["name"])
        except (OSError,ValueError,sqlite3.Error):
            notes.append("本次参考检索未完成；DeepSeek将根据已有房间资料设计，不编造资料出处。")
        diagnostics_id=diagnostics_id or uuid4().hex
        diagnostic_record={"id":diagnostics_id,"version":1,"created_at":time.time(),"status":"running",
            "input":{"brief":request.brief,"style_id":request.style_id,"base_room":room.model_dump(),
                     "instruction_base_furniture":[f.model_dump() for f in planning_furniture],
                     "suppressed_suggestions":planning_suppressed,
                     "clarifications":clarifications,"context_plan_id":request.context_plan_id,"context_candidate_id":request.context_candidate_id},
            "rounds":[]}
        diagnostic_path=safe_path("design-diagnostics",diagnostics_id)
        with state_lock:
            atomic_json(diagnostic_path,diagnostic_record)
            active_diagnostics.add(diagnostics_id)
        def save_round(record):
            rounds=diagnostic_record["rounds"]
            if rounds and rounds[-1]["attempt"]==record["attempt"]: rounds[-1]=record
            else: rounds.append(record)
            diagnostic_record["updated_at"]=time.time()
            with state_lock: atomic_json(diagnostic_path,diagnostic_record)
        def finish_diagnostic(status,rounds):
            diagnostic_record.update(status=status,completed_at=time.time(),rounds=rounds)
            diagnostic_record["elapsed_s"]=round(time.time()-diagnostic_record["created_at"],3)
            with state_lock:
                atomic_json(diagnostic_path,diagnostic_record)
                active_diagnostics.discard(diagnostics_id)
            return {"diagnostics_id":diagnostics_id,"diagnostics_url":"/api/studio/design-diagnostics/"+diagnostics_id,
                    "diagnostic_rounds":[{key:r[key] for key in ("attempt","outcome","request_elapsed_s","elapsed_s") if key in r} for r in rounds]}
        try:
            run=generate_ai_layouts(request.brief,room,planning_furniture,STYLES[request.style_id],sources,http.app.state.deepseek_api_key,
                clarifications=clarifications,parent=parent_context,progress=progress,diagnostic=save_round)
        except AIPlanningError as error:
            diagnostic_fields=finish_diagnostic(error.code,error.diagnostics or diagnostic_record["rounds"])
            issues=[]
            for entry in error.issues:
                if "message" in entry: issues.append(entry["message"])
                issues.extend(i["message"] for i in entry.get("issues",[]) if "message" in i)
                issues.extend(i["message"] for i in entry.get("errors",[]) if "message" in i)
            return pending(error.code,str(error),issues=issues[:10],ai_attempts=error.attempts,clarification_id=request.clarification_id,**diagnostic_fields)
        except Exception:
            finish_diagnostic("design_failed",diagnostic_record["rounds"])
            raise
        diagnostic_fields=finish_diagnostic(run.reply.status,run.diagnostics or diagnostic_record["rounds"])
        reply=run.reply
        if reply.status=="clarification_required":
            qid=uuid4().hex
            record={"id":qid,"created_at":time.time(),"signature":signature,"message":reply.summary,
                "questions":[q.model_dump() for q in reply.questions],"answers":{},"clarifications":clarifications}
            atomic_json(safe_path("clarifications",qid),record)
            result=pending("clarification_required",reply.summary,questions=record["questions"],clarification_id=qid,**diagnostic_fields)
        elif reply.status=="unsupported":
            result=pending("unsupported",reply.summary,unhandled=reply.unhandled_requests,**diagnostic_fields)
        else:
            with plan_write_lock:
                latest_room,latest=current()
                if not same(latest_room,latest,room.model_dump(),[f.model_dump() for f in furniture]) or read_state(folder)!=base_inventory_state:
                    raise HTTPException(409,"生成期间房间或家具发生变化，请刷新后重新生成。")
            try: sources=fresh_evidence(folder,sources)
            except (OSError,ValueError,sqlite3.Error): sources=[]
            source_texts=[request.brief]+[text for turn in clarifications for text in (turn["answer"],turn["source_text"])]
            if parent_context: source_texts+=parent_context["requirement_sources"]
            hidden=suggestion_state(reply.inventory,planning_furniture,planning_suppressed)
            for c in run.candidates: c["suppressed_suggestions"]=hidden
            notes += ["本次需求理解、家具增删与布局坐标均由DeepSeek提出，本地核验数量、尺寸、位置和目标。",
                "暂定尺寸是示意估算，可以修改；新增家具价格待填。清单外的自动软装不计入正式家具或预算。",
                "几何条件中的距离与容差是明确显示的工程目标；基础碰撞和10厘米使用面采样不代表完整柜门开启、人体工学或专业通道验证。",
                "后墙在布局图上方，前墙在下方；左右与布局图一致，与照片相机方向无关。"]
            result={"id":uuid4().hex,"created_at":time.time(),"status":"ready","brief":request.brief,"style_id":request.style_id,
                "base_room":room.model_dump(),"base_furniture":[f.model_dump() for f in furniture],
                "base_inventory_state":base_inventory_state,"inventory_version":"furniture-v2",
                "instruction_base_suppressed_suggestions":planning_suppressed,
                "inventory":reply.inventory.model_dump(),"operation_sources":[request.brief]+[text for turn in clarifications for text in (turn["answer"],turn["source_text"])],
                "instruction_base_furniture":[f.model_dump() for f in planning_furniture],"parent_plan_id":request.context_plan_id,
                "parent_candidate_id":request.context_candidate_id,"mode":"deepseek","design_version":"home-v2",
                "spatial_version":"deepseek-layout-v1","candidates":run.candidates,"selected_candidate_id":reply.preferred_candidate_id,
                "reason":reply.summary,"understanding":[r.model_dump() for r in reply.requirements],
                "requirements":[r.description for r in reply.requirements],"requirement_sources":list(dict.fromkeys(source_texts)),
                "clarifications":clarifications,"notes":notes,"sources":sources,
                "ai_attempts":run.attempts,"geometry_repairs":run.repairs,"ai_model":run.model,**diagnostic_fields}
            atomic_json(safe_path("plans",result["id"]),result)
        if clarification_record is not None:
            clarification_record.update(completed_answers=clarification_record["answers"],result=result)
            atomic_json(safe_path("clarifications",request.clarification_id),clarification_record)
        return result

    @router.post("/proposals")
    def proposals(request: ProposalRequest,http: Request):
        return prepare_proposal(request,http)

    @router.post("/proposal-tasks")
    def start_proposal_task(request: ProposalRequest,http: Request):
        task_id=request.request_id or uuid4().hex
        request_digest=hashlib.sha256(request.model_dump_json(exclude={"request_id"}).encode()).hexdigest()
        with state_lock:
            if safe_path("design-tasks",task_id).exists():
                previous=load("design-tasks",task_id)
                if previous.get("request_digest")!=request_digest:
                    raise HTTPException(409,"设计请求编号已对应其他输入，请重新生成。")
                return {"id":task_id,"status":previous["status"]}
            if len(active_designs)>=2:
                raise HTTPException(429,"已有设计正在处理，请稍候再试。")
            record={"id":task_id,"status":"queued","phase":"queued","attempt":0,"created_at":time.time(),
                "diagnostics_id":task_id,
                "request_digest":request_digest,
                "input":request.model_dump(include={"brief","style_id","context_plan_id","context_candidate_id","clarification_id","answers"})}
            atomic_json(safe_path("design-tasks",task_id),record)
            active_designs[task_id]=None
        def run():
            def progress(phase,attempt):
                if closing.is_set():
                    raise AIPlanningError("interrupted","工作台正在关闭，本次设计已停止。",attempts=attempt)
                with state_lock:
                    record.update(status="running",phase=phase,attempt=attempt)
                    atomic_json(safe_path("design-tasks",task_id),record)
            try:
                progress("preparing",0)
                result=prepare_proposal(request,http,progress,diagnostics_id=task_id)
                record.update(status="completed",phase="completed",result=result)
            except HTTPException as error:
                record.update(status="completed",phase="completed",result={"status":"request_changed","message":error.detail,"candidates":[],"questions":[]})
            except Exception:
                record.update(status="completed",phase="completed",result={"status":"design_failed","message":"本次设计处理未完成，请重试。没有生成替代方案，也未改动已有布局。","candidates":[],"questions":[]})
            finally:
                with state_lock:
                    record["completed_at"]=time.time()
                    record["elapsed_s"]=round(record["completed_at"]-record["created_at"],3)
                    diagnostic_path=safe_path("design-diagnostics",task_id)
                    if diagnostic_path.exists() and "diagnostics_id" not in record.get("result",{}):
                        record["result"].update(diagnostics_id=task_id,diagnostics_url="/api/studio/design-diagnostics/"+task_id)
                    try: atomic_json(safe_path("design-tasks",task_id),record)
                    finally: active_designs.pop(task_id,None)
        design_executor.submit(run)
        return {"id":task_id,"status":"queued"}

    @router.get("/proposal-tasks/{task_id}")
    def get_proposal_task(task_id: str,response: Response):
        response.headers["Cache-Control"]="no-store"
        with state_lock:
            record=load("design-tasks",task_id)
            if record["status"] in ("queued","running") and task_id not in active_designs:
                record.update(status="completed",phase="completed",result={"status":"interrupted","message":"上次设计因工作台重启中断，请重新生成。","candidates":[],"questions":[]})
                atomic_json(safe_path("design-tasks",task_id),record)
        return record

    @router.get("/design-diagnostics/{diagnostics_id}")
    def get_design_diagnostics(diagnostics_id: str,response: Response):
        response.headers["Cache-Control"]="no-store"
        with state_lock:
            record=load("design-diagnostics",diagnostics_id)
            # A killed process cannot finish its last request record; preserve the partial evidence.
            if record["status"]=="running" and diagnostics_id not in active_diagnostics:
                record["status"]="interrupted"
                atomic_json(safe_path("design-diagnostics",diagnostics_id),record)
        return record

    @router.get("/history")
    def history(response: Response):
        response.headers["Cache-Control"] = "no-store"
        plans = []
        for path in sorted((root / "plans").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
            try:
                plans.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return {"items": plans}

    @router.get("/proposals/{plan_id}")
    def get_plan(plan_id: str): return load("plans", plan_id)

    @router.post("/proposals/{plan_id}/render")
    def render(plan_id: str, request: RenderRequest):
        plan = load("plans", plan_id)
        chosen = candidate(plan, request.candidate_id)
        try:
            scene = RenderScene(room=Room.model_validate(plan["base_room"]),
                furniture=[Furniture.model_validate(f) for f in chosen["furniture"]],
                style_id=plan["style_id"], quality=request.quality, viewpoint=request.viewpoint,
                design_goal=chosen.get("design_goal", "rest"),suppressed_suggestions=chosen.get("suppressed_suggestions",[]))
        except ValueError:
            raise HTTPException(400, "当前渲染支持已确认门窗、宽深1–20米、层高2–5米的矩形房间。") from None
        with plan_write_lock:
            room, items = current()
            if not plan_matches(room,items,plan,chosen):
                raise HTTPException(409, "房间或家具已变化，请重新生成设计方案。")
        if not client.configured:
            raise HTTPException(503, "GPU服务器尚未连接。设计方案已保留，连接后可继续渲染。")
        if plan.get("design_version") == "home-v2":
            try:
                health=client.health()
                if health.get("pipeline") != "saved-scene-v2":
                    raise HTTPException(409, "这套居家方案需要新版GPU服务，请先安装居家渲染更新包。方案已保留。")
                needs_inventory=bool(scene.suppressed_suggestions) or any(f.type in ("nightstand","chair") for f in scene.furniture)
                if needs_inventory and health.get("furniture_inventory_version")!=1:
                    raise HTTPException(409,"方案已生成；新增家具或搭配删除需要先安装本次家具增删GPU更新包，当前服务尚不支持。")
                if any(f.type not in LEGACY_TYPES for f in scene.furniture) and health.get("open_furniture_version")!=1:
                    raise HTTPException(409,"方案已生成；新增目录或自定义家具需要先安装开放家具GPU更新包，当前服务尚不支持。")
                if any(f.type == "sofa" for f in scene.furniture) and health.get("sofa_asset") != "glam-velvet-sofa-v1":
                    raise HTTPException(409,"请先在GPU服务器安装精细沙发更新包，再渲染这套沙发方案。")
            except RenderConnectionError as error:
                raise HTTPException(503, str(error)) from None
        digest = hashlib.sha256(scene.model_dump_json().encode()).hexdigest()
        with state_lock:
            path = safe_path("jobs", request.request_id)
            if path.exists():
                old = load("jobs", request.request_id)
                if old["digest"] != digest or old["plan_id"] != plan_id:
                    raise HTTPException(409, "渲染请求ID与场景不一致。")
                return old
            for previous in (root / "jobs").glob("*.json"):
                try:
                    old = json.loads(previous.read_text(encoding="utf-8"))
                    if old["plan_id"] == plan_id and old["digest"] == digest and old["status"] in ("submitting", "queued", "rendering", "connection_error"):
                        return old
                except (OSError, ValueError, KeyError):
                    continue
            job = {"id": request.request_id, "plan_id": plan_id, "candidate_id": request.candidate_id,
                   "status": "submitting", "digest": digest, "created_at": time.time(), "quality": request.quality}
            atomic_json(path, job)
        try:
            payload=scene.model_dump()
            for item in payload["furniture"]: item.pop("estimated_dimensions",None)
            if not payload["suppressed_suggestions"]: payload.pop("suppressed_suggestions")
            remote = client.submit({"request_id": request.request_id, "scene": payload})
            job.update(status=remote["status"], error=remote.get("error"))
        except RenderConnectionError as error:
            job.update(status="connection_error", error=str(error))
        atomic_json(path, job)
        return job

    @router.get("/jobs/{job_id}")
    def get_job(job_id: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with state_lock:
            job = load("jobs", job_id)
            if job["status"] == "ready" and (root / "images" / (job_id + ".png")).is_file():
                return job
            try:
                remote = client.job(job_id)
                job.update(status=remote["status"], error=remote.get("error"), report=remote.get("report"))
                if remote["status"] == "ready":
                    report = remote.get("report")
                    if not isinstance(report, dict) or report.get("used_gpu") is not True or report.get("backend") not in ("OPTIX", "CUDA"):
                        raise ValueError("缺少可信的GPU执行报告。")
                    image_path = root / "images" / (job_id + ".png")
                    image_path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = image_path.with_suffix(".part")
                    temporary.write_bytes(client.image(job_id))
                    preset = PRESETS[job["quality"]]
                    validate_png(temporary, (preset["width"], preset["height"]))
                    temporary.replace(image_path)
                    job["image_url"] = "/api/studio/jobs/" + job_id + "/image"
            except RenderConnectionError as error:
                if error.status_code == 404:
                    job.update(status="missing", error="服务器没有收到这项任务，可以重新提交。")
                    job.pop("connection_message", None)
                else:
                    job["connection_message"] = str(error)
            except (OSError, ValueError):
                job.update(status="failed", error="收到的渲染图片未通过校验。")
            atomic_json(safe_path("jobs", job_id), job)
            return job

    @router.get("/jobs/{job_id}/image")
    def image(job_id: str, download: bool = False):
        job = load("jobs", job_id)
        target = root / "images" / (job_id + ".png")
        if job["status"] != "ready" or not target.is_file():
            raise HTTPException(404, "图片尚未完成。")
        return FileResponse(target, media_type="image/png", filename="room-design.png" if download else None,
                            headers={"Cache-Control": "no-store"})

    @router.post("/proposals/{plan_id}/adopt")
    def adopt(plan_id: str, request: AdoptRequest):
        plan = load("plans", plan_id)
        chosen = candidate(plan, request.candidate_id)
        with plan_write_lock:
            room, furniture = current()
            expected = [f.model_dump() for f in request.expected_furniture]
            if not same(room, furniture, request.expected_room.model_dump(), expected) or \
                    not same(room, furniture, plan["base_room"], plan["base_furniture"]) or read_state(folder)!=plan.get("base_inventory_state",{"suppressed_suggestions":[]}):
                raise HTTPException(409, "方案已经改变，请刷新后核对再采用。")
            checked=[Furniture.model_validate(f) for f in chosen["furniture"]]
            validate_furniture_layout(room,checked)
            if plan.get("spatial_version")!="deepseek-layout-v1": checked=validate_layout_proposal(room,furniture,checked)
            adopted_state={"suppressed_suggestions":chosen.get("suppressed_suggestions",[])}
            try:
                budget=read_budget(folder)
                backup={
                    "room": room.model_dump(), "furniture": [f.model_dump() for f in furniture],
                    "budget":budget.model_dump() if budget else None,"inventory_state":read_state(folder),"adopted_inventory_state":adopted_state,
                    "adopted_furniture": [f.model_dump() for f in checked]}
                commit(folder,{"backups/furniture-before-studio-adopt.json":backup,
                    "furniture.json":[f.model_dump() for f in checked],"studio-data/inventory-state.json":adopted_state,
                    "studio-data/selection.json":{"plan_id":plan_id,"candidate_id":request.candidate_id,"style_id":plan["style_id"]}},writer)
            except (OSError,ValueError):
                raise HTTPException(500, "采用方案时保存失败，请重试。") from None
        return {"status": "saved", "room": room.model_dump(), "furniture": [f.model_dump() for f in checked],
                "inventory_state":adopted_state,"budget":align_budget(budget,[f.id for f in checked]).model_dump(),
                "message": "布局已采用并保存；原方案备份已保留，预算未改动。"}

    @router.post("/undo-adoption")
    def undo_adoption(request: AdoptRequest):
        with plan_write_lock:
            room, items = current()
            try:
                backup = json.loads((folder / "backups" / "furniture-before-studio-adopt.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise HTTPException(409, "没有可恢复的采用前方案。") from None
            if not same(room, items, request.expected_room.model_dump(), [f.model_dump() for f in request.expected_furniture]) or \
                    not same(room, items, backup["room"], backup["adopted_furniture"]):
                raise HTTPException(409, "采用后方案已改变，不能直接恢复旧备份。")
            if read_state(folder)!=backup.get("adopted_inventory_state",{"suppressed_suggestions":[]}):
                raise HTTPException(409,"采用后的自动搭配设置已改变，不能恢复旧备份。")
            original = [Furniture.model_validate(f) for f in backup["furniture"]]
            validate_furniture_layout(room, original)
            restored_state=backup.get("inventory_state",{"suppressed_suggestions":[]})
            updates={"furniture.json":[f.model_dump() for f in original],"studio-data/inventory-state.json":restored_state,
                     "studio-data/selection.json":{"status":"restored","restored_at":time.time()}}
            if "budget" in backup:
                merged=restored_budget(folder,backup,original,items)
                if merged is not None: updates["budget.json"]=merged
            try: commit(folder,updates,writer)
            except (OSError,ValueError): raise HTTPException(500,"恢复未能完成，原状态已保留，请重试。") from None
            budget=read_budget(folder)
        return {"status": "saved", "room": room.model_dump(), "furniture": [f.model_dump() for f in original],
                "inventory_state":restored_state,"budget":align_budget(budget,[f.id for f in original]).model_dump(),
                "message": "已恢复采用前的家具布局。"}

    @router.get("/plans/{plan_id}/jobs")
    def plan_jobs(plan_id: str):
        load("plans", plan_id)
        jobs = []
        for path in (root / "jobs").glob("*.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job["plan_id"] == plan_id:
                    jobs.append(job)
            except (OSError, ValueError):
                continue
        return {"items": sorted(jobs, key=lambda j: j["created_at"], reverse=True)}

    return router
