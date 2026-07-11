from __future__ import annotations

import argparse
import ipaddress
import json
import mimetypes
import os
import signal
import subprocess
import sys
import threading
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__
from .config import (
    DATABASE_PATH,
    LOCK_PATH,
    MAX_URLS_PER_REQUEST,
    OUTPUT_DIR,
    PROJECT_ROOT,
    RUNTIME_HOME,
    STATIC_DIR,
    ensure_directories,
)
from .manager import DownloadManager
from .lock import ApplicationLock
from .store import TaskStore


MAX_REQUEST_BYTES = 128 * 1024


class VideoDLApplication:
    def __init__(self, *, max_workers: int = 2):
        ensure_directories()
        self.output_dir = OUTPUT_DIR.resolve()
        self.static_dir = STATIC_DIR.resolve()
        self.store = TaskStore(DATABASE_PATH, self.output_dir)
        self.manager = DownloadManager(
            self.store,
            project_root=PROJECT_ROOT,
            output_dir=self.output_dir,
            runtime_home=RUNTIME_HOME,
            max_workers=max_workers,
        )
        self.store.sync_history()
        self.manager.start()

    @property
    def can_reveal(self) -> bool:
        if sys.platform == "darwin":
            return bool(_find_command("open"))
        if os.name == "nt":
            return True
        return bool(_find_command("xdg-open"))

    def reveal_folder(self) -> None:
        self._open_path(self.output_dir, reveal=False)

    def reveal_file(self, path: Path) -> None:
        self._open_path(path, reveal=True)

    def _open_path(self, path: Path, *, reveal: bool) -> None:
        path = path.resolve()
        if not path.exists():
            raise FileNotFoundError("文件已被移动或删除")
        if sys.platform == "darwin":
            command = ["open", "-R", str(path)] if reveal else ["open", str(path)]
        elif os.name == "nt":
            if reveal:
                command = ["explorer", f"/select,{path}"]
            else:
                command = ["explorer", str(path)]
        else:
            command = ["xdg-open", str(path.parent if reveal else path)]
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "无法打开文件管理器").strip()
            raise RuntimeError(message)

    def shutdown(self) -> None:
        self.manager.shutdown()


def _find_command(command: str) -> str | None:
    from shutil import which

    return which(command)


class VideoDLRequestHandler(BaseHTTPRequestHandler):
    server_version = "VideoDLApp/1.0"

    def __init__(self, *args: Any, application: VideoDLApplication, **kwargs: Any):
        self.application = application
        super().__init__(*args, **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route_get(head_only=False)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as error:
            self.log_error("Unhandled GET error: %s", error)
            self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "服务处理请求时出错")

    def do_HEAD(self) -> None:  # noqa: N802
        try:
            self._route_get(head_only=True)
        except Exception as error:
            self.log_error("Unhandled HEAD error: %s", error)
            self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "服务处理请求时出错")

    def do_POST(self) -> None:  # noqa: N802
        try:
            if not self._origin_is_allowed():
                self._send_error(HTTPStatus.FORBIDDEN, "请求来源不受信任")
                return
            self._route_post()
        except ValueError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            self.log_error("Unhandled POST error: %s", error)
            self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "服务处理请求时出错")

    def _route_get(self, *, head_only: bool) -> None:
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path == "/api/health":
            self._send_json(
                {
                    "ok": True,
                    "version": __version__,
                    "can_reveal": self.application.can_reveal,
                    "output_dir": str(self.application.output_dir),
                },
                head_only=head_only,
            )
            return
        if path == "/api/downloads":
            self._send_json(
                {"downloads": self.application.store.list_tasks()},
                head_only=head_only,
            )
            return
        route = self._match_task_route(path, "file")
        if route:
            task_id = route
            query = parse_qs(parsed.query)
            file_id = query.get("file", [None])[0]
            self._send_download(task_id, file_id, head_only=head_only)
            return
        if path == "/" or path == "/index.html":
            self._send_static(self.application.static_dir / "index.html", head_only)
            return
        if path == "/favicon.svg":
            self._send_static(self.application.static_dir / "favicon.svg", head_only)
            return
        if path.startswith("/static/"):
            relative_path = path.removeprefix("/static/")
            static_path = (self.application.static_dir / relative_path).resolve()
            if not static_path.is_relative_to(self.application.static_dir):
                self._send_error(HTTPStatus.NOT_FOUND, "资源不存在")
                return
            self._send_static(static_path, head_only)
            return
        self._send_error(HTTPStatus.NOT_FOUND, "页面不存在")

    def _route_post(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/downloads":
            payload = self._read_json()
            urls = payload.get("urls")
            if not isinstance(urls, list):
                raise ValueError("urls 必须是链接数组")
            if not urls:
                raise ValueError("至少需要一个链接")
            if len(urls) > MAX_URLS_PER_REQUEST:
                raise ValueError(f"每次最多提交 {MAX_URLS_PER_REQUEST} 个链接")
            result = self.application.manager.create(urls)
            self._send_json(result, status=HTTPStatus.ACCEPTED)
            return
        if path == "/api/folder/reveal":
            if not self.application.can_reveal:
                self._send_error(HTTPStatus.NOT_IMPLEMENTED, "当前系统不支持打开目录")
                return
            self.application.reveal_folder()
            self._send_json({"ok": True})
            return
        for action in ("cancel", "retry", "reveal"):
            task_id = self._match_task_route(path, action)
            if not task_id:
                continue
            if action == "cancel":
                if not self.application.manager.cancel(task_id):
                    self._send_error(HTTPStatus.CONFLICT, "当前任务无法取消")
                    return
                self._send_json({"task": self.application.store.get_task(task_id)})
                return
            if action == "retry":
                task = self.application.manager.retry(task_id)
                if task is None:
                    self._send_error(HTTPStatus.CONFLICT, "当前任务无法重试")
                    return
                self._send_json({"task": task}, status=HTTPStatus.ACCEPTED)
                return
            payload = self._read_json(allow_empty=True)
            file_id = payload.get("file_id") if isinstance(payload, dict) else None
            file_data = self.application.store.get_file(task_id, file_id)
            if not file_data or not file_data["exists"] or not file_data["path"]:
                self._send_error(HTTPStatus.NOT_FOUND, "文件已被移动或删除")
                return
            if not self.application.can_reveal:
                self._send_error(HTTPStatus.NOT_IMPLEMENTED, "当前系统不支持定位文件")
                return
            self.application.reveal_file(file_data["path"])
            self._send_json({"ok": True})
            return
        self._send_error(HTTPStatus.NOT_FOUND, "接口不存在")

    @staticmethod
    def _match_task_route(path: str, action: str) -> str | None:
        parts = path.strip("/").split("/")
        if (
            len(parts) == 4
            and parts[0] == "api"
            and parts[1] == "downloads"
            and parts[2]
            and parts[3] == action
        ):
            return parts[2]
        return None

    def _read_json(self, *, allow_empty: bool = False) -> dict[str, Any]:
        content_length_value = self.headers.get("Content-Length", "0")
        try:
            content_length = int(content_length_value)
        except ValueError as error:
            raise ValueError("Content-Length 无效") from error
        if content_length > MAX_REQUEST_BYTES:
            raise ValueError("请求内容过大")
        if content_length <= 0:
            if allow_empty:
                return {}
            raise ValueError("请求内容为空")
        raw_body = self.rfile.read(content_length)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("请求 JSON 格式无效") from error
        if not isinstance(payload, dict):
            raise ValueError("请求内容必须是 JSON 对象")
        return payload

    def _send_download(
        self, task_id: str, file_id: str | None, *, head_only: bool
    ) -> None:
        file_data = self.application.store.get_file(task_id, file_id)
        if not file_data or not file_data["exists"] or not file_data["path"]:
            self._send_error(HTTPStatus.NOT_FOUND, "文件已被移动或删除")
            return
        path: Path = file_data["path"]
        size = path.stat().st_size
        media_type = file_data["media_type"] or "application/octet-stream"
        fallback_name = "download" + path.suffix.lower()
        encoded_name = quote(path.name, safe="")
        self.send_response(HTTPStatus.OK)
        self._send_security_headers()
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(size))
        self.send_header(
            "Content-Disposition",
            f"attachment; filename=\"{fallback_name}\"; filename*=UTF-8''{encoded_name}",
        )
        self.send_header("Cache-Control", "private, no-store")
        self.end_headers()
        if head_only:
            return
        with path.open("rb") as file_handle:
            while chunk := file_handle.read(1024 * 1024):
                self.wfile.write(chunk)

    def _send_static(self, path: Path, head_only: bool) -> None:
        if not path.is_file():
            self._send_error(HTTPStatus.NOT_FOUND, "资源不存在")
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self._send_security_headers()
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def _send_json(
        self,
        payload: dict[str, Any],
        *,
        status: HTTPStatus = HTTPStatus.OK,
        head_only: bool = False,
    ) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def _send_error(self, status: HTTPStatus, message: str) -> None:
        if self.wfile.closed:
            return
        self._send_json({"error": message}, status=status)

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: https:; "
            "style-src 'self'; script-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )

    def _origin_is_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            parsed = urlsplit(origin)
            hostname = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError:
            return False
        return (
            parsed.scheme in {"http", "https"}
            and hostname in {"localhost", "127.0.0.1", "::1"}
            and port == self.server.server_address[1]
        )

    def log_message(self, message_format: str, *args: Any) -> None:
        if self.path.startswith("/api/") and self.command in {"POST", "DELETE"}:
            super().log_message(message_format, *args)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    max_workers: int = 2,
    open_browser: bool = True,
) -> None:
    try:
        is_loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise ValueError("为保护本机下载接口，服务只能绑定 loopback 地址")

    with ApplicationLock(LOCK_PATH):
        application = VideoDLApplication(max_workers=max_workers)
        handler = partial(VideoDLRequestHandler, application=application)
        server = ReusableThreadingHTTPServer((host, port), handler)
        actual_port = server.server_address[1]
        url = f"http://{host}:{actual_port}"
        print(f"VideoDL 已启动：{url}", flush=True)
        print(f"下载目录：{application.output_dir}", flush=True)

        if open_browser:
            timer = threading.Timer(0.6, lambda: webbrowser.open(url))
            timer.daemon = True
            timer.start()

        stopping = False

        def stop_server(_signum: int, _frame: Any) -> None:
            nonlocal stopping
            if stopping:
                return
            stopping = True
            threading.Thread(target=server.shutdown, daemon=True).start()

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, stop_server)
            signal.signal(signal.SIGTERM, stop_server)
        try:
            server.serve_forever(poll_interval=0.25)
        finally:
            server.server_close()
            application.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="VideoDL 本地下载应用")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workers", type=int, default=2, choices=range(1, 5))
    parser.add_argument("--no-browser", action="store_true")
    arguments = parser.parse_args()
    try:
        is_loopback = arguments.host == "localhost" or ipaddress.ip_address(
            arguments.host
        ).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        parser.error("为保护本机下载接口，--host 只能使用 loopback 地址")
    serve(
        arguments.host,
        arguments.port,
        max_workers=arguments.workers,
        open_browser=not arguments.no_browser,
    )


if __name__ == "__main__":
    main()
