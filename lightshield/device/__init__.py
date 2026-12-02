"""板端设备自查上报的接入层。

本轮只实现「给定 JSON 字符串 → ScanResult → 入库 → 页面可见」的纯函数链路，
**不实现网络接收**（板端 TCP 通道接 PC Console:9000，那是另一轮的事）。
"""

from lightshield.device.ingest import (
    DEVICE_ENVELOPE_KEY,
    NMAP_FREE_SCAN_TYPES,
    SECURITY_CHECKS,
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

__all__ = [
    "DEVICE_ENVELOPE_KEY",
    "NMAP_FREE_SCAN_TYPES",
    "SECURITY_CHECKS",
    "STATE_FAIL",
    "STATE_NA",
    "STATE_PASS",
    "DevicePayloadError",
    "device_from_scan_record",
    "device_to_scan_result",
    "ingest_device_report",
    "latest_device_report",
    "parse_device_payload",
    "security_rows",
    "security_state",
    "security_states",
]
