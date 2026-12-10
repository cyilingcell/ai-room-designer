"""本机单用户 RAG API。私有归属由服务端固定，公共种子只读。"""
import json
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from openai import APIError
from pydantic import TypeAdapter

from furniture_schema import Furniture, validate_furniture_layout
from knowledge_agent import select_evidence
from knowledge_geometry import check_activity_space, screen_products, similar_cases
from knowledge_schema import (DOMAINS, DocumentInput, ProductFilter, QuestionRequest,
                              ReviewRequest, RevisionRequest, SpaceRequest)
from knowledge_store import KnowledgeScope, KnowledgeStore
from room_schema import Room


def knowledge_router(folder: Path, *, scope=KnowledgeScope()):
    router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])
    store = KnowledgeStore(folder / "knowledge" / "library.sqlite3", scope)

    def initialized():
        # 种子由工程维护，不接受客户端提供的 public、owner 或 project 字段。
        seed_path = Path(__file__).with_name("knowledge-seed.json")
        for seed in json.loads(seed_path.read_text(encoding="utf-8")):
            store.add(DocumentInput.model_validate(seed["document"]), seed_id=seed["id"])
        return store

    def current(expected_room=None, furniture=None):
        try:
            room = Room.model_validate_json((folder / "room-result.json").read_text(encoding="utf-8"))
            items = furniture if furniture is not None else TypeAdapter(list[Furniture]).validate_json(
                (folder / "furniture.json").read_text(encoding="utf-8"))
            validate_furniture_layout(room, items)
        except (ValueError, OSError):
            raise HTTPException(409, "房间或家具无效，请先检查方案。") from None
        if expected_room and room != expected_room:
            raise HTTPException(409, "房间已变化，请刷新页面后再查询。")
        return room, items

    def mutation(action):
        try:
            return action()
        except KeyError:
            raise HTTPException(404, "资料不存在或无权访问。") from None
        except PermissionError as error:
            raise HTTPException(403, str(error)) from None
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        except sqlite3.Error:
            raise HTTPException(503, "资料库暂时不可用，请稍后重试。") from None

    @router.get("/documents")
    def documents(response: Response):
        response.headers["Cache-Control"] = "no-store"
        records = initialized().list()
        return {"domains": DOMAINS, "items": records, "retrieval": "中文双字与英文词 BM25；未接入向量模型",
                "scope": "本机当前项目；未实现多用户登录"}

    @router.post("/documents")
    def import_document(document: DocumentInput):
        record, created = initialized().add(document)
        return {"document": record, "created": created}

    @router.get("/documents/{doc_id}")
    def source(doc_id: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return mutation(lambda: initialized().get(doc_id))

    @router.get("/documents/{doc_id}/history")
    def history(doc_id: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"items": mutation(lambda: initialized().history(doc_id))}

    @router.put("/documents/{doc_id}")
    def revise(doc_id: str, request: RevisionRequest):
        return mutation(lambda: initialized().update(doc_id, request.expected_revision, document=request.document))

    @router.post("/documents/{doc_id}/review")
    def review(doc_id: str, request: ReviewRequest):
        return mutation(lambda: initialized().update(doc_id, request.expected_revision,
                        status=request.status, note=request.note))

    @router.post("/ask")
    def ask(request: QuestionRequest, http_request: Request):
        room, items = current(request.expected_room, request.furniture)
        domain = request.domain
        # 询问自家既有材料／设备时，公共风格卡不能代替交付文件。
        if domain is None and any(word in request.question for word in ("我家", "我的房", "交付")) and \
                any(word in request.question for word in ("地板", "墙面", "设备", "保养", "型号", "材料")) and \
                not any(word in request.question for word in ("搭配", "配色", "风格", "喜欢")):
            domain = "handover"
        hits = initialized().search(request.question, domain)
        evidence = [{"citation_id": h["citation_id"], "quote": h["text"]} for h in hits]
        mode, notice = "local", "本地检索摘录；请核对型号、版本与适用条件。"
        if request.use_ai and hits:
            key = http_request.app.state.deepseek_api_key
            if key:
                try:
                    evidence = select_evidence(request.question, hits, key)
                    mode = "deepseek"
                    notice = "DeepSeek 已选择相关摘录，引用及连续原文已由程序复核；相关性仍需核对。"
                except (APIError, ValueError, TypeError):
                    notice = "AI 请求失败或摘录未通过校验，已显示本地检索结果。"
            else:
                notice = "本次未设置 DeepSeek 密钥，已显示本地检索结果。"
        current(request.expected_room, request.furniture)
        for hit in hits:
            latest = store.get(hit["document_id"])
            if latest["status"] != "reviewed" or latest["revision"] != hit["revision"]:
                raise HTTPException(409, "查询期间资料已更新或归档，请重新查询。")
        missing = []
        if domain == "handover" and not any(h["domain"] == "handover" for h in hits):
            missing.append("请导入自己房子的交付说明，核对并审核后再查询；公共资料不能证明你家的材料或设备。")
        if request.domain == "layout" or any(x in request.question for x in ("柜门", "椅子", "通道", "开启")):
            missing.append("请在活动空间检查中选择家具、实际使用面和要求的距离，注明尺寸依据。")
        if not hits:
            missing.append("没有检索到已审核的相关证据。请补充型号、关键词或资料；目前无法据此作结论。")
        return {"status": "evidence_found" if hits else "insufficient_evidence", "mode": mode,
                "notice": notice, "question": request.question, "domain": domain, "evidence": evidence, "sources": hits,
                "missing": missing, "base_room": room.model_dump(),
                "base_furniture": [item.model_dump() for item in items],
                "limitations": "摘录是资料依据，不是已验证的设计结论；不自动应用布局或修改预算。"}

    @router.post("/space-check")
    def space_check(request: SpaceRequest):
        room, items = current(request.expected_room, request.furniture)
        try:
            result = check_activity_space(room, items, request.furniture_id, request.side, request.required_m, request.basis)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return {**result, "base_room": room.model_dump(), "base_furniture": [f.model_dump() for f in items]}

    @router.post("/products")
    def products(filters: ProductFilter):
        room, items = current()
        return {"items": screen_products(initialized().list(reviewed_only=True), room, items, filters),
                "basis": "使用已保存方案试算；先保存网页调整可获得最新结果。"}

    @router.get("/cases")
    def cases(response: Response):
        response.headers["Cache-Control"] = "no-store"
        room, _ = current()
        return {"items": similar_cases(initialized().list(reviewed_only=True), room),
                "basis": "按已保存房间的宽深、门窗墙面、数量、位置和洞口宽度排序。"}

    return router
