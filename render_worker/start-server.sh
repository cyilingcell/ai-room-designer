#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .render-env
"$BLENDER_BIN" --background --factory-startup --python-exit-code 1 --python render_worker/render_scene.py -- --probe gpu-probe.json
exec .render-venv/bin/python -m uvicorn render_worker.entrypoint:app --host 127.0.0.1 --port 8091 --workers 1
