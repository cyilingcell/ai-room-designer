"""Independent Blender cube comparison; stdlib only, no network or service changes.

Run from the renderer directory after sourcing .render-env. CPU is used only for
the tiny comparison image; the production worker's GPU policy is unchanged.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import zipfile


PROBE_SCRIPT = r'''
import bpy
import json
from pathlib import Path
import sys
import time

backend, output, report = sys.argv[sys.argv.index("--") + 1:]
started = time.monotonic()
# --factory-startup supplies Blender's own cube, camera and light. No room code.
scene = bpy.context.scene
scene.render.engine = "CYCLES"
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
        raise RuntimeError("No CUDA GPU found. Diagnostic will not fall back to CPU.")
    scene.cycles.device = "GPU"
elif backend == "CPU":
    scene.cycles.device = "CPU"
else:
    raise ValueError("Unknown diagnostic backend")
scene.cycles.samples = 8
scene.cycles.use_adaptive_sampling = False
scene.cycles.use_denoising = False
scene.render.resolution_x = 256
scene.render.resolution_y = 256
scene.render.resolution_percentage = 100
scene.render.threads_mode = "FIXED"
scene.render.threads = 2
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = output
metadata = {"backend": backend, "scene_device": scene.cycles.device,
            "devices": devices, "blender_version": bpy.app.version_string,
            "scene": "Blender factory cube", "samples": 8,
            "denoising": False, "resolution": [256, 256]}
print(json.dumps(metadata), flush=True)
bpy.ops.render.render(write_still=True)
metadata.update(render_completed=True, elapsed_s=round(time.monotonic()-started, 3))
Path(report).write_text(json.dumps(metadata, indent=2), encoding="utf-8")
'''


def run_logged(command, log_path, timeout):
    """Bound each subprocess and retain its full output even after a crash."""
    started = time.monotonic()
    result = {"returncode": None, "timed_out": False}
    with log_path.open("wb") as log:
        try:
            process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                     timeout=timeout, check=False, shell=False)
            result["returncode"] = process.returncode
        except subprocess.TimeoutExpired:
            result["timed_out"] = True
        except OSError as error:
            log.write(str(error).encode("utf-8", errors="replace"))
    result["elapsed_s"] = round(time.monotonic() - started, 3)
    return result


def image_is_cube_preview(path):
    try:
        with path.open("rb") as file:
            header = file.read(24)
        return (path.stat().st_size > 32 and header[:8] == b"\x89PNG\r\n\x1a\n"
                and header[12:16] == b"IHDR"
                and struct.unpack(">II", header[16:24]) == (256, 256))
    except (OSError, struct.error):
        return False


def run_probe(blender, script, folder, backend, timeout):
    prefix = backend.lower() + "-cube"
    image_path = folder / (prefix + ".png")
    report_path = folder / (prefix + ".json")
    log_path = folder / (prefix + ".log")
    command = [blender, "--background", "--factory-startup", "--disable-autoexec",
               "--python-exit-code", "1", "--python", str(script), "--", backend,
               str(image_path), str(report_path)]
    result = {"backend": backend, **run_logged(command, log_path, timeout)}
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    device_matches = report.get("scene_device") == ("GPU" if backend == "CUDA" else "CPU")
    if backend == "CUDA":
        devices = report.get("devices", [])
        device_matches = device_matches and bool(devices) and all(
            isinstance(device, dict) and device.get("type") == "CUDA" for device in devices)
    result["passed"] = bool(
        result["returncode"] == 0 and not result["timed_out"]
        and report.get("render_completed") is True and report.get("backend") == backend
        and device_matches and image_is_cube_preview(image_path))
    # The first fault is more useful than the cascading CUDA cleanup errors.
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if any(marker in line.lower() for marker in (
                "illegal address", "out of memory", "runtimeerror:", "error:", "cannot open")):
            result["first_error"] = line.strip()[:600]
            break
    return result


def conclusion(results):
    gpu, cpu = results
    if gpu["passed"] and cpu["passed"]:
        return ("BOTH_PASSED", "小方块的GPU和CPU渲染均成功。GPU能执行基础渲染，"
                "下一步检查房间场景及更重负载；这不等于完整房间已修复。")
    if not gpu["passed"] and cpu["passed"]:
        return ("GPU_BASELINE_FAILED", "小方块CPU成功、CUDA GPU失败。问题在不使用房间代码时仍能复现，"
                "应优先排查该实例的Blender/GPU/驱动组合；尚不能单凭此结果判定显卡损坏。")
    if gpu["passed"]:
        return ("CPU_BASELINE_FAILED", "小方块GPU成功、CPU失败。先查看CPU对照日志；完整房间仍待验证。")
    return ("BOTH_FAILED", "两项基础测试均失败。先检查日志中的Blender启动、依赖和渲染错误，"
            "暂不能归因于GPU硬件。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", default=os.getenv("BLENDER_BIN", "blender"))
    parser.add_argument("--output-dir", type=Path, default=Path.cwd().parent)
    parser.add_argument("--timeout", type=int, default=120, help="Each render timeout in seconds (30-600).")
    args = parser.parse_args()
    if not 30 <= args.timeout <= 600:
        parser.error("--timeout must be between 30 and 600")
    blender = shutil.which(args.blender)
    if not blender:
        parser.error("Blender not found. Run: source .render-env")
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="gpu-diagnostic-", dir=output_dir))
    script = folder / "cube_probe.py"
    script.write_text(PROBE_SCRIPT, encoding="utf-8")
    # Collect only explicit hardware/version fields, never environment or tokens.
    system = {
        "blender_version": run_logged([blender, "--version"], folder / "blender-version.log", 20),
        "nvidia_smi": run_logged([
            "nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used",
            "--format=csv"], folder / "nvidia-smi.log", 20),
    }
    results = []
    for backend in ("CUDA", "CPU"):
        print(f"Running {backend} factory cube (256x256, 8 samples)...", flush=True)
        result = run_probe(blender, script, folder, backend, args.timeout)
        results.append(result)
        print(f"{backend}: {'PASS' if result['passed'] else 'FAIL'}", flush=True)
        if result.get("first_error"):
            print(result["first_error"], flush=True)
    code, message = conclusion(results)
    summary = {"diagnosis": code, "explanation": message, "tests": results, "system": system,
               "note": "CPU is diagnostic only. No production settings were changed. No model APIs used."}
    (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "README.txt").write_text(message + "\n\n仅含独立小方块测试和硬件版本信息。"
                                         "没有读取房间文件、服务令牌或模型密钥。\n", encoding="utf-8")
    archive_path = folder.with_suffix(".zip")
    with zipfile.ZipFile(archive_path, "x", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.iterdir()):
            if path.is_file():
                archive.write(path, path.name)
    print("\n" + message, flush=True)
    print("Report ZIP: " + str(archive_path), flush=True)
    print("请下载该ZIP并发回；无需重复运行房间样片。", flush=True)
    return 0 if all(result["passed"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
