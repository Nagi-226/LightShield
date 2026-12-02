"""七页路由冒烟测试 —— 上一轮事故的回归钉子。

上一轮 1023 个测试全绿，而主功能页 ``/scan`` 实际是 **500**
（模板里写了单参的 ``t(key, {...})``，而模板全局 ``t`` 只接受一个参数）。
没有任何测试真的请求过这七条路由，于是没人发现。

这道闸门覆盖：

1. 七条路由全部 200，且响应体非空（长度 > 1000 字节，防"200 但其实是空壳"）；
2. ``/scan`` 在 **nmap 不可用** 的上下文下仍必须 200，并渲染 nmap 提示横幅
   （``id="nmap-banner"``）—— 这一条就是那次 500 的回归钉子；
3. 断言只依赖元素 id / class，不依赖具体文案，避免 i18n 改动把测试打红。
"""

from __future__ import annotations

import pytest

from lightshield.config import LightShieldConfig
from lightshield.scanners.nmap_availability import NmapAvailability
from lightshield.web.app import create_app

# 七个模块页（设计文档 §2 路由表）
PAGE_ROUTES = [
    "/",
    "/scan",
    "/findings",
    "/harden",
    "/devices",
    "/history",
    "/settings",
]


@pytest.fixture
def app(tmp_path):
    """配置一个指向临时 DB 的 Flask 应用（不碰真实 data/）。"""
    config = LightShieldConfig()
    config.jwt_secret = "test-secret-key-for-routes-smoke"
    config.db_url = str(tmp_path / "smoke.db")
    flask_app = create_app(config=config)
    flask_app.config["TESTING"] = True
    return flask_app


@pytest.fixture
def client(app):
    """未登录的测试客户端。"""
    return app.test_client()


@pytest.fixture
def auth_client(client):
    """注入登录态：直接写 session，不走 /api/login（不受速率限制影响）。"""
    with client.session_transaction() as sess:
        sess["user"] = "admin"
    return client


@pytest.mark.parametrize("route", PAGE_ROUTES)
def test_page_renders_ok(auth_client, route):
    """七页都要 200，且响应体不是空壳。"""
    response = auth_client.get(route)
    assert response.status_code == 200, f"{route} 返回 {response.status_code}"
    body = response.get_data(as_text=True)
    assert len(body) > 1000, f"{route} 响应体只有 {len(body)} 字节，像空壳/错误页"


@pytest.mark.parametrize("route", PAGE_ROUTES)
def test_page_uses_app_shell(auth_client, route):
    """七页都应渲染桌面外壳（左侧导航 + 内容区）。"""
    body = auth_client.get(route).get_data(as_text=True)
    assert 'class="app-shell"' in body, f"{route} 没有渲染 app-shell"
    assert 'class="app-content"' in body, f"{route} 没有渲染 app-content"


def test_scan_renders_nmap_banner_when_nmap_missing(auth_client, monkeypatch):
    """回归钉子：nmap 不可用时 /scan 仍必须 200，且显示 nmap 提示横幅。

    打桩的是**调用点**：``lightshield/web/pages.py`` 在 import 时就把
    ``probe_nmap`` 绑到了自己的命名空间，只 patch 模块属性不会影响已绑定的
    名字，必须 patch ``lightshield.web.pages.probe_nmap``。
    """
    unavailable = NmapAvailability(available=False, reason="nmap_not_found: nmap")
    monkeypatch.setattr("lightshield.web.pages.probe_nmap", lambda *a, **k: unavailable)

    response = auth_client.get("/scan")
    assert response.status_code == 200, "nmap 不可用时 /scan 仍然 500 了"
    body = response.get_data(as_text=True)
    assert 'id="nmap-banner"' in body, "nmap 不可用时没有渲染 nmap 提示横幅"


def test_scan_renders_nmap_available_without_banner(auth_client, monkeypatch):
    """当 nmap 可用时不应出现"不可用"横幅（别把两种状态搞反）。"""
    available = NmapAvailability(available=True, reason="", version="Nmap 7.94")
    monkeypatch.setattr("lightshield.web.pages.probe_nmap", lambda *a, **k: available)

    response = auth_client.get("/scan")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'id="nmap-banner"' not in body


def test_devices_page_renders_even_without_reports(auth_client):
    """没有板端上报时 /devices 也要 200（回落到示例数据，不是报错页）。"""
    response = auth_client.get("/devices")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "ESP32" in body, "设备页没有渲染任何设备信息"


def test_guest_is_redirected_to_login(client):
    """未登录访问受保护页 → 302 回登录页。"""
    response = client.get("/scan")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")
