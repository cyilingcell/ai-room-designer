"""GPU service acceptance: repeat real jobs and collect evidence; no model calls."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from urllib.request import Request, urlopen
from uuid import uuid4
import zipfile
from collections import Counter

EXPECTED_PIPELINE = "saved-scene-v2"
EXPECTED_REVISION = "home-2.3"


def request(token, path, body=None, binary=False):
    req = Request("http://127.0.0.1:8091" + path,
                  data=json.dumps(body).encode() if body is not None else None,
                  headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urlopen(req, timeout=30) as response:
        return response.read() if binary else json.load(response)


def sample(token, scene, root):
    job_id = uuid4().hex
    result = {"id": job_id, "passed": False}
    started = time.monotonic()
    try:
        request(token, "/jobs", {"request_id": job_id, "scene": scene})
        previous = None
        for _ in range(450):
            job = request(token, "/jobs/" + job_id)
            if job["status"] != previous:
                print(job_id[:8] + ": " + job["status"], flush=True)
                previous = job["status"]
            if job["status"] == "ready":
                report = job["report"]
                if report.get("pipeline") != EXPECTED_PIPELINE or report.get("used_gpu") is not True:
                    raise ValueError("Job did not use the updated GPU pipeline")
                if report.get("renderer_revision") != EXPECTED_REVISION:
                    raise ValueError("Renderer revision is outdated; check that the latest update ZIP was installed")
                if "furniture" in scene:
                    sofas = {i["id"] for i in scene["furniture"] if i["type"] == "sofa"}
                    if sofas and (report.get("sofa_asset") != "glam-velvet-sofa-v1"
                                  or set(report.get("sofa_asset_ids", [])) != sofas):
                        raise ValueError("Saved Blender scene does not contain the expected detailed sofas")
                    if report.get("owned_furniture_types")!=dict(Counter(i["type"] for i in scene["furniture"])) or report.get("owned_furniture_count")!=len(scene["furniture"]):
                        raise ValueError("Owned furniture report does not match the inventory scene")
                    for kind,label in (("chair","书桌椅"),("nightstand","床头柜")):
                        hidden=kind in scene.get("suppressed_suggestions",[]) or any(i["type"]==kind for i in scene["furniture"])
                        if hidden and label in report.get("styling_items",[]):
                            raise ValueError("Renderer added a suppressed or duplicate furniture suggestion")
                if any(i["type"] not in ("bed","wardrobe","desk","nightstand","chair") for i in scene["furniture"]):
                    if report.get("open_furniture_version")!=1 or report.get("furniture_definition_revision")!="open-furniture-v1":
                        raise ValueError("Renderer does not confirm the shared open furniture recipes")
                    expected={i["id"]:(i["category"],i["model_spec"]["family"]) for i in scene["furniture"] if i["type"]=="custom"}
                    actual={i["id"]:(i["category"],i["family"]) for i in report.get("simplified_furniture",[])}
                    if expected!=actual: raise ValueError("Simplified furniture report does not match the requested models")
                image = request(token, "/jobs/" + job_id + "/image", binary=True)
                (root / "gpu-sample.png").write_bytes(image)
                result.update(passed=True, report=report)
                print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
                break
            if job["status"] in ("failed", "interrupted"):
                result["error"] = job.get("error", "render failed")
                break
            time.sleep(2)
        else:
            result["error"] = "Timed out waiting for sample"
    except Exception as error:
        result["error"] = str(error)
    result["wall_seconds"] = round(time.monotonic() - started, 2)
    print("PASS" if result["passed"] else "FAIL: " + result.get("error", "Unknown error"), flush=True)
    return result


def save_evidence(root, data_dir, results, health, error=None):
    archive = Path(tempfile.mkdtemp(prefix="gpu-service-check-", dir=root.parent)).with_suffix(".zip")
    summary = {"expected_pipeline": EXPECTED_PIPELINE, "health": health, "tests": results,
               "expected_renderer_revision": EXPECTED_REVISION,
               "all_passed": bool(results) and all(result["passed"] for result in results)}
    if error:
        summary["error"] = error
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
        bundle.writestr("README.txt", "真实服务任务验收，含日志、报告及成功图片；不含原blend、房间JSON或密钥。\n")
        for result in results:
            job_id = result["id"]
            for name in ("render.log", "report.json", "result.png"):
                source = data_dir / job_id / name
                if source.is_file():
                    bundle.write(source, job_id + "/" + name)
        service_log = root / "render-service.log"
        if service_log.is_file():
            bundle.write(service_log, "render-service.log")
    print("Report ZIP: " + str(archive), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--all-styles", action="store_true", help="Render three distinct public demo designs and styles.")
    parser.add_argument("--inventory",action="store_true",help="Render owned nightstands/chair, a room without bed, and an empty room.")
    parser.add_argument("--open-furniture",action="store_true",help="Render catalog living/dining furniture and a custom component model.")
    parser.add_argument("--sofa", action="store_true", help="Check the detailed sofa with one public GPU scene.")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    token = os.environ.get("ROOM_RENDER_TOKEN", "")
    if not token:
        parser.error("Run source .render-env first")
    scene = json.loads((root / "render_worker/demo-scene.json").read_text(encoding="utf-8"))
    scenes = [scene] * args.repeat
    if args.all_styles:
        scenes = json.loads((root / "render_worker/design-demo-scenes.json").read_text(encoding="utf-8"))
        if not isinstance(scenes, list) or len(scenes) != 3:
            raise ValueError("Expected exactly three design acceptance scenes")
    if args.inventory:
        scenes=json.loads((root/"render_worker/inventory-demo-scenes.json").read_text(encoding="utf-8"))
        if not isinstance(scenes,list) or len(scenes)!=3: raise ValueError("Expected three inventory acceptance scenes")
    if args.open_furniture:
        scenes=json.loads((root/"render_worker/open-furniture-demo-scenes.json").read_text(encoding="utf-8"))
        if not isinstance(scenes,list) or len(scenes)!=3: raise ValueError("Expected three open furniture acceptance scenes")
    if args.sofa:
        fixtures = json.loads((root / "render_worker/open-furniture-demo-scenes.json").read_text(encoding="utf-8"))
        scenes = [next(s for s in fixtures if any(i["type"] == "sofa" for i in s["furniture"]))]
    health, results, error = {}, [], None
    try:
        health = request(token, "/health")
        if health.get("pipeline") != EXPECTED_PIPELINE:
            raise ValueError("服务仍为旧版，请重启渲染服务后再验收。")
        if args.inventory and health.get("furniture_inventory_version")!=1:
            raise ValueError("服务尚未加载家具增删协议，不能用旧服务验收新家具。")
        if args.open_furniture and (health.get("open_furniture_version")!=1 or health.get("furniture_definition_revision")!="open-furniture-v1"):
            raise ValueError("服务尚未加载开放家具与共享模型，不能用旧服务验收。")
        for index, current_scene in enumerate(scenes):
            print(f"GPU service sample {index + 1}/{len(scenes)} · {current_scene['style_id']} · {current_scene.get('design_goal', 'rest')}", flush=True)
            results.append(sample(token, current_scene, root))
            if not results[-1]["passed"]:
                break
    except Exception as failure:
        error = str(failure)
        print(error, flush=True)
    summary = save_evidence(root, Path(os.getenv("ROOM_RENDER_DATA", str(root / "render-data"))), results, health, error)
    print("ALL PASSED" if summary["all_passed"] else "检查未全部通过，请保留上述ZIP。", flush=True)
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
