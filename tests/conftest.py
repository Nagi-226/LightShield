"""pytest 全局夹具（跨测试文件的隔离）。

Web 层有两处**模块级可变全局态**，它们跨测试文件累积，会把后续用例打成"假失败"。
本文件在每个用例前后各清一次；``lightshield/web/auth.py`` 与
``lightshield/web/ratelimit.py`` 的**生产逻辑一字不改**。

① API 速率限制器（真正的元凶）
--------------------------------
``lightshield/web/ratelimit.py`` 有一个模块级单例 ``_limiter``，其 ``_store``
按来源 IP 记录请求时间戳（滑动窗口 1 小时，上限 ``rate_limit_per_hour``，默认 100）。

``app.py`` 的 ``before_request`` 对**所有** ``api.*`` 端点计数，而
``POST /api/login`` 本身就是 api 端点 —— 所以它**自己占配额**。全量顺序执行时，
前序用例的 api 调用会把 127.0.0.1 的窗口打满，后续用例的登录 POST 直接收到
**429**，于是 ``auth_client`` 夹具登录失败、页面拿到 **302**（跳登录页）而不是 200。

表现：单跑通过、整套件失败，与用例逻辑无关。

② 登录失败计数
--------------
``lightshield/web/auth.py`` 的 ``_login_failures`` 同样是模块级字典，
按 IP 记录登录失败次数（``MAX_FAILURES = 5`` 后进入指数退避锁定期）。
测试里有**故意失败**的登录用例，累积后会触发锁定期，同样让后续登录失败。

两者都清，即可让用例之间互不干扰（只改测试态，不放宽任何生产闸门）。
"""

from __future__ import annotations

import pytest

from lightshield.web import auth as _auth
from lightshield.web import ratelimit as _ratelimit


def _clear_web_globals() -> None:
    """清空 Web 层的模块级可变全局态。"""
    with _auth._login_lock:
        _auth._login_failures.clear()
    limiter = _ratelimit.get_limiter()
    limiter._store.clear()


@pytest.fixture(autouse=True)
def _reset_web_module_globals():
    """每个用例前后清空 Web 层模块级全局态，避免跨文件污染。"""
    _clear_web_globals()
    yield
    _clear_web_globals()
