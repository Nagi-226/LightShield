"""板端自查上报的端到端链路测试（L4）。

链路：板端 JSON →（投递目录）→ 接入服务 → repository → ``/devices`` 页渲染。

与 ``test_device_ingest.py`` 的分工：那边测**映射层**（纯函数），
这边测**整条链路**——包括运行时的入口（投递目录）、真实 SQLite 落库、
以及页面上三态标记（``✓`` / ``✗`` / ``—``）的最终呈现。

三态是本文件的核心断言：``true→pass`` / ``false→fail`` / ``null→na``，
``null`` 绝不能渲染成 ``✓``。
"""

from __future__ import annotations

import json
import re

import pytest

from lightshield.device.service import DEFAULT_REPORT_DIR, REPORT_DIR_ENV, report_dir
from lightshield.repository.sqlite_repo import SqliteRepository

# =============================================================================
# 夹具
# =============================================================================


@pytest.fixture
def db_path(tmp_path):
    """页面用的 SQLite 数据库路径（临时文件，不碰真实 data/）。"""
    return str(tmp_path / "device-e2e.db")


@pytest.fixture
def drop_dir(tmp_path):
    """板端上报投递目录。"""
    directory = tmp_path / "device_reports"
    directory.mkdir()
    return directory


@pytest.fixture
def app(tmp_path, db_path, drop_dir, monkeypatch):
    """指向临时 DB + 临时投递目录的 Flask 应用。"""
    from lightshield.config import LightShieldConfig
    from lightshield.web.app import create_app

    monkeypatch.setenv(REPORT_DIR_ENV, str(drop_dir))
    config = LightShieldConfig()
    config.jwt_secret = "test-secret-key-for-device-e2e"
    config.db_url = db_path
    flask_app = create_app(config=config)
    flask_app.config["TESTING"] = True
    return flask_app


@pytest.fixture
def auth_client(app):
    """注入登录态的测试客户端。"""
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "admin"
    return client


# =============================================================================
# 辅助
# =============================================================================


def board_report(**security_overrides):
    """构造一份板端上报（security 段可逐项覆盖）。"""
    security = {
        "flash_encryption": True,
        "secure_boot": False,
        "jtag_disabled": True,
        "nvs_encryption": True,
        "partition_ok": True,
        "anti_rollback": None,
    }
    security.update(security_overrides)
    return {
        "device": {
            "model": "ESP32-S3-WROOM-1-N16R8",
            "idf_version": "v6.0.1",
            "fw_version": "0.9.2",
            "security": security,
            "resources": {
                "flash_used": 3642352,
                "flash_slot": 4194304,
                "heap_free": 46152,
                "psram_free": 8126464,
            },
        }
    }


def deliver(drop_dir, payload, name="board-01.json"):
    """把板端上报投递到目录里（模拟板端/桥接进程落盘）。"""
    path = drop_dir / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def row_html(body, label):
    """取出某个检查项所在的表格行 HTML。"""
    pattern = r"<tr>(?:(?!</tr>).)*?" + re.escape(label) + r"(?:(?!</tr>).)*?</tr>"
    match = re.search(pattern, body, re.DOTALL)
    assert match is not None, f"页面里找不到检查项行：{label}"
    return match.group(0)


def state_marker(body, label):
    """取出该检查项的状态标记（``✓`` / ``✗`` / ``—``）。

    只看 ``status-pill`` 里那一个字符 —— 说明列在无备注时也会渲染 ``—``，
    直接在整行里找 ``—`` 会误判。
    """
    match = re.search(r'<span class="status-pill[^"]*"[^>]*>([^<]*)</span>', row_html(body, label))
    assert match is not None, f"检查项行里没有状态标记：{label}"
    return match.group(1).strip()


def device_report_count(db_path):
    """仓库里设备上报记录的条数。"""
    repo = SqliteRepository(db_path)
    records = repo.list_recent(limit=100)
    return sum(1 for item in records if item.get("os_info") and "device" in str(item["os_info"]))


# =============================================================================
# 链路打通
# =============================================================================


def test_board_json_reaches_devices_page(auth_client, drop_dir, db_path):
    """板端 JSON 投进目录 → 入库 → /devices 页显示真实数据。"""
    deliver(drop_dir, board_report())

    response = auth_client.get("/devices")
    assert response.status_code == 200
    body = response.get_data(as_text=True)

    assert "ESP32-S3-WROOM-1-N16R8" in body
    # 真实来源会带出扫描 ID（示例数据不会）
    assert "LS-" in body
    # 数据确实落了库
    assert device_report_count(db_path) == 1


def test_page_falls_back_to_sample_when_no_report(auth_client):
    """仓库里没有上报时，页面回落到示例数据（而不是空页）。"""
    response = auth_client.get("/devices")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "ESP32-S3-WROOM-1-N16R8" in body
    assert "LS-" not in body, "没有真实上报时不该出现扫描 ID"


def test_broken_report_does_not_break_page(auth_client, drop_dir):
    """格式不合法的上报不能把页面打挂。"""
    (drop_dir / "broken.json").write_text('{"no_device": true}', encoding="utf-8")

    response = auth_client.get("/devices")
    assert response.status_code == 200
    assert "ESP32-S3-WROOM-1-N16R8" in response.get_data(as_text=True)


# =============================================================================
# 三态渲染（核心断言）
# =============================================================================


def test_true_renders_pass_marker(auth_client, drop_dir):
    """三态 pass：true → 页面渲染 ✓。"""
    deliver(drop_dir, board_report(flash_encryption=True))

    body = auth_client.get("/devices").get_data(as_text=True)
    assert state_marker(body, "Flash 加密") == "✓"


def test_false_renders_fail_marker(auth_client, drop_dir):
    """三态 fail：false → 页面渲染 ✗。"""
    deliver(drop_dir, board_report(secure_boot=False))

    body = auth_client.get("/devices").get_data(as_text=True)
    assert state_marker(body, "Secure Boot") == "✗"


def test_null_renders_na_marker_not_pass(auth_client, drop_dir):
    """三态 na：null → 页面渲染「—」，绝不能是 ✓。"""
    deliver(drop_dir, board_report(anti_rollback=None))

    body = auth_client.get("/devices").get_data(as_text=True)
    marker = state_marker(body, "抗回滚")
    assert marker == "—", f"null 项应渲染为「—」，实际是 {marker!r}"
    assert marker != "✓", "null（不适用）绝不能被渲染成 ✓（已达标）"


def test_missing_check_is_also_na(auth_client, drop_dir):
    """上报里缺掉的检查项按 na 处理，不按 pass 处理。"""
    payload = board_report()
    del payload["device"]["security"]["partition_ok"]
    deliver(drop_dir, payload)

    body = auth_client.get("/devices").get_data(as_text=True)
    assert state_marker(body, "分区表合规") == "—"


def test_summary_counts_fail_and_na(db_path):
    """未达标数 / 不适用数与三态一致（不依赖页面文案）。"""
    from lightshield.device.service import submit_device_report

    repo = SqliteRepository(db_path)
    raw = json.dumps(board_report(secure_boot=False, anti_rollback=None), ensure_ascii=False)
    submission = submit_device_report(raw, repo=repo)

    assert submission.summary["total"] == 6
    assert submission.summary["failing"] == 1
    assert submission.summary["na"] == 1
    assert submission.states["secure_boot"] == "fail"
    assert submission.states["anti_rollback"] == "na"


# =============================================================================
# 幂等：同一输入跑两遍，结论一致
# =============================================================================


def test_same_input_twice_gives_same_conclusion(auth_client, drop_dir, db_path):
    """同一份上报跑两遍：页面结论一致，且不会重复入库。"""
    deliver(drop_dir, board_report(flash_encryption=True, secure_boot=False, anti_rollback=None))

    first = auth_client.get("/devices").get_data(as_text=True)
    second = auth_client.get("/devices").get_data(as_text=True)

    assert state_marker(first, "Flash 加密") == state_marker(second, "Flash 加密")
    assert state_marker(first, "Secure Boot") == state_marker(second, "Secure Boot")
    assert state_marker(first, "抗回滚") == state_marker(second, "抗回滚")
    # 幂等：第二遍不该再插一条记录
    assert device_report_count(db_path) == 1


def test_ledger_is_written_for_ingested_report(auth_client, drop_dir):
    """接入过的内容要记账，避免每次刷新都重复入库。"""
    deliver(drop_dir, board_report())

    auth_client.get("/devices")
    ledger = drop_dir / ".ingested.json"
    assert ledger.exists()
    entries = json.loads(ledger.read_text(encoding="utf-8"))["entries"]
    assert len(entries) == 1
    assert next(iter(entries.values()))["status"] == "accepted"


def test_same_content_renamed_is_not_reingested(auth_client, drop_dir, db_path):
    """内容相同、文件名不同 → 仍是同一份，不重复入库。"""
    deliver(drop_dir, board_report(), name="board-01.json")
    auth_client.get("/devices")

    deliver(drop_dir, board_report(), name="board-01-copy.json")
    auth_client.get("/devices")

    assert device_report_count(db_path) == 1


# =============================================================================
# 投递目录解析
# =============================================================================


def test_report_dir_prefers_env_var(tmp_path, monkeypatch):
    """环境变量优先于配置项。"""
    monkeypatch.setenv(REPORT_DIR_ENV, str(tmp_path / "from-env"))

    class _Cfg:
        device_report_dir = str(tmp_path / "from-config")

    assert report_dir(_Cfg()) == str(tmp_path / "from-env")


def test_report_dir_falls_back_to_config(tmp_path, monkeypatch):
    """没有环境变量时用配置项。"""
    monkeypatch.delenv(REPORT_DIR_ENV, raising=False)

    class _Cfg:
        device_report_dir = str(tmp_path / "from-config")

    assert report_dir(_Cfg()) == str(tmp_path / "from-config")


def test_report_dir_default(monkeypatch):
    """都没有时用默认目录。"""
    monkeypatch.delenv(REPORT_DIR_ENV, raising=False)
    assert report_dir(None) == DEFAULT_REPORT_DIR
