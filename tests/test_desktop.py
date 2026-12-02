"""桌面外壳的回环监听、一次性 token 与服务关闭测试。"""

from __future__ import annotations

from urllib.request import urlopen

import pytest
from flask import Flask

from lightshield.config import LightShieldConfig
from lightshield.desktop import DesktopBootstrap, DesktopServer, reserve_loopback_port
from lightshield.web.app import create_app

TOKEN = "test-desktop-token"


@pytest.fixture
def desktop_app():
    """创建带一次性桌面 token 的测试应用。"""
    config = LightShieldConfig()
    config.jwt_secret = "test-desktop-secret"
    config.db_url = "data/test-lightshield.db"
    app = create_app(config=config)
    app.config["TESTING"] = True
    bootstrap = DesktopBootstrap(TOKEN)
    bootstrap.install(app)
    return app, bootstrap


def test_bootstrap_token_sets_session_and_cannot_be_replayed(desktop_app):
    """有效 token 写入 session，重放同一 token 必须失败。"""
    app, _ = desktop_app
    client = app.test_client()

    response = client.get(f"/?t={TOKEN}")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")
    assert "session=" in response.headers["Set-Cookie"]
    with client.session_transaction() as session:
        assert session["user"] == "admin"
        assert session["desktop_bootstrap"] is True

    replay = app.test_client().get(f"/?t={TOKEN}")
    assert replay.status_code == 403
    assert replay.get_json()["code"] == 403


def test_bootstrap_rejects_invalid_token_path_and_non_ascii_input(desktop_app):
    """错误 token、非 ASCII 输入和非首页路径均返回 403。"""
    app, _ = desktop_app

    assert app.test_client().get("/?t=wrong").status_code == 403
    assert app.test_client().get("/?t=令牌").status_code == 403
    assert app.test_client().get(f"/static/style.css?t={TOKEN}").status_code == 403


def test_bootstrap_revoke_invalidates_unused_token(desktop_app):
    """窗口关闭对应的 revoke 会使未消费 token 失效。"""
    app, bootstrap = desktop_app
    bootstrap.revoke()

    assert app.test_client().get(f"/?t={TOKEN}").status_code == 403


def test_reserve_loopback_port_is_bindable():
    """内核分配的端口可由 WSGI 服务在回环地址绑定。"""
    port = reserve_loopback_port()
    server = DesktopServer(Flask(__name__), port=port)
    try:
        assert server.host == "127.0.0.1"
        assert server.port == port
    finally:
        server.close()


def test_desktop_server_serves_only_loopback_and_closes_thread():
    """实际 HTTP 请求成功，上下文退出后服务线程停止。"""
    app = Flask(__name__)

    @app.route("/")
    def index():
        return "ok"

    with DesktopServer(app) as server:
        assert server.url.startswith("http://127.0.0.1:")
        with urlopen(server.url, timeout=2) as response:
            assert response.read() == b"ok"
        thread = server._thread

    assert not thread.is_alive()
