#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# 在租用服务器中由用户运行，不在开发机自动安装。
python3 -m venv .render-venv
.render-venv/bin/python -m pip install -r render_worker/requirements.txt
if [ ! -f .render-env ]; then
  umask 077
  .render-venv/bin/python - <<'PY'
import pathlib,secrets
pathlib.Path('.render-env').write_text('export ROOM_RENDER_TOKEN=' + secrets.token_urlsafe(32) + '\nexport ROOM_RENDER_DATA="$PWD/render-data"\nexport BLENDER_BIN=blender\n')
PY
fi
printf '%s\n' 'Python environment ready. Install Blender 4.5 LTS and configure BLENDER_BIN in .render-env, then run render_worker/start-server.sh.'
