"""nmap 可用性探测与扫描模式可行性判定。

现状问题
--------
本机未安装 nmap 时，``NmapAdapter.scan()`` 抛 ``FileNotFoundError`` →
``ScanResult.status = failed``，错误文案只有「Nmap 未安装或路径错误: nmap」。
用户看到的是一个**失败**，但不知道**该做什么**：是去装 nmap，还是换个不依赖
nmap 的扫描模式。

本模块提供
----------
- ``probe_nmap()``：探测 nmap 是否可用（纯函数式，可 mock）；
- ``evaluate_scan_mode()``：把「nmap 可用性 + 用户选的扫描模式」合成一个
  **可执行的判定**（能跑 / 不能跑 + 为什么 + 该做什么）。

红线
----
本模块**只做判定与提示**，不碰任何合规闸门，也**绝不**把 ``failed`` 改成
``success`` —— 没装 nmap 就是没装，扫描该失败还是失败；我们做的是让失败
**可操作**，而不是把它藏起来。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any

# 依赖 nmap 的扫描类型（与 core.run_asset_scan 一致）
NMAP_SCAN_TYPES: tuple[str, ...] = ("port_scan", "service_detect")

# 不依赖 nmap 的扫描类型（与 core.run_vuln_scan 一致）
NMAP_FREE_SCAN_TYPES: tuple[str, ...] = ("web_vuln", "weak_password", "component_check")

# 界面上的三种扫描模式 → 实际扫描类型
SCAN_MODE_SCAN_TYPES: dict[str, tuple[str, ...]] = {
    "full": ("port_scan", "service_detect", "web_vuln", "weak_password", "component_check"),
    "asset": ("port_scan", "service_detect"),
    "vuln": ("web_vuln", "weak_password", "component_check"),
}


@dataclass(frozen=True)
class NmapAvailability:
    """nmap 可用性探测结果。"""

    available: bool
    reason: str = ""
    version: str = ""
    nmap_scan_types: tuple[str, ...] = NMAP_SCAN_TYPES
    quick_scan_types: tuple[str, ...] = NMAP_FREE_SCAN_TYPES

    @property
    def quick_mode_available(self) -> bool:
        """是否存在**不依赖 nmap** 的扫描模式（永远有，但显式暴露出来便于断言）。"""
        return bool(self.quick_scan_types)


@dataclass(frozen=True)
class ScanModeDecision:
    """某个扫描模式在当前环境下的可执行性判定。"""

    allowed: bool
    reason: str = ""
    hint_key: str = ""
    hint_params: dict[str, Any] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return not self.allowed


def probe_nmap(nmap_path: str = "nmap") -> NmapAvailability:
    """探测 nmap 是否可用。

    Args:
        nmap_path: nmap 可执行文件路径或 PATH 中的名字。

    Returns:
        ``NmapAvailability``；不可用时 ``reason`` 说明原因（机器可读短语）。
    """
    resolved: str | None = None
    if os.path.isabs(nmap_path):
        if os.path.exists(nmap_path):
            resolved = nmap_path
    else:
        resolved = shutil.which(nmap_path)

    if not resolved:
        return NmapAvailability(available=False, reason=f"nmap_not_found: {nmap_path}")

    try:
        completed = subprocess.run(
            [resolved, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return NmapAvailability(available=False, reason=f"nmap_not_executable: {exc}")

    if completed.returncode != 0:
        return NmapAvailability(
            available=False,
            reason=f"nmap_version_failed: rc={completed.returncode}",
        )

    version = ""
    if completed.stdout:
        first_line = completed.stdout.strip().splitlines()
        if first_line:
            version = first_line[0].strip()
    return NmapAvailability(available=True, reason="", version=version)


def mode_requires_nmap(mode: str) -> bool:
    """该扫描模式是否依赖 nmap。

    Args:
        mode: ``"full"`` / ``"asset"`` / ``"vuln"``。

    Returns:
        True 表示该模式需要 nmap。
    """
    types = SCAN_MODE_SCAN_TYPES.get(mode, ())
    return any(scan_type in NMAP_SCAN_TYPES for scan_type in types)


def evaluate_scan_mode(mode: str, availability: NmapAvailability) -> ScanModeDecision:
    """判定「扫描模式 + nmap 可用性」→ 能不能跑 + 该做什么。

    三条分支：

    1. nmap 可用 → 允许，提示「nmap 可用：<version>」；
    2. nmap 不可用 + 模式依赖 nmap → **不允许**，提示去装 nmap
       （并给出不依赖 nmap 的备选模式）；
    3. nmap 不可用 + 模式不依赖 nmap → 允许，提示「该模式不依赖 nmap，可直接跑」。

    Args:
        mode: 扫描模式。
        availability: ``probe_nmap()`` 的结果。

    Returns:
        ``ScanModeDecision``。
    """
    quick_types = "、".join(availability.quick_scan_types)

    if availability.available:
        return ScanModeDecision(
            allowed=True,
            reason="",
            hint_key="app.scan.nmap_available",
            hint_params={"version": availability.version},
        )

    if mode_requires_nmap(mode):
        return ScanModeDecision(
            allowed=False,
            reason=availability.reason,
            hint_key="app.scan.nmap_required",
            hint_params={
                "reason": availability.reason,
                "quick_types": quick_types,
            },
        )

    return ScanModeDecision(
        allowed=True,
        reason=availability.reason,
        hint_key="app.scan.mode_without_nmap",
        hint_params={"quick_types": quick_types},
    )
