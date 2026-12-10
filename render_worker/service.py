"""仅接收白名单场景 JSON，串行调度 Blender；默认只监听服务器环回地址。"""
import hashlib
import hmac
import json
import logging
import os
import re
import struct
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from render_contract import PRESETS, WorkerSubmit
from render_worker.render_scene import PIPELINE_VERSION
from furniture_definitions import DEFINITIONS

ACTIVE = {"queued", "rendering"}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
            name = file.name
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        if name and Path(name).exists():
            Path(name).unlink()


def validate_png(path, expected=None):
    path = Path(path)
    if not path.is_file() or not 32 <= path.stat().st_size <= 40 * 1024 * 1024:
        raise ValueError("渲染图片大小无效。")
    with path.open("rb") as file:
        head = file.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise ValueError("渲染结果不是PNG图片。")
    width, height = struct.unpack(">II", head[16:24])
    if width * height > 12_000_000 or min(width, height) < 1:
        raise ValueError("渲染图片分辨率无效。")
    if expected and (width, height) != expected:
        raise ValueError("渲染分辨率与任务不一致。")
    return width, height


class RenderWorker:
    def __init__(self, root, blender, *, runner=None, queue_limit=4):
        self.root, self.blender = Path(root).resolve(), str(blender)
        self.runner, self.queue_limit = runner or self.run_blender, queue_limit
        self.lock = RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu-render")
        self.root.mkdir(parents=True, exist_ok=True)
        # 服务重启后不自动重跑耗时任务，交给用户显式重新提交。
        for path in self.root.glob("*/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job["status"] in ACTIVE:
                    job.update(status="interrupted", error="渲染服务已重启，请重新提交。")
                    atomic_json(path, job)
            except (ValueError, KeyError, OSError):
                continue

    def folder(self, job_id):
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise KeyError("任务不存在。")
        return self.root / job_id

    def read(self, job_id):
        with self.lock:
            try:
                return json.loads((self.folder(job_id) / "job.json").read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise KeyError("任务不存在。") from None

    def submit(self, request):
        digest = hashlib.sha256(request.scene.model_dump_json().encode()).hexdigest()
        with self.lock:
            target = self.folder(request.request_id)
            if (target / "job.json").exists():
                old = self.read(request.request_id)
                if old["digest"] != digest:
                    raise ValueError("请求ID已用于其他场景。")
                return old
            active = 0
            for path in self.root.glob("*/job.json"):
                try:
                    active += json.loads(path.read_text(encoding="utf-8"))["status"] in ACTIVE
                except (ValueError, KeyError, OSError):
                    continue
            if active >= self.queue_limit:
                raise OverflowError("渲染队列已满，请稍后再试。")
            target.mkdir()
            job = {"id": request.request_id, "status": "queued", "digest": digest,
                   "scene": request.scene.model_dump(), "created_at": time.time(), "error": None}
            atomic_json(target / "job.json", job)
            self.executor.submit(self.process, request.request_id)
            return job

    def process(self, job_id):
        target = self.folder(job_id)
        with self.lock:
            job = self.read(job_id)
            if job["status"] != "queued":
                return
            job.update(status="rendering", started_at=time.time())
            atomic_json(target / "job.json", job)
        try:
            self.runner(target, job["scene"])
            preset = PRESETS[job["scene"]["quality"]]
            width, height = validate_png(target / "result.png", (preset["width"], preset["height"]))
            report = json.loads((target / "report.json").read_text(encoding="utf-8"))
            if report.get("used_gpu") is not True or report.get("backend") not in ("OPTIX", "CUDA"):
                raise ValueError("任务未确认使用NVIDIA GPU，不接受CPU回退。")
            job.update(status="ready", width=width, height=height, report=report, finished_at=time.time())
        except subprocess.TimeoutExpired:
            job.update(status="failed", error="本次GPU渲染超时，请降低画质或检查服务器。")
        except Exception:
            logging.getLogger(__name__).exception("GPU render job failed: %s; see its render.log", job_id)
            # stdout 日志留在服务器本地，不把文件路径、环境或凭据返回网页。
            job.update(status="failed", error="GPU渲染失败，请检查服务器任务日志与GPU探测结果。")
        with self.lock:
            atomic_json(target / "job.json", job)

    def run_blender(self, folder, scene):
        started = time.monotonic()
        atomic_json(folder / "scene.json", scene)
        script = Path(__file__).with_name("render_scene.py")
        command = [self.blender, "--background", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "--python", str(script), "--"]
        arguments = [str(folder / "scene.json"), str(folder / "result.png"), str(folder / "report.json")]
        # 用户只能提交数值与枚举，不能提交命令、脚本、路径或blend文件。
        with (folder / "render.log").open("wb") as log:
            stages = {}
            for phase in ("--build", "--render-saved"):
                stage_started = time.monotonic()
                log.write(("\n=== " + PIPELINE_VERSION + " " + phase + " ===\n").encode())
                log.flush()
                budget = 900 if scene["quality"] == "preview" else 2400
                remaining = budget - (time.monotonic() - started)
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, budget)
                subprocess.run(command + [phase] + arguments, stdout=log, stderr=subprocess.STDOUT, check=True,
                               timeout=min(120, remaining) if phase == "--build" else remaining,
                               shell=False, cwd=folder)
                stages[phase.lstrip("-")] = round(time.monotonic() - stage_started, 2)
                if phase == "--build" and not (folder / "result.blend").is_file():
                    raise ValueError("Blender did not save the room scene; rendering was not started.")
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        if report.get("pipeline") != PIPELINE_VERSION:
            raise ValueError("Blender report does not match the installed rendering pipeline.")
        report.update(elapsed_s=round(time.monotonic() - started, 2), stages_s=stages)
        atomic_json(folder / "report.json", report)

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)


def create_worker_app(root=None, *, token=None, blender=None, runner=None):
    token = token if token is not None else os.getenv("ROOM_RENDER_TOKEN", "")
    if len(token) < 32:
        raise ValueError("请配置至少32字符的ROOM_RENDER_TOKEN；不要使用DeepSeek密钥代替。")
    worker = RenderWorker(root or os.getenv("ROOM_RENDER_DATA", "./render-data"),
                          blender or os.getenv("BLENDER_BIN", "blender"), runner=runner)

    @asynccontextmanager
    async def lifespan(app):
        yield
        worker.close()

    app = FastAPI(title="Room Designer · private GPU renderer", lifespan=lifespan)
    app.state.worker = worker

    def authorized(authorization: str = Header(default="")):
        if not hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "渲染服务认证失败。")

    @app.get("/health", dependencies=[Depends(authorized)])
    def health():
        from render_worker.home_styling import HOME_REVISION
        from render_worker.render_scene import SOFA_ASSET
        return {"status": "ok", "engine": "BLENDER_CYCLES", "gpu_required": True,
                "pipeline": PIPELINE_VERSION,
                "renderer_revision":HOME_REVISION,"furniture_inventory_version":1,"open_furniture_version":1,
                "furniture_definition_revision":DEFINITIONS["version"],
                "sofa_asset":SOFA_ASSET,
                "probe_required": True, "note": "服务在线；GPU是否可用以探测或实际渲染报告为准。"}

    @app.post("/jobs", dependencies=[Depends(authorized)])
    def submit(request: WorkerSubmit):
        try:
            job = worker.submit(request)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        except OverflowError as error:
            raise HTTPException(429, str(error)) from None
        return {k: v for k, v in job.items() if k not in ("scene", "digest")}

    @app.get("/jobs/{job_id}", dependencies=[Depends(authorized)])
    def job(job_id: str):
        try:
            result = worker.read(job_id)
        except KeyError:
            raise HTTPException(404, "任务不存在。") from None
        return {k: v for k, v in result.items() if k not in ("scene", "digest")}

    @app.get("/jobs/{job_id}/image", dependencies=[Depends(authorized)])
    def image(job_id: str):
        try:
            result = worker.read(job_id)
        except KeyError:
            raise HTTPException(404, "任务不存在。") from None
        if result["status"] != "ready":
            raise HTTPException(409, "图片尚未完成。")
        return FileResponse(worker.folder(job_id) / "result.png", media_type="image/png",
                            headers={"Cache-Control": "no-store"})

    return app
