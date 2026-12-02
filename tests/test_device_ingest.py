"""设备自查 ingestion 的单测。

契约（设计文档《附：与板端自查模块的接口约定》）：

* 板端上报 JSON → ``ScanResult`` → ``repository`` → 页面可见；
* ``null`` 必须在**映射层就保留为 None**，一路传到模板仍然是 ``na``
  （不适用），**绝不能**被吞成 ``True``（pass）或 ``False``（fail）。
"""

from __future__ import annotations

import json

import pytest

from lightshield.device.ingest import (
    STATE_FAIL,
    STATE_NA,
    STATE_PASS,
    DevicePayloadError,
    device_from_scan_record,
    device_to_scan_result,
    ingest_device_report,
    latest_device_report,
    parse_device_payload,
    security_rows,
    security_state,
    security_states,
)
from lightshield.repository.sqlite_repo import SqliteRepository
from lightshield.web.mock_devices import mock_device_payload, mock_device_report_json


@pytest.fixture
def repo(tmp_path):
    """真实的 SQLite 仓库（临时文件），走完整入库路径。"""
    return SqliteRepository(str(tmp_path / "device-test.db"))


# =============================================================================
# 三态映射
# =============================================================================


def test_security_state_true_is_pass():
    """True 必须映射为 pass（已达标）。"""
    assert security_state(True) == STATE_PASS


def test_security_state_false_is_fail():
    """False 必须映射为 fail（未达标）。"""
    assert security_state(False) == STATE_FAIL


def test_security_state_none_is_na():
    """把 null 映射为 na（不适用），绝不是 pass。"""
    assert security_state(None) == STATE_NA


def test_security_state_missing_is_na():
    """缺失项按 na 处理，不按 pass 处理。"""
    assert security_state(object()) == STATE_NA


def test_security_states_keeps_none_as_na():
    """映射层保留 None：不能变成 True/False。"""
    states = security_states({"flash_encryption": True, "secure_boot": False, "anti_rollback": None})
    assert states["flash_encryption"] == STATE_PASS
    assert states["secure_boot"] == STATE_FAIL
    assert states["anti_rollback"] == STATE_NA
    assert states["jtag_disabled"] == STATE_NA  # 缺失项也是 na


def test_security_rows_exposes_na_for_null():
    """模板行数据里，null 项的 state 必须是 na。"""
    rows = security_rows(mock_device_payload()["device"]["security"])
    by_key = {row["key"]: row for row in rows}
    assert by_key["anti_rollback"]["state"] == STATE_NA
    assert by_key["flash_encryption"]["state"] == STATE_FAIL
    assert by_key["jtag_disabled"]["state"] == STATE_PASS


# =============================================================================
# 解析与校验
# =============================================================================


def test_parse_device_payload_accepts_valid_report():
    """合法的板端上报应被解析成 device 字典。"""
    device = parse_device_payload(mock_device_report_json())
    assert device["model"] == "ESP32-S3-WROOM-1-N16R8"
    assert device["security"]["anti_rollback"] is None


def test_parse_device_payload_rejects_invalid_json():
    """非法 JSON 必须抛 DevicePayloadError。"""
    with pytest.raises(DevicePayloadError):
        parse_device_payload("{not json")


def test_parse_device_payload_requires_device_section():
    """缺 device 段必须抛 DevicePayloadError。"""
    with pytest.raises(DevicePayloadError):
        parse_device_payload(json.dumps({"nope": {}}))


def test_parse_device_payload_rejects_non_object_device():
    """当 device 段不是对象时必须抛 DevicePayloadError。"""
    with pytest.raises(DevicePayloadError):
        parse_device_payload(json.dumps({"device": "not-an-object"}))


# =============================================================================
# 映射到 ScanResult
# =============================================================================


def test_device_to_scan_result_uses_existing_schema():
    """映射到既有 ScanResult，不另造 schema。"""
    device = parse_device_payload(mock_device_report_json())
    result = device_to_scan_result(device)

    assert result.target == "device:ESP32-S3-WROOM-1-N16R8"
    assert result.findings == []
    assert result.error is None
    # os_info 存的是原始信封 {"device": {...}}
    envelope = json.loads(result.os_info)
    assert "device" in envelope
    assert envelope["device"]["security"]["anti_rollback"] is None


def test_device_to_scan_result_keeps_null_in_os_info():
    """映射到 os_info 时 null 仍然是 null。"""
    device = parse_device_payload(mock_device_report_json())
    result = device_to_scan_result(device)
    envelope = json.loads(result.os_info)
    assert envelope["device"]["security"]["anti_rollback"] is None
    assert "anti_rollback" in envelope["device"]["security"]


def test_to_dict_is_reused_for_persistence():
    """入库用的就是既有 to_dict()（契约要求复用，不另造 schema）。"""
    device = parse_device_payload(mock_device_report_json())
    payload = device_to_scan_result(device).to_dict()
    for key in ("status", "target", "ports", "services", "os_info", "findings", "error"):
        assert key in payload


# =============================================================================
# 入库 → 读回
# =============================================================================


def test_ingest_device_report_persists_to_repository(repo):
    """上报必须真的写进仓库并能读回。"""
    scan_id, result = ingest_device_report(mock_device_report_json(), repo)

    assert scan_id.startswith("LS-")
    record = repo.get(scan_id)
    assert record is not None
    assert record["target"] == "device:ESP32-S3-WROOM-1-N16R8"
    assert result.os_info


def test_ingest_then_read_back_preserves_null(repo):
    """端到端：入库 → 读回 → null 仍然是 null（→ na）。"""
    scan_id, _ = ingest_device_report(mock_device_report_json(), repo)
    record = repo.get(scan_id)

    device = device_from_scan_record(record)
    assert device is not None
    assert device["security"]["anti_rollback"] is None

    states = security_states(device["security"])
    assert states["anti_rollback"] == STATE_NA


def test_device_from_scan_record_ignores_normal_scan(repo):
    """普通扫描记录不能被误认成设备上报。"""
    from lightshield.adapters.base import ScanResult
    from lightshield.utils.constants import ScanStatus

    normal = ScanResult(
        status=ScanStatus.COMPLETED,
        target="127.0.0.1",
        ports=[],
        services=[],
        os_info="Ubuntu 22.04",
        findings=[],
    )
    scan_id = repo.save(normal.to_dict())
    assert device_from_scan_record(repo.get(scan_id)) is None


def test_latest_device_report_finds_the_report(repo):
    """最近一条设备上报应能被找到。"""
    scan_id, _ = ingest_device_report(mock_device_report_json(), repo)
    found = latest_device_report(repo)
    assert found is not None
    assert found[0] == scan_id
    assert found[1]["model"] == "ESP32-S3-WROOM-1-N16R8"


def test_latest_device_report_returns_none_when_empty(repo):
    """仓库为空时返回 None。"""
    assert latest_device_report(repo) is None


# =============================================================================
# 页面层：真实数据优先，三态仍是 na
# =============================================================================


@pytest.fixture
def app(tmp_path):
    """指向临时 DB 的 Flask 应用（不碰真实 data/）。"""
    from lightshield.config import LightShieldConfig
    from lightshield.web.app import create_app

    config = LightShieldConfig()
    config.jwt_secret = "test-secret-key-for-device-page"
    config.db_url = str(tmp_path / "device-page.db")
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


def test_devices_page_prefers_real_report_over_mock(auth_client, tmp_path, monkeypatch):
    """仓库里有真实上报时，页面用真实数据（而不是示例数据）。"""
    from lightshield.web import pages as pages_module

    real_repo = SqliteRepository(str(tmp_path / "real.db"))
    ingest_device_report(mock_device_report_json(), real_repo)
    monkeypatch.setattr(pages_module, "get_repository", lambda *a, **k: real_repo)

    body = auth_client.get("/devices").get_data(as_text=True)
    assert "ESP32-S3-WROOM-1-N16R8" in body
    # 示例数据与真实数据的模型名相同，用来源标记区分
    assert "source_real" in body or "板端上报" in body


def test_devices_page_renders_na_for_null_check(auth_client, tmp_path, monkeypatch):
    """对于 null 项要渲染为「—」（不适用），不能渲染成 ✓。"""
    from lightshield.web import pages as pages_module

    real_repo = SqliteRepository(str(tmp_path / "real2.db"))
    ingest_device_report(mock_device_report_json(), real_repo)
    monkeypatch.setattr(pages_module, "get_repository", lambda *a, **k: real_repo)

    response = auth_client.get("/devices")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    # 「抗回滚」是 null 项 —— 页面必须显示「—」
    assert "抗回滚" in body
    assert "—" in body
