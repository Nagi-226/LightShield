"""板端自查上报 → ScanResult → repository 的纯函数链路。

契约（docs/ui-design-2026-12-02.md 末尾「与板端自查模块的接口约定」）::

    {"device": {
        "model": "ESP32-S3-WROOM-1-N16R8",
        "idf_version": "v6.0.1",
        "fw_version": "0.9.2",
        "security": {
            "flash_encryption": true, "secure_boot": false, "jtag_disabled": true,
            "nvs_encryption": true, "partition_ok": true, "anti_rollback": null
        },
        "resources": {
            "flash_used": 3642352, "flash_slot": 4194304,
            "heap_free": 46152, "psram_free": 8126464
        }
    }}

设计要点
--------
1. **不另造 schema**：device 子树以 JSON 放进既有 ``ScanResult.os_info``，
   经 ``to_dict()`` → ``repository.save()`` 原样入库、``load_scan()`` 原样重建
   （设计文档明确允许「新增字段走 os_info 或独立 device 子树」）。
   为了能从普通扫描记录里**无歧义**地认出设备上报，``os_info`` 存的是
   **原始信封** ``{"device": {...}}``，识别时只看有没有 device 段。
2. **三态规则**：``True`` → pass，``False`` → fail，**``None`` → na（不适用）**。
   ``None`` 绝不能变成 pass —— 「该型号不支持这项」与「这项已达标」是两回事。
   ``None`` 在映射层保留为 ``None``，一路传到模板仍是 ``na``。
3. 本模块**不碰网络**：只做「JSON 字符串 → 领域对象 → 仓库」的纯函数，
   便于单测，也便于将来由 TCP 接收层直接调用。
"""

from __future__ import annotations

import json
from typing import Any

from lightshield.adapters.base import ScanResult
from lightshield.utils.constants import ScanStatus

# 设备上报信封的键：os_info 里存的是 {"device": {...}}，据此识别设备上报
DEVICE_ENVELOPE_KEY = "device"

# 安全基线检查项：键与接口约定的 security 字段同名，顺序即展示顺序
SECURITY_CHECKS: tuple[tuple[str, str], ...] = (
    ("flash_encryption", "Flash 加密"),
    ("secure_boot", "Secure Boot"),
    ("jtag_disabled", "JTAG 禁用"),
    ("nvs_encryption", "NVS 加密"),
    ("partition_ok", "分区表合规"),
    ("anti_rollback", "抗回滚"),
)

# 三态取值
STATE_PASS = "pass"
STATE_FAIL = "fail"
STATE_NA = "na"

# 不依赖 nmap 的扫描类型（与 core.run_vuln_scan 保持一致）
NMAP_FREE_SCAN_TYPES: tuple[str, ...] = ("web_vuln", "weak_password", "component_check")

# 依赖 nmap 的扫描类型（与 core.run_asset_scan 保持一致）
NMAP_SCAN_TYPES: tuple[str, ...] = ("port_scan", "service_detect")

# 未达标时的补充说明
SECURITY_FAIL_NOTES: dict[str, str] = {
    "flash_encryption": "未启用时可直接物理 dump 固件",
    "secure_boot": "未启用时可刷入伪造固件",
}


class DevicePayloadError(ValueError):
    """板端上报 JSON 不符合接口约定。"""


def security_state(value: Any) -> str:
    """单值 → 三态。

    Args:
        value: 上报里的原始值（``True`` / ``False`` / ``None`` / 缺失）。

    Returns:
        ``"pass"`` / ``"fail"`` / ``"na"``。

    Note:
        ``None``（不适用 / 该型号不支持）**必须**映射为 ``na``，
        绝不能映射成 ``pass``。
    """
    if value is True:
        return STATE_PASS
    if value is False:
        return STATE_FAIL
    return STATE_NA


def security_states(security: dict | None) -> dict[str, str]:
    """把 security 字典映射成 ``{check_key: state}``（缺失项按 na 处理）。"""
    security = security if isinstance(security, dict) else {}
    return {key: security_state(security.get(key)) for key, _ in SECURITY_CHECKS}


def security_rows(security: dict | None) -> list[dict[str, Any]]:
    """给模板用的检查项行数据。

    Args:
        security: 设备上报里的 security 段。

    Returns:
        每行含 ``key`` / ``label`` / ``state`` / ``note``；
        ``state`` 为 ``pass`` / ``fail`` / ``na``。
    """
    states = security_states(security)
    rows: list[dict[str, Any]] = []
    for key, label in SECURITY_CHECKS:
        state = states[key]
        rows.append(
            {
                "key": key,
                "label": label,
                "state": state,
                "note": SECURITY_FAIL_NOTES.get(key, "") if state == STATE_FAIL else "",
            }
        )
    return rows


def parse_device_payload(raw: str) -> dict[str, Any]:
    """解析板端上报 JSON 字符串 → device 字典。

    Args:
        raw: 板端上报的 JSON 字符串。

    Returns:
        device 字典。

    Raises:
        DevicePayloadError: 不是合法 JSON、缺 device 段、或 device 段不是对象。
    """
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise DevicePayloadError(f"板端上报不是合法 JSON: {exc}") from exc
    if not isinstance(payload, dict) or DEVICE_ENVELOPE_KEY not in payload:
        raise DevicePayloadError("板端上报缺少 device 段")
    device = payload[DEVICE_ENVELOPE_KEY]
    if not isinstance(device, dict):
        raise DevicePayloadError("device 段必须是对象")
    return device


def device_to_scan_result(device: dict[str, Any], *, target: str | None = None) -> ScanResult:
    """把 device 字典映射成既有 ``ScanResult``（不另造 schema）。

    Args:
        device: 设备上报的 device 字典。
        target: 覆盖默认 target（默认 ``device:<model>``）。

    Returns:
        填好 ``os_info`` 的 ``ScanResult``；``os_info`` 存的是原始信封
        ``{"device": {...}}`` 的 JSON 字符串。
    """
    model = str(device.get("model") or "unknown")
    envelope = json.dumps({DEVICE_ENVELOPE_KEY: device}, ensure_ascii=False, sort_keys=True)
    return ScanResult(
        status=ScanStatus.COMPLETED,
        target=target or f"device:{model}",
        ports=[],
        services=[],
        os_info=envelope,
        findings=[],
        raw_output=None,
        error=None,
        duration_seconds=0.0,
    )


def ingest_device_report(
    raw: str,
    repo: Any,
    *,
    target: str | None = None,
) -> tuple[str, ScanResult]:
    """完整链路：板端上报 JSON 字符串 → ScanResult → 入库。

    Args:
        raw: 板端上报 JSON 字符串。
        repo: ``ScanRepository`` 实例（``save(result: dict) -> str``）。
        target: 可选的 target 覆盖。

    Returns:
        ``(scan_id, result)``。

    Raises:
        DevicePayloadError: 上报格式不合法。
    """
    device = parse_device_payload(raw)
    result = device_to_scan_result(device, target=target)
    scan_id = repo.save(result.to_dict())
    return scan_id, result


def device_from_scan_record(record: dict[str, Any] | None) -> dict[str, Any] | None:
    """从仓库记录里还原 device 字典；不是设备上报则返回 ``None``。

    Args:
        record: ``repository.get(scan_id)`` 的返回。

    Returns:
        device 字典，或 ``None``（普通扫描 / 记录不存在 / 解析失败）。
    """
    if not isinstance(record, dict):
        return None
    raw = record.get("raw_result")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = None
    if not isinstance(raw, dict):
        raw = {}
    os_info = raw.get("os_info") or record.get("os_info")
    if not isinstance(os_info, str) or not os_info.strip():
        return None
    try:
        envelope = json.loads(os_info)
    except json.JSONDecodeError:
        return None
    if not isinstance(envelope, dict):
        return None
    device = envelope.get(DEVICE_ENVELOPE_KEY)
    return device if isinstance(device, dict) else None


def latest_device_report(repo: Any, *, limit: int = 20) -> tuple[str, dict[str, Any]] | None:
    """从仓库里找最近一条设备上报。

    Args:
        repo: ``ScanRepository`` 实例。
        limit: 回看多少条扫描记录。

    Returns:
        ``(scan_id, device 字典)``；没有则 ``None``。
    """
    for item in repo.list_recent(limit=limit) or []:
        if not isinstance(item, dict):
            continue
        scan_id = item.get("scan_id")
        if not scan_id:
            continue
        device = device_from_scan_record(repo.get(scan_id))
        if device is not None:
            return str(scan_id), device
    return None
