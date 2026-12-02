"""LightShield 原生桌面外壳：回环 WSGI 服务 + pywebview 窗口。"""

from __future__ import annotations

import contextlib
import os
import secrets
import socket
import sys
import threading
from pathlib import Path

from flask import Flask, jsonify, redirect, request, session, url_for
from werkzeug.serving import WSGIRequestHandler, make_server

from lightshield.config import get_config
from lightshield.web.app import create_app
from lightshield.web.auth import DEFAULT_USERNAME

LOOPBACK_HOST = "127.0.0.1"


def reserve_loopback_port() -> int:
    """由内核分配一个回环端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((LOOPBACK_HOST, 0))
        return int(sock.getsockname()[1])


class DesktopBootstrap:
    """一次性桌面启动令牌，令牌消费或撤销后均不可再次使用。"""

    def __init__(self, token: str) -> None:
        self._token = token
        self._consumed = False
        self._lock = threading.Lock()

    def install(self, app: Flask) -> None:
        """把启动令牌校验挂到既有 Flask 请求流程。"""
        if app.config.get("LIGHTSHIELD_DESKTOP_BOOTSTRAP") is not None:
            raise RuntimeError("desktop bootstrap is already installed")
        app.config["LIGHTSHIELD_DESKTOP_BOOTSTRAP"] = self

        @app.before_request
        def _consume_desktop_token():
            supplied = request.args.get("t")
            if supplied is None:
                return None
            if request.method != "GET" or request.path != "/" or request.remote_addr != LOOPBACK_HOST:
                return self._forbidden()
            with self._lock:
                token_matches = secrets.compare_digest(supplied.encode("utf-8"), self._token.encode("ascii"))
                if self._consumed or not token_matches:
                    return self._forbidden()
                self._consumed = True
            session["user"] = os.environ.get("LS_WEB_USERNAME", DEFAULT_USERNAME)
            session["desktop_bootstrap"] = True
            session.permanent = True
            return redirect(url_for("pages.index"))

    def revoke(self) -> None:
        """窗口关闭后撤销启动令牌。"""
        with self._lock:
            self._consumed = True

    @staticmethod
    def _forbidden():
        return jsonify({"error": True, "message": "桌面启动令牌无效或已使用", "code": 403}), 403


class _DesktopRequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-") -> None:
        """不把含一次性 token 的 URL 写入终端日志。"""


class DesktopServer:
    """可在线程中启动并可靠关闭的本机 WSGI 服务。"""

    def __init__(self, app: Flask, port: int | None = None) -> None:
        self.port = port or reserve_loopback_port()
        self._server = make_server(
            LOOPBACK_HOST,
            self.port,
            app,
            threaded=True,
            request_handler=_DesktopRequestHandler,
        )
        self._thread = threading.Thread(target=self._server.serve_forever, name="lightshield-web", daemon=True)

    @property
    def host(self) -> str:
        return LOOPBACK_HOST

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK_HOST}:{self.port}"

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        if self._thread.is_alive():
            self._server.shutdown()
        self._server.server_close()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    def __enter__(self) -> DesktopServer:
        """启动并返回上下文中的服务。"""
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        """退出上下文时关闭服务。"""
        self.close()


def create_desktop_app() -> tuple[Flask, DesktopBootstrap]:
    """创建复用既有鉴权与 CSRF 流程的桌面应用。"""
    config = get_config()
    with contextlib.suppress(Exception):
        config.load("lightshield.yaml")
    app = create_app(config=config)
    bootstrap = DesktopBootstrap(secrets.token_urlsafe(32))
    bootstrap.install(app)
    return app, bootstrap


def _resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative


def _install_windows_icon(title: str, icon_path: Path) -> None:
    """通过 Win32 为源码窗口设置图标，不依赖 pywebview 的非通用参数。"""
    if sys.platform != "win32" or not icon_path.is_file():
        return

    def apply_icon() -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageW.restype = wintypes.LPARAM
        for _ in range(100):
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                for size, selector in ((16, 0), (32, 1)):
                    icon = user32.LoadImageW(None, str(icon_path), 1, size, size, 0x10)
                    if icon:
                        user32.SendMessageW(hwnd, 0x80, selector, icon)
                return
            import time

            time.sleep(0.05)

    threading.Thread(target=apply_icon, name="lightshield-icon", daemon=True).start()


def main() -> int:
    """启动原生窗口，窗口关闭后完整回收本地服务。"""
    try:
        import webview
    except ImportError:
        print("[错误] 桌面模式需要安装 pywebview。请运行: pip install lightshield[web,desktop]")
        return 1

    app, bootstrap = create_desktop_app()
    server = DesktopServer(app)
    server.start()
    try:
        url = f"{server.url}/?t={bootstrap._token}"
        title = "轻盾 LightShield"
        webview.create_window(
            title,
            url,
            width=1280,
            height=800,
            min_size=(1024, 700),
        )
        _install_windows_icon(title, _resource_path("packaging/icons/app.ico"))
        webview.start(private_mode=True)
    finally:
        bootstrap.revoke()
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
