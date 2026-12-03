"""设备自查的**示例数据**（mock）。

数据来源说明
------------
本文件只是**板端尚未接入时的示例数据**。真实链路已经打通：
板端上报 JSON → ``lightshield.device.service.submit_device_report()`` → ScanResult
→ repository → ``/devices`` 页可见。

因此：``/devices`` 页**优先读仓库里的真实上报**，读不到才回落到这里的示例数据。
三态映射（true→pass / false→fail / null→na）**不在本文件实现**，
统一由 ``lightshield.device.ingest`` 提供 —— 示例数据与真实数据走同一条判定逻辑，
不会出现"示例能显示、真数据显示错"的分裂。

字段严格对齐设计文档《附：与板端自查模块的接口约定》：

    {
      "device": {
        "model": "ESP32-S3-WROOM-1-N16R8",
        "idf_version": "v6.0.1",
        "fw_version": "0.9.2",
        "security": {
          "flash_encryption": false,
          "secure_boot": false,
          "jtag_disabled": true,
          "nvs_encryption": true,
          "partition_ok": true,
          "anti_rollback": null
        },
        "resources": {
          "flash_used": 3642352,
          "flash_slot": 4194304,
          "heap_free": 46152,
          "psram_free": 8126464
        }
      }
    }
"""

# 示例数据：可被真实数据替换
# 板端上报一旦入库（lightshield.device.service），/devices 页自动优先显示真实数据，
# 本文件的示例只在仓库里还没有任何上报时兜底。

from __future__ import annotations

import json
from typing import Any

from lightshield.device.ingest import (
    SECURITY_CHECKS,
    STATE_FAIL,
    STATE_NA,
    STATE_PASS,
    security_rows,
)


def mock_device_payload() -> dict[str, Any]:
    """返回设备自查示例负载（结构与板端上报完全一致）。"""
    return {
        "device": {
            "model": "ESP32-S3-WROOM-1-N16R8",
            "idf_version": "v6.0.1",
            "fw_version": "0.9.2",
            "security": {
                "flash_encryption": False,
                "secure_boot": False,
                "jtag_disabled": True,
                "nvs_encryption": True,
                "partition_ok": True,
                "anti_rollback": None,
            },
            "resources": {
                "flash_used": 3642352,
                "flash_slot": 4194304,
                "heap_free": 46152,
                "psram_free": 8126464,
            },
        }
    }


def mock_device_report_json() -> str:
    """返回示例上报的 **JSON 字符串**（板端实际送上来的形态）。

    走这条路径可以复用真实 ingestion 链路：``ingest_device_report(json_str, repo)``。
    """
    return json.dumps(mock_device_payload(), ensure_ascii=False)


def mock_device_rows() -> list[dict[str, Any]]:
    """示例数据的检查项行（三态判定复用 ingest 模块）。"""
    return security_rows(mock_device_payload()["device"]["security"])


def mock_device_summary() -> dict[str, Any]:
    """示例数据的汇总（未达标数 / 不适用数 / 检查项总数）。"""
    rows = mock_device_rows()
    return {
        "failing": sum(1 for row in rows if row["state"] == STATE_FAIL),
        "na": sum(1 for row in rows if row["state"] == STATE_NA),
        "total": len(rows),
    }


__all__ = [
    "SECURITY_CHECKS",
    "STATE_FAIL",
    "STATE_NA",
    "STATE_PASS",
    "mock_device_payload",
    "mock_device_report_json",
    "mock_device_rows",
    "mock_device_summary",
]
