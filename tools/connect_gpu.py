"""Interactive local launcher: SSH tunnel, private render credentials, then studio.

SSH handles its own host confirmation/password in the user's console. Render
credentials travel through captured SSH stdout and remain in this process only.
"""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.request import Request, urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
READY_PREFIX = "ROOM_STUDIO_READY "
REQUIRED_PIPELINE = "saved-scene-v2"
SUPPORTED_PIPELINES = {"saved-scene-v1", REQUIRED_PIPELINE}
SECRET_ENV = {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ROOM_RENDER_TOKEN"}

REMOTE_PROBE = r'''
import json, os, sys, time
from urllib.request import Request, urlopen
prefix = "ROOM_STUDIO_READY "
token = os.environ.get("ROOM_RENDER_TOKEN", "")
if len(token) < 32:
    print(prefix + json.dumps({"error": "render_token_missing"}), flush=True)
    raise SystemExit(1)
try:
    req = Request("http://127.0.0.1:8091/health", headers={"Authorization": "Bearer " + token})
    with urlopen(req, timeout=10) as response:
        health = json.load(response)
except Exception:
    print(prefix + json.dumps({"error": "render_service_unavailable"}), flush=True)
    raise SystemExit(1)
print(prefix + json.dumps({"token": token, "pipeline": health.get("pipeline")}), flush=True)
while True:
    time.sleep(15)
    try:
        print("ROOM_STUDIO_HEARTBEAT", flush=True)
    except (BrokenPipeError, OSError):
        os._exit(0)
'''


def validate_settings(settings):
    host, user, port = settings.get("host", ""), settings.get("user", "root"), settings.get("port")
    remote_dir = settings.get("remote_dir", "/root/autodl-tmp/room-renderer")
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host):
        raise ValueError("SSH地址格式无效，请检查本机连接配置。")
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,31}", user):
        raise ValueError("SSH用户名格式无效。")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("SSH端口应为1～65535之间的整数。")
    if not isinstance(remote_dir, str) or not remote_dir.startswith("/") or ".." in PurePosixPath(remote_dir).parts or any(ord(c) < 32 for c in remote_dir):
        raise ValueError("服务器项目目录无效。")
    return {"host": host, "user": user, "port": port, "remote_dir": remote_dir}


def available_port(preferred):
    for port in range(preferred, preferred + 20):
        try:
            with socket.socket() as probe:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
    raise RuntimeError("本机端口暂不可用，请关闭之前的连接窗口后重试。")


def ssh_command(ssh, settings, port):
    remote = ("set -e\ncd -- " + shlex.quote(settings["remote_dir"]) +
              "\nsource .render-env\nexec .render-venv/bin/python -u -c " + shlex.quote(REMOTE_PROBE))
    return [ssh, "-T", "-n", "-o", "ExitOnForwardFailure=yes", "-o", "StrictHostKeyChecking=ask",
            "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
            "-o", "SendEnv=-*", "-L", f"127.0.0.1:{port}:127.0.0.1:8091",
            "-p", str(settings["port"]), settings["user"] + "@" + settings["host"],
            "bash -lc " + shlex.quote(remote)]


def read_remote_output(stream, messages):
    # Never echo remote stdout: it contains the private renderer credential.
    try:
        for line in stream:
            if line.startswith(READY_PREFIX):
                try:
                    messages.put(json.loads(line[len(READY_PREFIX):]))
                except ValueError:
                    messages.put({"error": "invalid_handshake"})
    finally:
        messages.put(None)


def wait_for_connection(process, messages, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            message = messages.get(timeout=0.25)
        except queue.Empty:
            continue
        if message is None:
            raise RuntimeError("SSH连接已结束，请查看上方登录提示；可重新双击启动。")
        if not isinstance(message, dict):
            raise RuntimeError("服务器连接回复无效。")
        errors = {"render_token_missing": "服务器渲染配置未就绪，请检查 .render-env。",
                  "render_service_unavailable": "GPU服务未启动或认证失败，请先在服务器启动渲染服务。",
                  "invalid_handshake": "服务器连接回复无效。"}
        if message.get("error"):
            raise RuntimeError(errors.get(message["error"], "服务器连接检查失败。"))
        token = message.get("token")
        if not isinstance(token, str) or not 32 <= len(token) <= 512 or any(ord(c) < 32 or ord(c) > 126 for c in token):
            raise RuntimeError("服务器渲染连接凭据无效。")
        if message.get("pipeline") not in SUPPORTED_PIPELINES:
            raise RuntimeError("服务器仍为旧版渲染服务，请先完成GPU服务更新。")
        return token
    raise RuntimeError("SSH登录等待超时，请重新双击启动并完成登录。")


def verify_tunnel(url, token):
    req = Request(url + "/health", headers={"Authorization": "Bearer " + token})
    try:
        with urlopen(req, timeout=12) as response:
            health = json.load(response)
    except Exception:
        raise RuntimeError("本机尚未连通GPU服务，请查看SSH窗口提示后重试。") from None
    if not isinstance(health, dict) or health.get("pipeline") not in SUPPORTED_PIPELINES or health.get("status") != "ok":
        raise RuntimeError("GPU服务版本或状态不匹配。")


def serve_studio(root, renderer_url, token, api_key, process, port, open_browser=True):
    sys.path.insert(0, str(root))
    from render_client import RenderClient
    from server import create_app
    import uvicorn
    app = create_app(root, api_key=api_key, renderer=RenderClient(renderer_url, token))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    stopped = threading.Event()
    url = f"http://127.0.0.1:{port}/studio.html"
    def watch():
        opened = False
        while not stopped.wait(0.25):
            if process.poll() is not None:
                print("\nSSH连接已断开。重新双击启动入口后，可从“我的设计”继续查询已有任务。", flush=True)
                server.should_exit = True
                return
            if server.started and not opened:
                opened = True
                print("\n网页已就绪：" + url, flush=True)
                print("保持本窗口打开；按 Ctrl+C 可关闭网页服务和SSH连接。", flush=True)
                if open_browser:
                    webbrowser.open(url)
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        server.run()
    finally:
        stopped.set()
        thread.join(timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "gpu-connection.local.json")
    parser.add_argument("--without-ai", action="store_true", help="Skip DeepSeek; view history and manual tools only, no new AI layouts.")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    process = None
    try:
        settings = validate_settings(json.loads(args.config.read_text(encoding="utf-8-sig")))
        ssh = shutil.which("ssh")
        if not ssh:
            raise RuntimeError("未找到Windows OpenSSH客户端，请先安装该系统可选功能。")
        tunnel_port, app_port = available_port(8991), available_port(8000)
        print("AI Room Designer · 连接GPU工作台", flush=True)
        # Read the optional model key before starting SSH; it never enters SSH stdin.
        api_key = "" if args.without_ai else (os.getenv("DEEPSEEK_API_KEY", "").strip() or getpass(
            "DeepSeek API Key（输入隐藏；新布局需要此Key，回车仅查看历史和手动工具）：").strip())
        print("\n正在连接GPU服务器。首次连接会显示服务器确认；随后输入AutoDL的SSH登录密码（输入隐藏）。", flush=True)
        child_env = {key: value for key, value in os.environ.items() if key.upper() not in SECRET_ENV}
        process = subprocess.Popen(ssh_command(ssh, settings, tunnel_port), stdout=subprocess.PIPE,
            stderr=None, stdin=None, text=True, encoding="utf-8", errors="replace", bufsize=1,
            shell=False, env=child_env)
        messages = queue.Queue()
        reader = threading.Thread(target=read_remote_output, args=(process.stdout, messages), daemon=True)
        reader.start()
        token = wait_for_connection(process, messages)
        renderer_url = f"http://127.0.0.1:{tunnel_port}"
        verify_tunnel(renderer_url, token)
        print("GPU服务已连接，认证通过。正在打开设计工作台……", flush=True)
        serve_studio(ROOT, renderer_url, token, api_key, process, app_port, not args.no_browser)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        # Expected errors are sanitized; never dump handshake messages or env values.
        message = str(error) if isinstance(error, (ValueError, RuntimeError, FileNotFoundError)) else "连接启动失败，请检查上方SSH提示后重试。"
        print("\n" + message, flush=True)
        return 1
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()


if __name__ == "__main__":
    raise SystemExit(main())
