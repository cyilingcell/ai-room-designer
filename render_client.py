"""连接用户自己的 GPU 工作进程。不是第三方生图 API，不携带 DeepSeek 密钥。"""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class RenderConnectionError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class RenderClient:
    def __init__(self, url=None, token=None):
        self.url = (url if url is not None else os.getenv("ROOM_RENDER_URL", "")).rstrip("/")
        self.token = token if token is not None else os.getenv("ROOM_RENDER_TOKEN", "")
        if self.url:
            parsed = urlparse(self.url)
            if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or \
                    not (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"))):
                raise ValueError("渲染服务使用HTTPS，或通过SSH隧道连接本机环回地址。")

    @property
    def configured(self):
        return bool(self.url and len(self.token) >= 32)

    def request(self, path, body=None, binary=False):
        if not self.configured:
            raise RenderConnectionError("GPU服务器尚未连接。请按服务器指南配置连接。")
        req = Request(self.url + path, method="POST" if body is not None else "GET",
            data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=12) as response:
                data = response.read(40 * 1024 * 1024 + 1)
                if len(data) > 40 * 1024 * 1024:
                    raise RenderConnectionError("渲染服务响应过大。")
                return data if binary else json.loads(data)
        except HTTPError as error:
            messages = {401: "GPU服务器连接凭据不匹配。", 404: "GPU服务器没有找到这项任务。",
                        429: "GPU服务器队列已满，请等待当前任务完成。"}
            raise RenderConnectionError(messages.get(error.code, "GPU服务器暂时无法处理请求。"), error.code) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise RenderConnectionError("暂时无法连接GPU服务器。检查服务器和SSH隧道后，可继续查询同一任务。") from None

    def health(self): return self.request("/health")
    def submit(self, request): return self.request("/jobs", request)
    def job(self, job_id): return self.request("/jobs/" + job_id)
    def image(self, job_id): return self.request("/jobs/" + job_id + "/image", binary=True)
