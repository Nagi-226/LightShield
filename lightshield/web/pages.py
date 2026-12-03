"""Flask page routes for the LightShield Web dashboard.

v0.0.52 桌面化页面重制（MiniMax 范围）
=====================================
本轮把「浏览器里开 localhost」升级为「桌面应用外壳 + 7 个模块」，
信息架构与组件类名契约见 ``docs/ui-design-2026-12-02.md``。

边界（与另一路 Kimi 并行，不越界）：
  - 本文件只负责**页面路由与视图数据装配**；
  - ``tokens.css`` / ``components.css`` / ``style.css`` 的改造、
    ``desktop.py`` 外壳、``packaging/*`` 由 Kimi 负责，本文件不碰；
  - ``routes.py`` 的 API 契约一个字不改。

路由一览
--------
=========================  ==================================================
``/``                      总览（未登录显示登录页）
``/dashboard``             总览的兼容别名（旧书签/旧链接仍可用）
``/scan``                  扫描（SSE 实时进度）
``/findings``              结果（结构化漏洞列表 + 详情侧栏）
``/findings/<scan_id>``    结果（指定扫描）
``/harden``                加固（建议 → 脚本 → 验证 三段式）
``/harden/<scan_id>``      加固（指定扫描）
``/devices``               设备（板端安全基线，mock 数据）
``/history``               历史
``/settings``              设置
``/report/<scan_id>``      Markdown 报告（既有页面，契约不变）
``/docs``                  API 文档（既有页面）
=========================  ==================================================
"""

from __future__ import annotations

import contextlib
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from flask import Blueprint, current_app, redirect, render_template, request, session, url_for

from lightshield.device.ingest import latest_device_report, security_rows
from lightshield.device.service import ingest_report_files, report_dir

# 从**具体模块**导入，不要从包 `lightshield.repository` 导入名字：
# 该包的 `__init__.py` 历史上只写了 `__all__` 而没有实际 import，
# 且 tests/test_interface_compliance.py 的导入检查按目录/文件判定模块是否存在，
# `from lightshield.repository import get_repository` 会被判成"模块不存在"。
from lightshield.repository.base import get_repository
from lightshield.scanners.nmap_availability import (
    evaluate_scan_mode,
    mode_requires_nmap,
    probe_nmap,
)
from lightshield.utils.constants import (
    MAX_CONCURRENT_SCANS,
    MAX_TARGETS_PER_SESSION,
    MIN_SCAN_INTERVAL,
)
from lightshield.web.i18n import LANG_SESSION_KEY, normalize_locale, translate
from lightshield.web.mock_devices import (
    mock_device_payload,
    mock_device_summary,
)

pages_bp = Blueprint("pages", __name__)

# 严重度分带的固定顺序（与 §3 语义色一一对应）
SEVERITY_ORDER: tuple[str, ...] = ("critical", "high", "medium", "low", "info")

# 各严重度的 i18n 键（report.* 已存在，直接复用，避免重复维护）
SEVERITY_LABEL_KEYS: dict[str, str] = {
    "critical": "report.sev_critical",
    "high": "report.sev_high",
    "medium": "report.sev_medium",
    "low": "report.sev_low",
    "info": "report.sev_info",
}


# =============================================================================
# 内部工具
# =============================================================================


def _fmt(key: str, **variables: Any) -> str:
    """取一条翻译并做 ``{name}`` 占位符插值。

    模板上下文里的 ``t(key)`` 只接受单个 key（见 app.py 的 context_processor），
    需要插值的文案在视图函数里先拼好再传给模板。

    Args:
        key: 点号翻译键。
        **variables: 占位符变量。

    Returns:
        插值后的文案；键缺失时回退为键名本身。
    """
    text = translate(key)
    for name, value in variables.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def _severity_of(finding: Any) -> str:
    """取一个 finding 的严重度小写字符串，未知归为 ``info``。"""
    raw = getattr(finding, "severity", None)
    if raw is None and isinstance(finding, dict):
        raw = finding.get("severity")
    value = getattr(raw, "value", raw)
    text = str(value or "info").lower()
    return text if text in SEVERITY_ORDER else "info"


def _finding_rows(scan: Any) -> list[dict[str, Any]]:
    """把 ScanResult.findings 摊平成模板可用的 dict 列表。"""
    rows: list[dict[str, Any]] = []
    for finding in getattr(scan, "findings", []) or []:
        if hasattr(finding, "to_dict"):
            row = dict(finding.to_dict())
        elif isinstance(finding, dict):
            row = dict(finding)
        else:  # pragma: no cover - 防御性分支
            continue
        row["severity"] = _severity_of(finding)
        row["_time"] = getattr(scan, "created_at", None) or ""
        rows.append(row)
    return rows


def _severity_bands(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按严重度分带（保持 SEVERITY_ORDER 顺序）。"""
    bands: list[dict[str, Any]] = []
    for key in SEVERITY_ORDER:
        items = [row for row in rows if row.get("severity") == key]
        bands.append(
            {
                "key": key,
                "label": translate(SEVERITY_LABEL_KEYS[key]),
                "count": len(items),
                "items": items,
            }
        )
    return bands


def _ring_stops(counts: dict[str, int]) -> list[float]:
    """把严重度计数转成 conic-gradient 的 4 个累计百分比。

    Returns:
        ``[critical_end, high_end, medium_end, low_end]``，单位为百分比。
    """
    total = sum(counts.get(key, 0) for key in SEVERITY_ORDER)
    if total <= 0:
        return [0.0, 0.0, 0.0, 0.0]
    stops: list[float] = []
    acc = 0
    for key in ("critical", "high", "medium", "low"):
        acc += counts.get(key, 0)
        stops.append(round(acc * 100.0 / total, 2))
    return stops


def _latest_scan(core: Any, history: list[dict[str, Any]]) -> str | None:
    """从历史列表里取最近一次扫描的 ID。"""
    if not history:
        return None
    first = history[0]
    return first.get("scan_id") if isinstance(first, dict) else None


def _compliance_block(config: Any) -> dict[str, Any]:
    """组装合规参数块。

    并发上限/间隔下限/单会话目标数**全部来自后端常量**（utils.constants），
    前端只读展示，不允许在模板里写死。
    """
    return {
        "max_concurrent_scans": MAX_CONCURRENT_SCANS,
        "min_scan_interval": MIN_SCAN_INTERVAL,
        "max_targets_per_session": MAX_TARGETS_PER_SESSION,
        "scan_timeout": getattr(config, "scan_timeout", 30),
        "lines": {
            "r1": _fmt("app.scan.compliance_r1"),
            "r2": _fmt("app.scan.compliance_r2", max_targets=MAX_TARGETS_PER_SESSION),
            "r3": _fmt("app.scan.compliance_r3"),
            "r4": _fmt("app.scan.compliance_r4"),
            "r5": _fmt("app.scan.compliance_r5"),
            "r6": _fmt(
                "app.scan.compliance_r6",
                concurrency=MAX_CONCURRENT_SCANS,
                interval=MIN_SCAN_INTERVAL,
            ),
        },
        "concurrency_hint": _fmt("app.scan.concurrency_hint", max=MAX_CONCURRENT_SCANS),
        "interval_hint": _fmt("app.scan.interval_hint", min=MIN_SCAN_INTERVAL),
    }


# =============================================================================
# 登录 / 语言 / 文档（既有路由，契约不变）
# =============================================================================


def _root_view() -> str:
    """站点根视图：未登录显示登录页，已登录显示总览。

    同一视图注册两个端点名：
      - ``pages.index``    —— 既有模板（base.html / report.html 等）引用的旧名，保持兼容；
      - ``pages.overview`` —— 新外壳按语义引用的名字（总览）。

    两条规则指向同一个 path（``/``），URL 生成与路由匹配结果一致。
    """
    if "user" not in session:
        return render_template("login.html")
    return _render_overview()


pages_bp.add_url_rule("/", endpoint="index", view_func=_root_view)
pages_bp.add_url_rule("/", endpoint="overview", view_func=_root_view)


@pages_bp.route("/lang/<code>")
def set_language(code: str):
    """切换界面语言：合法语言写入 session，随后重定向回来源页。

    仅接受白名单语言代码；非法值静默忽略（不报错）。重定向目标经同源校验，
    防止借 Referer 头实施开放重定向（R 红线之外的通用安全加固）。
    """
    normalized = normalize_locale(code)
    if normalized:
        session[LANG_SESSION_KEY] = normalized
    return redirect(_safe_referrer())


def _safe_referrer() -> str:
    """返回安全的重定向目标：仅允许同源 Referer，否则回登录页。"""
    referrer = request.referrer or ""
    if referrer:
        ref = urlparse(referrer)
        if not ref.netloc or ref.netloc == urlparse(request.host_url).netloc:
            return referrer
    return url_for("pages.index")


@pages_bp.route("/docs")
def api_docs():
    """渲染应用内 Swagger UI（自托管资产），可视化 /static/openapi.json。

    公开页面（与已公开的 openapi.json 一致）；登录用户额外显示顶栏便于返回。
    Try-it-out 调用走既有鉴权/CSRF/限流，未登录时对应 API 返回 401。
    """
    return render_template("docs.html", show_nav=("user" in session))


# =============================================================================
# §5.1 总览
# =============================================================================


def _render_overview() -> str:
    """总览页视图数据装配。"""
    core = current_app.config["LIGHTSHIELD_CORE"]
    history = core.get_scan_history(limit=20)

    latest_id = _latest_scan(core, history)
    findings_rows: list[dict[str, Any]] = []
    target = ""
    if latest_id:
        scan = core.load_scan(latest_id)
        if scan is not None:
            target = getattr(scan, "target", "") or ""
            findings_rows = _finding_rows(scan)

    counts = {key: 0 for key in SEVERITY_ORDER}
    for row in findings_rows:
        counts[row["severity"]] = counts.get(row["severity"], 0) + 1

    fixable = 0
    if latest_id:
        fixable = len(core.get_recommendations(latest_id) or [])

    assets = len({item.get("target") for item in history if item.get("target")})
    device_summary = mock_device_summary()

    severity_bands = _severity_bands(findings_rows)

    # 待处理建议：取最新扫描里严重度最高的前 8 条
    ranked = sorted(
        findings_rows,
        key=lambda row: SEVERITY_ORDER.index(row["severity"]),
    )
    suggestions = [
        {
            "scan_id": latest_id or "",
            "target": target,
            "problem": row.get("title") or row.get("description") or "",
            "action": row.get("remediation") or "",
            "severity": row["severity"],
            "severity_label": translate(SEVERITY_LABEL_KEYS[row["severity"]]),
        }
        for row in ranked[:8]
    ]

    timeline = [
        {
            "kind": "scan",
            "title": item.get("target") or translate("common.unknown"),
            "meta": " · ".join(
                part
                for part in (
                    item.get("created_at") or "",
                    item.get("status") or "",
                    f"{item.get('findings_count', 0)} findings",
                )
                if part
            ),
            "scan_id": item.get("scan_id") or "",
        }
        for item in history[:10]
    ]

    stats = {
        "assets": assets,
        "high_risk": counts.get("critical", 0) + counts.get("high", 0),
        "fixable": fixable,
        "device_failing": device_summary["failing"],
        "severity_total": sum(counts.get(key, 0) for key in SEVERITY_ORDER),
        "risk_scope": _fmt(
            "app.overview.risk_scope",
            scan_id=latest_id or translate("common.unknown"),
        ),
    }

    return render_template(
        "overview.html",
        stats=stats,
        severity_bands=severity_bands,
        risk_stops=_ring_stops(counts),
        timeline=timeline,
        suggestions=suggestions,
        show_nav=True,
        username=session.get("user", "?"),
    )


@pages_bp.route("/dashboard")
def dashboard():
    """总览页的兼容别名（旧书签与旧链接仍指向这里）。"""
    if "user" not in session:
        return redirect(url_for("pages.index"))
    return _render_overview()


# =============================================================================
# §5.2 扫描
# =============================================================================


@pages_bp.route("/scan")
def scan_page():
    """扫描页：目标输入 + 扫描配置 + SSE 实时进度。

    启动前先探测 nmap 可用性（``lightshield.scanners.nmap_availability``），
    不可用时给出**可操作提示**：装 nmap 的指引，或改用不依赖 nmap 的扫描模式。
    这里只做**提示与禁用**，不静默把失败改成成功。
    """
    if "user" not in session:
        return redirect(url_for("pages.index"))

    config = current_app.config["LIGHTSHIELD_CONFIG"]
    availability = probe_nmap(getattr(config, "nmap_path", "nmap"))

    scan_modes = []
    for mode in ("full", "asset", "vuln"):
        decision = evaluate_scan_mode(mode, availability)
        scan_modes.append(
            {
                "value": mode,
                "label": translate(f"app.scan.mode_{mode}"),
                "requires_nmap": mode_requires_nmap(mode),
                "allowed": decision.allowed,
                "reason": decision.reason,
                "hint": _fmt(decision.hint_key, **decision.hint_params) if decision.hint_key else "",
            }
        )

    return render_template(
        "scan.html",
        compliance=_compliance_block(config),
        scan_modes=scan_modes,
        nmap_available=availability.available,
        nmap_version=availability.version,
        nmap_reason=availability.reason,
        show_nav=True,
        username=session.get("user", "?"),
    )


# =============================================================================
# §5.3 结果
# =============================================================================


@pages_bp.route("/findings")
@pages_bp.route("/findings/<scan_id>")
def findings_page(scan_id: str | None = None):
    """结果页：左列表（按严重度分组）+ 右详情侧栏。

    不带 ``scan_id`` 时展示最近一次扫描。
    """
    if "user" not in session:
        return redirect(url_for("pages.index"))

    core = current_app.config["LIGHTSHIELD_CORE"]

    if not scan_id:
        history = core.get_scan_history(limit=1)
        scan_id = _latest_scan(core, history)
        if not scan_id:
            return render_template(
                "findings.html",
                scan_id=None,
                target="",
                subtitle_scan="",
                severity_bands=[],
                vuln_types=[],
                show_nav=True,
                username=session.get("user", "?"),
            )

    scan = core.load_scan(scan_id)
    rows = _finding_rows(scan) if scan is not None else []
    bands = _severity_bands(rows)
    vuln_types = sorted({row.get("vuln_type") or "" for row in rows if row.get("vuln_type")})

    return render_template(
        "findings.html",
        scan_id=scan_id,
        target=getattr(scan, "target", "") if scan is not None else "",
        subtitle_scan=_fmt(
            "app.findings.subtitle_scan",
            scan_id=scan_id,
            target=getattr(scan, "target", "") if scan is not None else translate("common.unknown"),
        ),
        severity_bands=bands,
        vuln_types=vuln_types,
        show_nav=True,
        username=session.get("user", "?"),
    )


# =============================================================================
# §5.4 加固
# =============================================================================


@pages_bp.route("/harden")
@pages_bp.route("/harden/<scan_id>")
def harden_page(scan_id: str | None = None):
    """加固页：建议 → 脚本 → 验证 三段式。

    不带 ``scan_id`` 时展示最近一次扫描。
    """
    if "user" not in session:
        return redirect(url_for("pages.index"))

    core = current_app.config["LIGHTSHIELD_CORE"]

    if not scan_id:
        history = core.get_scan_history(limit=1)
        scan_id = _latest_scan(core, history)
        if not scan_id:
            return render_template(
                "harden.html",
                scan_id=None,
                target=translate("common.unknown"),
                subtitle=_fmt("app.harden.no_scan"),
                recommendations=[],
                show_nav=True,
                username=session.get("user", "?"),
            )

    scan = core.load_scan(scan_id)
    if scan is None:
        return render_template(
            "harden.html",
            scan_id=scan_id,
            target=translate("common.unknown"),
            subtitle=_fmt("harden.err_not_found"),
            recommendations=[],
            show_nav=True,
            username=session.get("user", "?"),
        )

    recommendations = core.get_recommendations(scan_id) or []
    target = getattr(scan, "target", "") or translate("common.unknown")

    return render_template(
        "harden.html",
        scan_id=scan_id,
        target=target,
        subtitle=_fmt("app.harden.subtitle", target=target, count=len(recommendations)),
        recommendations=recommendations,
        findings_count=len(getattr(scan, "findings", []) or []),
        show_nav=True,
        username=session.get("user", "?"),
    )


@pages_bp.route("/harden/<scan_id>/verify")
def harden_verify_page(scan_id: str):
    """旧版独立闭环页 —— 已合并进 ``/harden/<scan_id>`` 的第三步。

    保留旧 URL 但重定向，避免历史书签 404。
    """
    if "user" not in session:
        return redirect(url_for("pages.index"))
    return redirect(url_for("pages.harden_page", scan_id=scan_id))


# 语义别名：导航栏的「加固」指向 /harden（不带 scan_id 的入口）
pages_bp.add_url_rule("/harden", endpoint="harden_home", view_func=harden_page)


# =============================================================================
# §5.5 设备
# =============================================================================


@pages_bp.route("/devices")
def devices_page():
    """设备页：板端安全基线自查。

    数据来源优先级：
      1. **仓库里的真实板端上报**（经 ``lightshield.device.service`` 入库）；
      2. 仓库里没有上报时，回落到示例数据（``lightshield/web/mock_devices.py``）。

    渲染前会先从**投递目录**（``LS_DEVICE_REPORT_DIR``，默认 ``data/device_reports``）
    拉取还没接入的板端上报（幂等，失败不影响页面）—— 这是「板端 JSON → 页面可见」
    这条链路上运行时的入口。

    三态判定（true→pass / false→fail / null→na）由 ingest 模块统一提供，
    示例数据与真实数据走同一条判定逻辑。
    """
    if "user" not in session:
        return redirect(url_for("pages.index"))

    config = current_app.config["LIGHTSHIELD_CONFIG"]

    source = "mock"
    scan_id = ""
    device = mock_device_payload()["device"]
    repo = None
    try:
        repo = get_repository("sqlite", db_url=config.db_url or "data/lightshield.db")
    except Exception:  # 仓库不可用不应让整页 500
        repo = None

    if repo is not None:
        # 拉取投递目录里还没接入的板端上报（幂等；失败不影响页面）
        with contextlib.suppress(Exception):
            ingest_report_files(repo, report_dir(config))

    found = None
    if repo is not None:
        try:
            found = latest_device_report(repo)
        except Exception:  # 仓库读取异常不应让整页 500
            found = None
    if found is not None:
        scan_id, device = found
        source = "real"

    last_seen = ""
    if source == "real" and repo is not None and scan_id:
        try:
            record = repo.get(scan_id) or {}
        except Exception:  # 取不到入库时间不影响页面
            record = {}
        last_seen = _relative_age(record.get("created_at"))

    security = device.get("security") or {}
    resources = device.get("resources") or {}

    flash_used = int(resources.get("flash_used", 0))
    flash_slot = int(resources.get("flash_slot", 0))
    flash_pct = round(flash_used * 100.0 / flash_slot, 1) if flash_slot else 0.0

    heap_free = int(resources.get("heap_free", 0))
    psram_free = int(resources.get("psram_free", 0))

    rows = security_rows(security)
    summary: dict[str, Any] = {
        "failing": sum(1 for row in rows if row["state"] == "fail"),
        "na": sum(1 for row in rows if row["state"] == "na"),
        "total": len(rows),
    }
    summary["label"] = (
        _fmt("app.devices.failing", count=summary["failing"]) if summary["failing"] else translate("app.devices.all_ok")
    )

    return render_template(
        "devices.html",
        device=device,
        rows=rows,
        summary=summary,
        source=source,
        source_scan_id=scan_id,
        flash_used=_fmt_bytes(flash_used),
        flash_slot=_fmt_bytes(flash_slot),
        flash_pct=flash_pct,
        heap_kib=round(heap_free / 1024.0, 1),
        psram_kib=round(psram_free / 1024.0, 1),
        last_seen=last_seen,
        show_nav=True,
        username=session.get("user", "?"),
    )


def _relative_age(created_at: Any) -> str:
    """把入库时间算成「多久之前」的短文本（``12s`` / ``5m`` / ``2h`` / ``3d``）。

    Args:
        created_at: 仓库里的 ISO8601 入库时间；无法解析时返回空串。

    Returns:
        相对时间文本；解析不出来时返回空串（模板会显示「—」）。
    """
    if not isinstance(created_at, str) or not created_at.strip():
        return ""
    try:
        moment = datetime.fromisoformat(created_at)
    except ValueError:
        return ""
    seconds = (datetime.now() - moment).total_seconds()
    if seconds < 60:
        return f"{max(int(seconds), 0)}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"


def _fmt_bytes(value: int) -> str:
    """把字节数格式化成 MiB/KiB 文本。"""
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.2f} MiB"
    if value >= 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value} B"


# =============================================================================
# §5.6 历史
# =============================================================================


@pages_bp.route("/history")
def history_page():
    """历史页：扫描/加固记录列表 + 筛选 + 报告下载入口。"""
    if "user" not in session:
        return redirect(url_for("pages.index"))

    core = current_app.config["LIGHTSHIELD_CORE"]
    history = core.get_scan_history(limit=50)

    records = [
        {
            "kind": "scan",
            "scan_id": item.get("scan_id") or "",
            "target": item.get("target") or "",
            "created_at": item.get("created_at") or "",
            "summary": (
                f"{item.get('status') or '-'} · "
                f"{item.get('ports_count', 0)} ports · "
                f"{item.get('findings_count', 0)} findings"
            ),
        }
        for item in history
    ]

    return render_template(
        "history.html",
        records=records,
        show_nav=True,
        username=session.get("user", "?"),
    )


# =============================================================================
# §5.7 设置
# =============================================================================


@pages_bp.route("/settings")
def settings_page():
    """设置页：合规参数（只读）/ 通知 / 外观 / 关于。"""
    if "user" not in session:
        return redirect(url_for("pages.index"))

    config = current_app.config["LIGHTSHIELD_CONFIG"]

    return render_template(
        "settings.html",
        compliance=_compliance_block(config),
        notify={"bark_key": getattr(config, "bark_key", "") or ""},
        about={
            "log_dir": getattr(config, "log_dir", ""),
            "report_output_dir": getattr(config, "report_output_dir", ""),
            "web_host": getattr(config, "web_host", "127.0.0.1"),
            "web_port": getattr(config, "web_port", 5000),
        },
        show_nav=True,
        username=session.get("user", "?"),
    )


# =============================================================================
# 既有页面（契约不变，仅在新外壳出现时补 show_nav）
# =============================================================================


@pages_bp.route("/report/<scan_id>")
def view_report(scan_id: str):
    """Render the authenticated Markdown report viewer."""
    if "user" not in session:
        return redirect(url_for("pages.index"))

    return render_template(
        "report.html",
        scan_id=scan_id,
        show_nav=True,
        username=session.get("user", "?"),
    )
