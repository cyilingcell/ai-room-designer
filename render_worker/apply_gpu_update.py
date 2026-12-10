"""Back up and update only the renderer files, then check three real GPU jobs.

Run on the Linux server from /root/autodl-tmp/room-renderer. No dependencies or
keys are changed. Stops only this directory's exact room-renderer service.
"""
import argparse
import hashlib
import json
from datetime import datetime
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

SOFA_FILE = "vendor/furniture/glam-velvet-sofa.glb"
SOFA_CREDIT = "vendor/furniture/CREDITS.txt"
UPDATE_FILES = ("furniture_schema.py", "render_contract.py", "render_styles.py", "render_worker/home_styling.py",
                "render_worker/render_scene.py", "render_worker/service.py", "render_worker/smoke-test.py",
                "render_worker/design-demo-scenes.json", "render_worker/inventory-demo-scenes.json",
                "furniture_definitions.py", "furniture-definitions.json", "render_worker/open-furniture-demo-scenes.json",
                SOFA_FILE, SOFA_CREDIT)
OPTIONAL_NEW_FILES = {"render_worker/home_styling.py", "render_worker/design-demo-scenes.json", "render_worker/inventory-demo-scenes.json",
                      "furniture_definitions.py", "furniture-definitions.json", "render_worker/open-furniture-demo-scenes.json",
                      SOFA_FILE, SOFA_CREDIT}


def service_matches(parts):
    try:
        return ("-m" in parts and parts[parts.index("-m") + 1] == "uvicorn"
                and "render_worker.entrypoint:app" in parts
                and parts[parts.index("--port") + 1] == "8091")
    except (ValueError, IndexError):
        return False


def service_pids(root):
    result = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            parts = entry.joinpath("cmdline").read_bytes().decode(errors="replace").strip("\0").split("\0")
            if service_matches(parts) and entry.joinpath("cwd").resolve() == root:
                result.append(int(entry.name))
        except OSError:
            continue
    return result


def prepare_update(root, bundle, backup):
    """Validate every source before stopping the service; copy only explicit files."""
    with zipfile.ZipFile(bundle) as archive:
        updates = {name: archive.read(name) for name in UPDATE_FILES}
    for name, source in updates.items():
        if name.endswith(".py"):
            compile(source, name, "exec")
        elif name == SOFA_FILE:
            if hashlib.sha256(source).hexdigest() != "6c5bda0e221d07fff545cdea1589f479293bea8cd95fbae9b3de0f718e882f0b":
                raise ValueError("Detailed sofa GLB checksum mismatch")
        elif name == SOFA_CREDIT:
            source.decode("utf-8")
        else:
            json.loads(source)
        if ((not (root / name).is_file() and name not in OPTIONAL_NEW_FILES) or (root / name).is_symlink()
                or not (root / name).resolve().is_relative_to(root.resolve())):
            raise ValueError("Expected existing renderer file: " + name)
    for name in UPDATE_FILES:
        target = backup / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if (root / name).is_file():
            shutil.copy2(root / name, target)
    return updates


def launch(root):
    with (root / "render-service.log").open("ab") as log:
        log.write(b"\n=== starting saved-scene-v2 GPU service ===\n")
        log.flush()
        process = subprocess.Popen(["bash", "render_worker/start-server.sh"], cwd=root,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (root / "render-service.pid").write_text(str(process.pid), encoding="ascii")
    return process


def restore_update(root, backup):
    for name in UPDATE_FILES:
        target = root / name
        if not target.resolve().is_relative_to(root.resolve()) or target.is_symlink():
            raise ValueError("Unexpected restore path: " + name)
        if (backup / name).is_file():
            shutil.copy2(backup / name, target)
        elif name in OPTIONAL_NEW_FILES and target.is_file():
            target.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, nargs="?", default=Path(sys.argv[0]))
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Run this updater on the rented Linux GPU server")
    root = Path.cwd().resolve()
    for name in (".render-env", ".render-venv/bin/python", "render_worker/start-server.sh"):
        if not (root / name).is_file():
            parser.error("Run from the existing room-renderer directory; missing " + name)
    backup = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("gpu-backup-%Y%m%d-%H%M%S-"), dir=root.parent))
    updates = prepare_update(root, args.bundle.resolve(), backup)
    print("Backup: " + str(backup), flush=True)
    for pid in service_pids(root):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 30
    while service_pids(root):
        if time.monotonic() >= deadline:
            raise SystemExit("Existing renderer is still shutting down; source files were not changed. Wait for its active job to finish.")
        time.sleep(0.5)
    try:
        with socket.create_connection(("127.0.0.1", 8091), timeout=1):
            raise SystemExit("Port 8091 belongs to another process; source files were not changed.")
    except ConnectionRefusedError:
        pass
    process = None
    try:
        for name, source in updates.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = target.with_name(target.name + ".update-tmp")
            staging.write_bytes(source)
            os.replace(staging, target)
        process = launch(root)
        deadline = time.monotonic() + 60
        while True:
            if process.poll() is not None:
                raise RuntimeError("Updated service exited; see render-service.log")
            try:
                with socket.create_connection(("127.0.0.1", 8091), timeout=1):
                    break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Updated service did not start within 60 seconds")
                time.sleep(0.5)
    except Exception:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=20)
        restore_update(root, backup)
        launch(root)
        print("Startup failed; original source restored. Backup: " + str(backup), flush=True)
        raise
    print("Updated service started. Rendering the detailed sofa sample...", flush=True)
    check = subprocess.run(["bash", "-c", "source .render-env; exec .render-venv/bin/python render_worker/smoke-test.py --sofa"],
                           cwd=root, check=False, shell=False)
    print("Backup retained at: " + str(backup), flush=True)
    return check.returncode


if __name__ == "__main__":
    raise SystemExit(main())
