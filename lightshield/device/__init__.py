"""板端设备自查上报的接入层。

分两层：

* :mod:`lightshield.device.ingest` —— **纯映射层**：JSON 字符串 → ScanResult → 仓库。
  不碰网络、不碰文件系统，便于单测。
* :mod:`lightshield.device.service` —— **接入层**：把板端 JSON 送进映射层，
  并提供投递目录的批量拉取（幂等）。

**网络接收不在本模块**：板端 TCP 通道（PC Console:9000，VVOS 帧格式）由
RoboMind-Console 负责，与这里的 JSON 信封不是同一套协议。传输层接上后，
只需把收到的字符串喂给 ``submit_device_report()``。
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
from lightshield.device.service import (
    DEFAULT_REPORT_DIR,
    REPORT_DIR_ENV,
    DeviceSubmission,
    ingest_report_files,
    report_dir,
    submit_device_report,
)

__all__ = [
    "DEFAULT_REPORT_DIR",
    "DEVICE_ENVELOPE_KEY",
    "NMAP_FREE_SCAN_TYPES",
    "REPORT_DIR_ENV",
    "SECURITY_CHECKS",
    "STATE_FAIL",
    "STATE_NA",
    "STATE_PASS",
    "DevicePayloadError",
    "DeviceSubmission",
    "device_from_scan_record",
    "device_to_scan_result",
    "ingest_device_report",
    "ingest_report_files",
    "latest_device_report",
    "parse_device_payload",
    "report_dir",
    "security_rows",
    "security_state",
    "security_states",
    "submit_device_report",
]
