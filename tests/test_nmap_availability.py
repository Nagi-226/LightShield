"""nmap 可用性探测与降级提示的单测。

三条主线：

1. ``probe_nmap()`` 的三个分支：**可用 / 不可用（未安装）/ 存在但跑不起来**；
2. ``evaluate_scan_mode()`` 的三条分支：nmap 可用 → 放行；
   nmap 不可用 + 模式依赖 nmap → **拦下**并给可操作提示；
   nmap 不可用 + 模式不依赖 nmap → 放行并说明；
3. **不许把 failed 悄悄改成 success** —— 没装 nmap 时扫描仍然是 failed，
   本模块只负责让失败「可操作」。
"""

from __future__ import annotations

import subprocess
from unittest import mock

import pytest

from lightshield.scanners.nmap_availability import (
    NmapAvailability,
    evaluate_scan_mode,
    mode_requires_nmap,
    probe_nmap,
)

# =============================================================================
# probe_nmap：三个分支
# =============================================================================


def test_probe_reports_available_when_nmap_works():
    """分支 1：nmap 可用。"""
    completed = subprocess.CompletedProcess(args=["nmap", "--version"], returncode=0, stdout="Nmap 7.94\n", stderr="")
    with (
        mock.patch("lightshield.scanners.nmap_availability.shutil.which", return_value="/usr/bin/nmap"),
        mock.patch("lightshield.scanners.nmap_availability.subprocess.run", return_value=completed),
    ):
        availability = probe_nmap()

    assert availability.available is True
    assert availability.reason == ""
    assert "Nmap 7.94" in availability.version


def test_probe_reports_not_installed_when_which_finds_nothing():
    """分支 2：nmap 未安装。"""
    with mock.patch("lightshield.scanners.nmap_availability.shutil.which", return_value=None):
        availability = probe_nmap()

    assert availability.available is False
    assert "nmap_not_found" in availability.reason
    assert availability.version == ""


def test_probe_reports_not_executable_when_binary_broken():
    """分支 3：nmap 存在但跑不起来。"""
    with (
        mock.patch("lightshield.scanners.nmap_availability.shutil.which", return_value="/usr/bin/nmap"),
        mock.patch(
            "lightshield.scanners.nmap_availability.subprocess.run",
            side_effect=OSError("permission denied"),
        ),
    ):
        availability = probe_nmap()

    assert availability.available is False
    assert "nmap_not_executable" in availability.reason


def test_probe_reports_failure_when_version_command_fails():
    """当 nmap --version 返回非零 → 视为不可用。"""
    completed = subprocess.CompletedProcess(args=["nmap", "--version"], returncode=1, stdout="", stderr="")
    with (
        mock.patch("lightshield.scanners.nmap_availability.shutil.which", return_value="/usr/bin/nmap"),
        mock.patch("lightshield.scanners.nmap_availability.subprocess.run", return_value=completed),
    ):
        availability = probe_nmap()

    assert availability.available is False
    assert "nmap_version_failed" in availability.reason


# =============================================================================
# 模式与 nmap 的依赖关系
# =============================================================================


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("full", True), ("asset", True), ("vuln", False), ("unknown-mode", False)],
)
def test_mode_requires_nmap(mode, expected):
    """模式与 nmap 的依赖关系表。"""
    assert mode_requires_nmap(mode) is expected


# =============================================================================
# evaluate_scan_mode：三条分支
# =============================================================================


def test_evaluate_allows_when_nmap_available():
    """分支 1：nmap 可用 → 放行。"""
    availability = NmapAvailability(available=True, reason="", version="Nmap 7.94")
    decision = evaluate_scan_mode("full", availability)

    assert decision.allowed is True
    assert decision.blocked is False
    assert decision.hint_key == "app.scan.nmap_available"
    assert decision.hint_params["version"] == "Nmap 7.94"


def test_evaluate_blocks_nmap_dependent_mode_when_missing():
    """分支 2：nmap 不可用 + 模式依赖 nmap → 拦下。"""
    availability = NmapAvailability(available=False, reason="nmap_not_found: nmap")
    decision = evaluate_scan_mode("asset", availability)

    assert decision.allowed is False
    assert decision.blocked is True
    assert decision.hint_key == "app.scan.nmap_required"
    assert decision.reason == "nmap_not_found: nmap"


def test_evaluate_allows_nmap_free_mode_when_missing():
    """分支 3：nmap 未安装，但快速模式可用 → 放行并说明。"""
    availability = NmapAvailability(available=False, reason="nmap_not_found: nmap")
    decision = evaluate_scan_mode("vuln", availability)

    assert decision.allowed is True
    assert decision.blocked is False
    assert decision.hint_key == "app.scan.mode_without_nmap"
    assert "web_vuln" in decision.hint_params["quick_types"]


def test_quick_mode_available_flag():
    """快速模式可用标志位。"""
    availability = NmapAvailability(available=False, reason="nmap_not_found: nmap")
    assert availability.quick_mode_available is True


# =============================================================================
# 提示必须「可操作」
# =============================================================================


def test_unavailable_hint_points_at_install_or_alternative():
    """不可用时的提示必须指向安装指引或替代模式。"""
    availability = NmapAvailability(available=False, reason="nmap_not_found: nmap")
    decision = evaluate_scan_mode("full", availability)

    assert decision.hint_key
    assert decision.hint_params["reason"] == "nmap_not_found: nmap"
    # 提示里要么给出替代的扫描类型，要么在文案里说明
    assert decision.hint_params["quick_types"]
    assert "web_vuln" in decision.hint_params["quick_types"]


# =============================================================================
# 红线：不得把 failed 改成 success
# =============================================================================


def test_scan_without_nmap_still_fails():
    """没装 nmap 时，真实扫描仍然是 failed —— 本模块没有、也不允许掩盖它。"""
    from lightshield.adapters.nmap_adapter import NmapAdapter
    from lightshield.utils.constants import ScanStatus

    adapter = NmapAdapter(nmap_path="/nonexistent/definitely-not-nmap")
    result = adapter.scan("127.0.0.1")

    assert result.status == ScanStatus.FAILED
    assert result.error, "失败时必须带错误说明"
    assert "nmap" in result.error.lower()


def test_probe_does_not_change_scan_outcome():
    """探测本身不改变扫描结果（只提供提示）。"""
    from lightshield.adapters.nmap_adapter import NmapAdapter
    from lightshield.utils.constants import ScanStatus

    with mock.patch("lightshield.scanners.nmap_availability.shutil.which", return_value=None):
        availability = probe_nmap()
        result = NmapAdapter(nmap_path="/nonexistent/definitely-not-nmap").scan("127.0.0.1")

    assert availability.available is False
    assert result.status == ScanStatus.FAILED
