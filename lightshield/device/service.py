"""板端自查上报的 PC 侧接入层（L4 端到端链路）。

链路全景
--------
::

    板端 JSON 字符串
        → submit_device_report()    校验 → 映射 → 入库（transport 无关）
        → repository                复用既有 ScanResult / scans 表，不另造 schema
        → /devices 页读取仓库        三态渲染（pass / fail / na）

    投递目录（板端或桥接进程把 JSON 落盘）
        → ingest_report_files()     批量接入，按内容 sha256 幂等去重
        → 同上

边界
----
1. **本模块不做网络接收**：板端 TCP 通道（PC Console:9000，VVOS 帧格式）由
   RoboMind-Console 负责，与本模块的 JSON 信封不是同一套协议。将来接上传输层时，
   只要把收到的字符串喂给 :func:`submit_device_report`，其余链路一行都不用改。
2. **本模块不改既有 schema**：仍然走 ``ScanResult.to_dict()`` + ``repository.save()``，
   设备子树放在 ``os_info`` 的 ``{"device": {...}}`` 信封里。
3. **三态绝不失真**：``true→pass`` / ``false→fail`` / ``null→na``。
   ``null`` 不会被吞成 ``pass`` ——「该型号不支持这项」与「这项已达标」是两回事。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from lightshield.device.ingest import (
    STATE_FAIL,
    STATE_NA,
    DevicePayloadError,
    ingest_device_report,
    parse_device_payload,
    security_rows,
)

# 投递目录的环境变量名（运维可覆盖，优先级最高）
REPORT_DIR_ENV = "LS_DEVICE_REPORT_DIR"

# 默认投递目录（相对当前工作目录）
DEFAULT_REPORT_DIR = os.path.join("data", "device_reports")

# 接入记账文件名：记录哪些内容已经入过库，避免重复投递造成重复记录
LEDGER_NAME = ".ingested.json"

# 记账文件格式版本
LEDGER_VERSION = 1


@dataclass(frozen=True)
class DeviceSubmission:
    """一次板端上报接入的结果。

    Attributes:
        scan_id: 入库后的扫描 ID（``repository.save()`` 返回值）。
        device: 板端上报里的 device 字典（原样保留，``null`` 仍是 ``None``）。
        states: ``{检查项: 状态}``，状态取值为 ``pass`` / ``fail`` / ``na``。
        rows: 给模板用的检查项行数据（``state`` 同样是三态字符串）。
        summary: 汇总计数（``failing`` 未达标数 / ``na`` 不适用数 / ``total`` 检查项总数）。
    """

    scan_id: str
    device: dict[str, Any]
    states: dict[str, str] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)


def report_dir(config: Any = None) -> str:
    """解析板端上报的投递目录。

    优先级：环境变量 ``LS_DEVICE_REPORT_DIR`` > 配置项 ``device_report_dir`` > 默认目录。

    Args:
        config: 可选的配置对象（取 ``device_report_dir`` 属性）。

    Returns:
        投递目录路径。
    """
    env_value = os.environ.get(REPORT_DIR_ENV, "").strip()
    if env_value:
        return env_value
    config_value = getattr(config, "device_report_dir", "") if config is not None else ""
    if isinstance(config_value, str) and config_value.strip():
        return config_value.strip()
    return DEFAULT_REPORT_DIR


def submit_device_report(raw: str, *, repo: Any, target: str | None = None) -> DeviceSubmission:
    """接入一份板端上报：校验 → 映射 → 入库 → 返回统一结果。

    这是 **transport 无关** 的接入点：TCP / HTTP / 文件轮询拿到 JSON 字符串后都调它，
    下游（仓库、页面）不需要知道数据是怎么来的。

    Args:
        raw: 板端上报的 JSON 字符串。
        repo: ``ScanRepository`` 实例（``save(result: dict) -> str``）。
        target: 可选的 target 覆盖（默认 ``device:<model>``）。

    Returns:
        :class:`DeviceSubmission`：入库 ID + device 原文 + 三态 + 汇总。

    Raises:
        DevicePayloadError: 上报格式不合法（不是 JSON、缺 device 段等）。
    """
    device = parse_device_payload(raw)
    scan_id, _result = ingest_device_report(raw, repo, target=target)
    rows = security_rows(device.get("security"))
    states = {str(row["key"]): str(row["state"]) for row in rows}
    summary = {
        "failing": sum(1 for row in rows if row["state"] == STATE_FAIL),
        "na": sum(1 for row in rows if row["state"] == STATE_NA),
        "total": len(rows),
    }
    return DeviceSubmission(
        scan_id=scan_id,
        device=device,
        states=states,
        rows=rows,
        summary=summary,
    )


def ingest_report_files(repo: Any, directory: str | None = None, *, limit: int = 50) -> list[DeviceSubmission]:
    """把投递目录里的板端上报 JSON 逐份接入仓库。

    幂等：按**文件内容的 sha256** 记账，同一份内容重复投递不会重复入库；
    格式不合法的文件记为 ``rejected``，同样不会反复重试。

    Args:
        repo: ``ScanRepository`` 实例。
        directory: 投递目录；为 ``None`` 时按 :func:`report_dir` 解析。
        limit: 单次最多接入多少份上报。

    Returns:
        本次真正接入成功的上报列表（已接入过的不重复返回）。
    """
    target_dir = directory if directory is not None else report_dir()
    if not os.path.isdir(target_dir):
        return []

    entries = _read_ledger(target_dir)
    submissions: list[DeviceSubmission] = []
    changed = False

    names = sorted(name for name in os.listdir(target_dir) if name.endswith(".json") and not name.startswith("."))
    for name in names[:limit]:
        path = os.path.join(target_dir, name)
        try:
            with open(path, encoding="utf-8") as handle:
                raw = handle.read()
        except OSError:
            continue

        digest = _sha256(raw)
        if digest in entries:
            continue

        try:
            submission = submit_device_report(raw, repo=repo)
        except DevicePayloadError:
            entries[digest] = {"filename": name, "status": "rejected", "ingested_at": _now_iso()}
            changed = True
            continue

        entries[digest] = {
            "filename": name,
            "status": "accepted",
            "scan_id": submission.scan_id,
            "ingested_at": _now_iso(),
        }
        changed = True
        submissions.append(submission)

    if changed:
        with contextlib.suppress(OSError):
            _write_ledger(target_dir, entries)
    return submissions


def _sha256(raw: str) -> str:
    """算上报内容的 sha256（幂等去重的键）。"""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now_iso() -> str:
    """当前时间的 ISO8601 字符串。"""
    return datetime.now().isoformat()


def _read_ledger(directory: str) -> dict[str, dict[str, Any]]:
    """读取投递目录的接入记账；文件不存在或损坏时返回空表。"""
    path = os.path.join(directory, LEDGER_NAME)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    entries = data.get("entries") if isinstance(data, dict) else None
    return entries if isinstance(entries, dict) else {}


def _write_ledger(directory: str, entries: dict[str, dict[str, Any]]) -> None:
    """原子写回接入记账（先写临时文件再 replace，避免半截文件）。"""
    path = os.path.join(directory, LEDGER_NAME)
    tmp_path = f"{path}.tmp"
    payload = {"version": LEDGER_VERSION, "entries": entries}
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp_path, path)


__all__ = [
    "DEFAULT_REPORT_DIR",
    "LEDGER_NAME",
    "LEDGER_VERSION",
    "REPORT_DIR_ENV",
    "STATE_NA",
    "DeviceSubmission",
    "ingest_report_files",
    "report_dir",
    "submit_device_report",
]
