"""Read-only comparison of a saved room scene. Stdlib only; no model/network calls.

Run from the renderer directory after sourcing .render-env. Each Blender process
opens the existing result.blend without running embedded scripts, and writes only
new diagnostics. No service configuration or source scene is saved or changed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import time
import zipfile


ROOM_PROBE = r'''
import bpy
from collections import Counter
import json
import math
from pathlib import Path
import sys
import time

source, spec_text, output, report_path = sys.argv[sys.argv.index("--") + 1:]
spec = json.loads(spec_text)
started = time.monotonic()
bpy.ops.wm.open_mainfile(filepath=source, load_ui=False, use_scripts=False)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
if scene.camera is None:
    raise RuntimeError("Saved room has no camera")
backend = spec["backend"]
devices = []
if backend == "CUDA":
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "CUDA"
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use = device.type == "CUDA"
        if device.use:
            devices.append({"name": device.name, "type": device.type})
    if not devices:
        raise RuntimeError("No CUDA GPU found; CPU fallback is disabled")
    scene.cycles.device = "GPU"
else:
    scene.cycles.device = "CPU"
    if hasattr(scene.cycles, "denoising_use_gpu"):
        scene.cycles.denoising_use_gpu = False
scene.render.threads_mode = "FIXED"
scene.render.threads = 2
scene.render.resolution_x, scene.render.resolution_y = spec["resolution"]
scene.render.resolution_percentage = 100
scene.cycles.samples = spec["samples"]
if spec.get("production_profile"):
    # Match render_saved() explicitly; do not infer its settings from the builder's blend.
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    if hasattr(scene.cycles, "denoising_use_gpu"):
        scene.cycles.denoising_use_gpu = False
if spec["settings"] in ("fixed", "flat"):
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
elif spec["settings"] == "no_denoise":
    scene.cycles.use_denoising = False
elif spec["settings"] == "no_adaptive":
    scene.cycles.use_adaptive_sampling = False
if spec["settings"] == "flat":
    mat = bpy.data.materials.new("Diagnostic plain material")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (0.6, 0.6, 0.6, 1)
    bsdf.inputs["Roughness"].default_value = 0.7
    for layer in scene.view_layers:
        layer.material_override = mat
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = output
scene.render.use_file_extension = True
scene.render.use_compositing = False
scene.render.use_sequencer = False
for layer in scene.view_layers:
    layer.samples = 0
    # Keep the same denoising policy in the view layer and the scene.
    if spec["settings"] in ("fixed", "flat", "no_denoise") and hasattr(layer, "cycles") and hasattr(layer.cycles, "use_denoising"):
        layer.cycles.use_denoising = False
meshes = [o for o in scene.objects if o.type == "MESH"]
properties = ("use_denoising", "use_adaptive_sampling", "adaptive_threshold",
              "denoiser", "denoising_use_gpu", "max_bounces")
report = {"case": spec["name"], "backend": backend, "devices": devices,
          "scene_device": scene.cycles.device, "render_completed": False,
          "blender_version": bpy.app.version_string, "resolution": spec["resolution"],
          "samples": scene.cycles.samples, "settings": spec["settings"],
          "production_profile": spec.get("production_profile", False),
          "cycles": {k: getattr(scene.cycles, k) for k in properties if hasattr(scene.cycles, k)},
          "object_count": len(scene.objects), "mesh_count": len(meshes),
          "vertex_count": sum(len(o.data.vertices) for o in meshes),
          "nonfinite_vertices": sum(any(not math.isfinite(c) for c in v.co) for o in meshes for v in o.data.vertices),
          "modifiers": dict(Counter(m.type for o in meshes for m in o.modifiers))}
# Inspect evaluated geometry as well as raw vertices; original .blend is never saved.
nonfinite_transforms = sum(any(not math.isfinite(x) for row in obj.matrix_world for x in row) for obj in meshes)
evaluated_vertices = nonfinite_evaluated = None
if backend == "CPU":
    # Keep the GPU reproduction's initialization path free of extra mesh evaluation.
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated_vertices = nonfinite_evaluated = 0
    for obj in meshes:
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.to_mesh()
        try:
            evaluated_vertices += len(mesh.vertices)
            nonfinite_evaluated += sum(any(not math.isfinite(x) for x in v.co) for v in mesh.vertices)
        finally:
            evaluated.to_mesh_clear()
report.update(evaluated_vertex_count=evaluated_vertices, nonfinite_evaluated_vertices=nonfinite_evaluated,
              nonfinite_object_transforms=nonfinite_transforms)
report_file = Path(report_path)
report_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report), flush=True)
bpy.ops.render.render(write_still=True)
report.update(render_completed=True, elapsed_s=round(time.monotonic()-started, 3))
report_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
'''


def select_room(data_dir):
    """Use our completed worker job, never an active job or an arbitrary blend."""
    candidates = []
    for source in data_dir.glob("*/result.blend"):
        if source.is_symlink() or source.parent.is_symlink() or not re.fullmatch(r"[a-f0-9]{32}", source.parent.name):
            continue
        try:
            job = json.loads((source.parent / "job.json").read_text(encoding="utf-8"))
            if isinstance(job, dict) and job.get("status") in ("failed", "ready", "interrupted"):
                candidates.append(source)
        except (OSError, ValueError):
            continue
    if not candidates:
        raise ValueError("No completed room job with result.blend found in " + str(data_dir))
    return max(candidates, key=lambda path: path.stat().st_mtime).resolve()


def select_job(data_dir, job_id, *, expected_status=None):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise ValueError("Job ID must be 32 lowercase hex characters")
    folder = data_dir / job_id
    source = folder / "result.blend"
    if folder.is_symlink() or source.is_symlink() or not source.is_file():
        raise ValueError("No saved scene for job " + job_id)
    if source.resolve().parent.parent != data_dir.resolve():
        raise ValueError("Saved scene must stay inside the selected render-data directory")
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    if not isinstance(job, dict) or job.get("status") not in ("failed", "ready", "interrupted"):
        raise ValueError("Selected job is still active or its state is invalid")
    if expected_status and job["status"] != expected_status:
        raise ValueError("Control job must have completed successfully")
    return source.resolve()


def require_idle(data_dir):
    for file in data_dir.glob("*/job.json"):
        try: job = json.loads(file.read_text(encoding="utf-8"))
        except (ValueError, OSError): continue
        if isinstance(job, dict) and job.get("status") in ("queued", "rendering"):
            raise ValueError("A production render is active; wait for it before running diagnostics")


def run_case(blender, script, source, folder, spec, timeout):
    name = spec["name"]
    image_path, report_path, log_path = [folder / (name + suffix) for suffix in (".png", ".json", ".log")]
    command = [blender, "--background", "--factory-startup", "--disable-autoexec",
               "--python-exit-code", "1", "--python", str(script), "--", str(source),
               json.dumps(spec), str(image_path), str(report_path)]
    result = {"case": name, "spec": spec, "returncode": None, "timed_out": False, "passed": False}
    started = time.monotonic()
    with log_path.open("wb") as log:
        try:
            child_env = {k:v for k,v in os.environ.items() if k not in {"ROOM_RENDER_TOKEN", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"}}
            process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                     timeout=timeout, check=False, shell=False, env=child_env)
            result["returncode"] = process.returncode
        except subprocess.TimeoutExpired:
            result["timed_out"] = True
        except OSError as error:
            log.write(str(error).encode("utf-8", errors="replace"))
    result["elapsed_s"] = round(time.monotonic() - started, 3)
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            report = {}
    except (OSError, ValueError):
        report = {}
    try:
        with image_path.open("rb") as image:
            header = image.read(24)
        image_valid = (image_path.stat().st_size > 32 and header[:8] == b"\x89PNG\r\n\x1a\n"
                       and header[12:16] == b"IHDR"
                       and struct.unpack(">II", header[16:24]) == tuple(spec["resolution"]))
    except (OSError, struct.error):
        image_valid = False
    device_valid = report.get("scene_device") == ("GPU" if spec["backend"] == "CUDA" else "CPU")
    if spec["backend"] == "CUDA":
        devices = report.get("devices", [])
        device_valid = device_valid and isinstance(devices, list) and bool(devices) and all(
            isinstance(device, dict) and device.get("type") == "CUDA" for device in devices)
    profile_valid = True
    if spec.get("production_profile"):
        cycles = report.get("cycles",{})
        profile_valid = (report.get("production_profile") is True and report.get("resolution") == spec["resolution"]
            and report.get("samples") == spec["samples"]
            and cycles.get("use_denoising") is (spec["settings"] not in ("fixed","flat","no_denoise"))
            and cycles.get("use_adaptive_sampling") is (spec["settings"] not in ("fixed","flat","no_adaptive"))
            and cycles.get("denoising_use_gpu",False) is False)
    result["passed"] = bool(result["returncode"] == 0 and not result["timed_out"] and image_valid and profile_valid
                            and report.get("render_completed") is True and report.get("case") == name
                            and report.get("backend") == spec["backend"] and device_valid)
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if any(marker in line.lower() for marker in ("illegal address", "error:", "runtimeerror:", "out of memory")):
            result["first_error"] = line.strip()[:600]
            break
    return result


def spec(name, backend="CUDA", settings="original", preview=False):
    return {"name": name, "backend": backend, "settings": settings,
            "resolution": [1280, 960] if preview else [320, 240], "samples": 64 if preview else 8}


def compare(execute):
    """Four or five bounded tests, chosen using the observed room results."""
    results = [execute(spec("cpu-original-small", backend="CPU")),
               execute(spec("cuda-original-small")),
               execute(spec("cuda-fixed-small", settings="fixed"))]
    if results[2]["passed"]:
        results.append(execute(spec("cuda-fixed-preview", settings="fixed", preview=True)))
        if results[1]["passed"]:
            results.append(execute(spec("cuda-original-preview", preview=True)))
        else:
            results.append(execute(spec("cuda-no-denoise-small", settings="no_denoise")))
    else:
        results.append(execute(spec("cuda-flat-small", settings="flat")))
    return results


def findings(results):
    passed = {result["case"]: result["passed"] for result in results}
    notes = []
    if passed.get("cuda-fixed-preview"):
        notes.append("原材质房间已在CUDA GPU完成1280×960、64采样渲染，关闭了降噪和自适应采样；这仍是诊断设置，尚未应用到正式服务。")
    if passed.get("cuda-original-preview"):
        notes.append("本次原设置预览也成功，之前的错误未稳定复现；不能据此认定已永久修复。")
    elif passed.get("cuda-original-small") and not passed.get("cuda-original-preview", True):
        notes.append("原设置的小图成功，预览失败；需要区分分辨率、采样及负载相关问题。")
    if not passed.get("cuda-original-small") and passed.get("cuda-fixed-small"):
        notes.append("原设置小图失败，关闭降噪和自适应采样后成功；应依据单项对照进一步定位。")
        if passed.get("cuda-no-denoise-small"):
            notes.append("仅关闭降噪的小图也成功，应进一步复核降噪路径；单次成功仍不等于永久修复。")
        else:
            notes.append("仅关闭降噪仍失败，同时关闭自适应采样后才成功，应复核采样路径或两者的交互。")
    if not passed.get("cuda-fixed-small"):
        if passed.get("cuda-flat-small"):
            notes.append("关闭降噪和自适应采样仍失败，统一简单材质后成功；材质或其GPU执行路径是下一步重点。灰色图仅作诊断。")
        else:
            notes.append("简单材质的房间小图也失败；继续检查几何、修改器或GPU执行路径，尚不能判定硬件损坏。")
    if not passed.get("cpu-original-small"):
        notes.append("CPU房间对照也失败，请先看对应日志；不能把所有失败归因于GPU。")
    return notes


def compare_targeted(execute, has_control):
    """Actual failed room vs a known successful room, not another generic cube test."""
    def case(name, backend="CUDA", settings="original", small=False):
        return {**spec(name, backend, settings, preview=not small), "production_profile":True}
    results = [execute("current", case("current-original-preview"))]
    if has_control:
        results.append(execute("control", case("control-original-preview")))
    if results[0]["passed"]:
        return results
    results.append(execute("current", case("current-cpu-small", backend="CPU", small=True)))
    fixed = execute("current", case("current-fixed-preview", settings="fixed"))
    results.append(fixed)
    if fixed["passed"]:
        results.append(execute("current", case("current-no-denoise-preview", settings="no_denoise")))
        results.append(execute("current", case("current-no-adaptive-preview", settings="no_adaptive")))
    else:
        results.append(execute("current", case("current-flat-preview", settings="flat")))
    return results


def targeted_findings(results):
    passed = {r["case"]:r["passed"] for r in results}
    notes = []
    if passed.get("current-original-preview"):
        notes.append("当前失败场景在独立CUDA进程、正式参数下已成功；原故障本次未重现，不能据此宣称已永久修复。")
    elif passed.get("control-original-preview"):
        notes.append("同一实例和正式参数下，旧成功场景通过、当前场景失败；优先排查场景与GPU路径的交互，不能直接归因于显卡损坏。")
    elif "control-original-preview" in passed:
        notes.append("旧成功场景本次也失败；问题不局限于当前布局，应继续核对当前Blender/GPU/驱动运行状态。")
    if passed.get("current-fixed-preview"):
        notes.append("当前场景关闭降噪及自适应采样后通过；仍是诊断对照，正式服务没有改变。")
        denoise = passed.get("current-no-denoise-preview")
        adaptive = passed.get("current-no-adaptive-preview")
        if adaptive and not denoise:
            notes.append("只关闭自适应采样通过、只关闭降噪失败；优先复核自适应采样路径。")
        elif denoise and not adaptive:
            notes.append("只关闭降噪通过、只关闭自适应采样失败；优先复核降噪相关路径。")
        else:
            notes.append("单项对照没有唯一定位；需结合每项报告，不将一次对照当作根因证明。")
    elif passed.get("current-flat-preview"):
        notes.append("相同分辨率和采样下，简化表面材质后通过；优先复核表面材质/GPU执行，灰色图不作产品交付。")
    if "current-cpu-small" in passed and not passed["current-cpu-small"]:
        notes.append("当前场景CPU小图也失败；应同时核对几何、修改器及对应日志。")
    if not notes: notes.append("对照尚未定位根因，请查看首个错误与几何审计结果；不自动切换CPU或修改服务。")
    return notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", default=os.getenv("BLENDER_BIN", "blender"))
    parser.add_argument("--data-dir", type=Path, default=Path(os.getenv("ROOM_RENDER_DATA", "render-data")))
    parser.add_argument("--output-dir", type=Path, default=Path.cwd().parent)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--job-id", help="Explicit completed failed job for a targeted comparison")
    parser.add_argument("--control-job-id", help="Explicit earlier successful job, optional")
    args = parser.parse_args()
    if not 30 <= args.timeout <= 600:
        parser.error("--timeout must be between 30 and 600 seconds per test")
    blender = shutil.which(args.blender)
    if not blender:
        parser.error("Blender not found. Run: source .render-env")
    control = None; skipped = []
    try:
        if args.control_job_id and not args.job_id:
            raise ValueError("--control-job-id requires --job-id")
        source = select_job(args.data_dir.resolve(),args.job_id) if args.job_id else select_room(args.data_dir.resolve())
        if args.job_id: require_idle(args.data_dir.resolve())
        if args.control_job_id:
            try: control = select_job(args.data_dir.resolve(),args.control_job_id,expected_status="ready")
            except (ValueError,OSError) as error: skipped.append("Control scene unavailable: " + str(error))
    except (ValueError,OSError) as error:
        parser.error(str(error))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="cuda-scene-check-" if args.job_id else "room-diagnostic-", dir=args.output_dir.resolve()))
    script = folder / "room_probe.py"
    script.write_text(ROOM_PROBE, encoding="utf-8")
    source_hashes={blend:hashlib.sha256(blend.read_bytes()).hexdigest() for blend in (source,control) if blend is not None}
    print("Saved room job: " + source.parent.name, flush=True)
    def execute(case):
        print("Running " + case["name"] + "...", flush=True)
        result = run_case(blender, script, source, folder, case, args.timeout)
        print(case["name"] + (": PASS" if result["passed"] else ": FAIL"), flush=True)
        if result.get("first_error"):
            print(result["first_error"], flush=True)
        return result
    if args.job_id:
        for role, blend in (("current",source),("control",control)):
            if blend is not None and (blend.parent/"render.log").is_file():
                shutil.copyfile(blend.parent/"render.log",folder/("production-"+role+".log"))
        for name,command in (("nvidia-smi",["nvidia-smi","--query-gpu=name,driver_version,memory.total,memory.used,temperature.gpu","--format=csv"]),
                             ("blender-version",[blender,"--version"])):
            with (folder/(name+".log")).open("wb") as log:
                try: subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=20,check=False,shell=False)
                except (OSError,subprocess.TimeoutExpired): log.write(b"Version query unavailable\n")
        def targeted_execute(role,case):
            print("Running " + case["name"] + "...",flush=True)
            result=run_case(blender,script,source if role=="current" else control,folder,case,args.timeout)
            print(case["name"]+(": PASS" if result["passed"] else ": FAIL"),flush=True)
            if result.get("first_error"): print(result["first_error"],flush=True)
            return result
        results=compare_targeted(targeted_execute,control is not None)
        notes=targeted_findings(results)
    else:
        results = compare(execute)
        notes = findings(results)
    summary = {"source_job": source.parent.name, "tests": results, "findings": notes,
               "control_job":control.parent.name if control else None,"skipped":skipped,
               "diagnostic_version":"targeted-cuda-v1" if args.job_id else "room-comparison-v1",
               "source_blends_unchanged":all(hashlib.sha256(p.read_bytes()).hexdigest()==digest for p,digest in source_hashes.items()),
               "note": "CPU/flat-material images are diagnostic only. Production worker unchanged. No model APIs used."}
    (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "README.txt").write_text("\n".join(notes) + "\n\n包含诊断日志及房间测试图片，"
                                         "不包含原blend、房间JSON或密钥；未修改正式服务。\n", encoding="utf-8")
    archive_path = folder.with_suffix(".zip")
    with zipfile.ZipFile(archive_path, "x", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.iterdir()):
            if path.is_file():
                archive.write(path, path.name)
    for note in notes:
        print(note, flush=True)
    print("Report ZIP: " + str(archive_path), flush=True)
    print("请下载这份ZIP发回；FAIL也是有效诊断结果，不必重跑。", flush=True)
    return 0 if all(result["passed"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
