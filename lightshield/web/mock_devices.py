"""设备自查模块 —— **前端 mock 数据**。

TODO: 后端接入后替换
=====================
后端尚未提供板端安全基线接口（`routes.py` 里没有 `device_*` 路由），
本轮按派单只做前端，设备数据先用这份 mock 渲染。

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

三态语义（**绝不把 null 渲染成 ✓**）：

    True  → ✓  已达标
    False → ✗  未达标
    None  → —  不适用 / 该项不适用此型号

mock 刻意覆盖了全部三种取值：
    flash_encryption=False → ✗
    secure_boot=False      → ✗
    jtag_disabled=True     → ✓
    nvs_encryption=True    → ✓
    partition_ok=True      → ✓
    anti_rollback=None     → —
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# 安全基线检查项：key 必须与接口约定的 security 字段同名
# ---------------------------------------------------------------------------
SECURITY_CHECKS: tuple[tuple[str, str], ...] = (
    ("flash_encryption", "Flash 加密"),
    ("secure_boot", "Secure Boot"),
    ("jtag_disabled", "JTAG 禁用"),
    ("nvs_encryption", "NVS 加密"),
    ("partition_ok", "分区表合规"),
    ("anti_rollback", "抗回滚"),
)

# 不达标的说明文案（键为 security 字段名）
SECURITY_NOTES: dict[str, str] = {
    "flash_encryption": "未启用时可直接物理 dump 固件",
    "secure_boot": "未启用时可刷入伪造固件",
}


def mock_device_payload() -> dict[str, Any]:
    """返回设备自查 mock 负载。

    TODO: 后端接入后替换为真实接口调用。

    Returns:
        符合《附：与板端自查模块的接口约定》的 dict。
    """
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


def mock_device_rows() -> list[dict[str, Any]]:
    """把 mock 负载摊平成表格行（三态已解析）。

    TODO: 后端接入后替换。

    Returns:
        每行含 ``key`` / ``label`` / ``state``（``pass``/``fail``/``na``）/
        ``note``。
    """
    security = mock_device_payload()["device"]["security"]
    rows: list[dict[str, Any]] = []
    for key, label in SECURITY_CHECKS:
        raw = security.get(key)
        if raw is True:
            state = "pass"
        elif raw is False:
            state = "fail"
        else:
            state = "na"
        rows.append(
            {
                "key": key,
                "label": label,
                "state": state,
                "note": "" if state != "fail" else SECURITY_NOTES.get(key, ""),
            }
        )
    return rows


def mock_device_summary() -> dict[str, Any]:
    """汇总 mock 设备的未达标项数量与资源水位。

    TODO: 后端接入后替换。

    Returns:
        ``failing``（未达标项数）/ ``na``（不适用项数）/ ``total``（检查项总数）。
    """
    rows = mock_device_rows()
    return {
        "failing": sum(1 for row in rows if row["state"] == "fail"),
        "na": sum(1 for row in rows if row["state"] == "na"),
        "total": len(rows),
    }
