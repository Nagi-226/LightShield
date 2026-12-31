"""本地依赖供应链自检（SCA）。

默认只使用内置/本地离线漏洞、KEV 与 EPSS 索引。
仅当调用方显式开启 osv_online 时才查询 OSV.dev，失败静默且不阻断扫描。
只输出升级建议，绝不改写用户项目文件。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from lightshield.adapters.base import BaseAdapter, ScanResult, VulnFinding
from lightshield.scanners.sca_parse import (
    DependencyRecord,
    normalize_package_name,
    parse_project_dependencies,
)
from lightshield.utils.constants import SEVERITY_ORDER, RiskLevel, ScanStatus
from lightshield.utils.local_target import is_local_scan_target, resolve_local_target
from lightshield.utils.logger import get_logger

OSV_QUERY_URL = "https://api.osv.dev/v1/query"
_BUNDLED_INDEX = Path(__file__).resolve().parent / "sca_index.json"
_DEFAULT_CACHE = Path("data") / "sca_cache" / "osv_cache.json"


@dataclass
class VulnIndexEntry:
    """离线漏洞索引中的一条记录。"""

    ecosystem: str
    name: str
    affected: str
    fixed: str
    cve_id: str
    severity: str
    cvss: float | None
    kev: bool
    epss: float
    summary: str


class ScaAdapter(BaseAdapter):
    """本地项目依赖供应链自检适配器。"""

    def __init__(self, name: str = "ScaAdapter"):
        """初始化 SCA 适配器。"""
        super().__init__(name=name)
        self._logger = get_logger()

    def validate_target(self, target: str) -> bool:
        """校验目标为已存在的本地项目路径。"""
        return is_local_scan_target(target)

    def capabilities(self) -> list[str]:
        """返回 SCA 能力标识。"""
        return ["sca", "dependency_check"]

    def scan(self, target: str, **kwargs: Any) -> ScanResult:
        """扫描本地项目依赖并返回结构化结果。

        Args:
            target: 本地项目目录或清单文件
            **kwargs: osv_online / sca_index / kev_index / epss_index / cache_path

        Returns:
            ScanResult
        """
        started = time.time()
        scan_id = self._log_scan_start(target, "sca")
        if not self.validate_target(target):
            result = ScanResult(
                status=ScanStatus.FAILED,
                target=target,
                error="SCA 仅接受已存在的本地项目目录或依赖清单文件",
                duration_seconds=time.time() - started,
            )
            self._log_scan_end(scan_id, result)
            return result

        root = resolve_local_target(target)
        assert root is not None
        try:
            findings = self._collect_findings(root, kwargs)
            findings.sort(key=_finding_sort_key)
            result = ScanResult(
                status=ScanStatus.COMPLETED,
                target=target,
                findings=findings,
                duration_seconds=round(time.time() - started, 3),
            )
        except Exception as exc:  # noqa: BLE001 — 扫描失败需返回结构化结果
            self._logger.error("sca", "SCA 扫描失败", exception=exc)
            result = ScanResult(
                status=ScanStatus.FAILED,
                target=target,
                error=str(exc),
                duration_seconds=round(time.time() - started, 3),
            )
        self._log_scan_end(scan_id, result)
        return result

    def _collect_findings(self, root: Path, options: dict[str, Any]) -> list[VulnFinding]:
        """解析依赖、匹配离线索引，并按需合并在线 OSV 结果。"""
        dependencies = parse_project_dependencies(root)
        index = load_vuln_index(
            extra_index=options.get("sca_index"),
            kev_index=options.get("kev_index"),
            epss_index=options.get("epss_index"),
        )
        findings = match_offline_index(dependencies, index)
        if options.get("osv_online"):
            online = query_osv_online(
                dependencies,
                cache_path=options.get("cache_path") or str(_DEFAULT_CACHE),
            )
            findings = _merge_sca_findings(findings, online)
        return findings


def load_vuln_index(
    extra_index: str | None = None,
    kev_index: str | None = None,
    epss_index: str | None = None,
) -> list[VulnIndexEntry]:
    """加载内置索引，并叠加可选的本地缓存文件。"""
    entries = _read_index_file(_BUNDLED_INDEX)
    if extra_index:
        entries.extend(_read_index_file(Path(extra_index)))
    kev_ids = _read_id_set(kev_index)
    epss_map = _read_epss_map(epss_index)
    enriched: list[VulnIndexEntry] = []
    for entry in entries:
        kev = entry.kev or entry.cve_id in kev_ids
        epss = epss_map.get(entry.cve_id, entry.epss)
        enriched.append(
            VulnIndexEntry(
                ecosystem=entry.ecosystem,
                name=entry.name,
                affected=entry.affected,
                fixed=entry.fixed,
                cve_id=entry.cve_id,
                severity=entry.severity,
                cvss=entry.cvss,
                kev=kev,
                epss=epss,
                summary=entry.summary,
            )
        )
    return enriched


def match_offline_index(
    dependencies: list[DependencyRecord],
    index: list[VulnIndexEntry],
) -> list[VulnFinding]:
    """将依赖与离线索引匹配为漏洞发现。"""
    findings: list[VulnFinding] = []
    indexed: dict[tuple[str, str], list[VulnIndexEntry]] = {}
    for entry in index:
        key = (entry.ecosystem, normalize_package_name(entry.name, entry.ecosystem))
        indexed.setdefault(key, []).append(entry)

    seen: set[tuple[str, str, str]] = set()
    for dep in dependencies:
        key = (dep.ecosystem, dep.name)
        for entry in indexed.get(key, []):
            if not version_is_affected(dep.version, entry.affected, dep.specifier):
                continue
            dedupe = (dep.name, dep.version or "", entry.cve_id)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            findings.append(_entry_to_finding(dep, entry))
    return findings


def query_osv_online(
    dependencies: list[DependencyRecord],
    cache_path: str | None = None,
    timeout: int = 10,
) -> list[VulnFinding]:
    """显式 opt-in 后查询 OSV.dev；失败静默返回已缓存或空结果。"""
    logger = get_logger()
    findings: list[VulnFinding] = []
    cache = _load_osv_cache(cache_path)
    for dep in dependencies:
        if not dep.version:
            continue
        cache_key = f"{dep.ecosystem}:{dep.name}:{dep.version}"
        payload = cache.get(cache_key)
        if payload is None:
            payload = _fetch_osv(dep, timeout=timeout)
            if payload is None:
                logger.warning("sca", f"OSV 查询失败，已跳过 {dep.name}")
                continue
            cache[cache_key] = payload
        findings.extend(_osv_payload_to_findings(dep, payload))
    _save_osv_cache(cache_path, cache)
    return findings


def version_is_affected(version: str | None, affected: str, specifier: str = "") -> bool:
    """判断版本或声明范围是否落入受影响区间。"""
    if version and spec_matches(version, affected):
        return True
    if not version and specifier:
        lower = version_from_specifier(specifier)
        return bool(lower and spec_matches(lower, affected))
    return False


def spec_matches(version: str, affected: str) -> bool:
    """判断版本是否满足受影响约束（逗号分隔的 AND）。"""
    parts = [item.strip() for item in affected.split(",") if item.strip()]
    if not parts:
        return False
    return all(_constraint_holds(version, part) for part in parts)


def version_from_specifier(specifier: str) -> str | None:
    """从声明范围提取用于保守匹配的版本。"""
    text = specifier.strip()
    if text.startswith("=="):
        return text[2:].strip() or None
    for token in text.replace("^", ">=").replace("~", ">=").split(","):
        token = token.strip()
        if token.startswith(">="):
            return token[2:].strip() or None
        if token[:1].isdigit():
            return token
    return None


def compare_versions(left: str, right: str) -> int:
    """比较两个版本号，返回 -1/0/1。"""
    left_parts = _version_tuple(left)
    right_parts = _version_tuple(right)
    width = max(len(left_parts), len(right_parts))
    left_parts += (0,) * (width - len(left_parts))
    right_parts += (0,) * (width - len(right_parts))
    if left_parts < right_parts:
        return -1
    if left_parts > right_parts:
        return 1
    return 0


def _constraint_holds(version: str, constraint: str) -> bool:
    """判断单个比较约束是否成立。"""
    text = constraint.strip()
    operators = ("<=", ">=", "==", "<", ">")
    for operator in operators:
        if text.startswith(operator):
            other = text[len(operator) :].strip()
            cmp = compare_versions(version, other)
            if operator == "<":
                return cmp < 0
            if operator == "<=":
                return cmp <= 0
            if operator == ">":
                return cmp > 0
            if operator == ">=":
                return cmp >= 0
            return cmp == 0
    return compare_versions(version, text) == 0


def _version_tuple(version: str) -> tuple[int, ...]:
    """将版本字符串转为可比较整数元组。"""
    cleaned = version.strip().lstrip("vV")
    parts: list[int] = []
    current = ""
    for char in cleaned:
        if char.isdigit():
            current += char
            continue
        if current:
            parts.append(int(current))
            current = ""
        if char in "+-":
            break
    if current:
        parts.append(int(current))
    return tuple(parts or (0,))


def _entry_to_finding(dep: DependencyRecord, entry: VulnIndexEntry) -> VulnFinding:
    """将索引命中转为 VulnFinding，并给出只读升级建议。"""
    severity = _risk_from_entry(entry)
    kev_text = "是" if entry.kev else "否"
    current = dep.version or dep.specifier or "未知"
    title = f"{dep.name} {current} 存在已知漏洞 {entry.cve_id}"
    description = (
        f"生态={dep.ecosystem}，来源={dep.source_file}。{entry.summary} CISA KEV={kev_text}，EPSS={entry.epss:.4f}。"
    )
    remediation = (
        f"建议将 {dep.name} 从 {current} 升级到 {entry.fixed} 或更高版本。"
        "LightShield 只给出建议，不会自动修改项目文件。"
    )
    evidence = (
        f"package={dep.name} version={current} ecosystem={dep.ecosystem} "
        f"cve={entry.cve_id} kev={entry.kev} epss={entry.epss:.4f} source={dep.source_file}"
    )
    return VulnFinding(
        vuln_type="sca_vulnerable_dependency",
        severity=severity,
        title=title,
        description=description,
        remediation=remediation,
        url=dep.source_file,
        cve_id=entry.cve_id,
        cvss_score=entry.cvss,
        evidence=evidence,
    )


def _risk_from_entry(entry: VulnIndexEntry) -> RiskLevel:
    """综合严重度、KEV 与 EPSS 得到风险等级。"""
    if entry.kev:
        return RiskLevel.CRITICAL
    mapping = {
        "critical": RiskLevel.CRITICAL,
        "high": RiskLevel.HIGH,
        "medium": RiskLevel.MEDIUM,
        "low": RiskLevel.LOW,
        "info": RiskLevel.INFO,
    }
    base = mapping.get(entry.severity.lower(), RiskLevel.MEDIUM)
    if entry.epss >= 0.5 and base in {RiskLevel.MEDIUM, RiskLevel.LOW}:
        return RiskLevel.HIGH
    return base


def _finding_sort_key(finding: VulnFinding) -> tuple[int, int, float, str]:
    """KEV/严重度优先，其次 EPSS（从 evidence 提取），再次 CVE。"""
    kev_rank = 0 if "kev=True" in (finding.evidence or "") else 1
    severity_rank = SEVERITY_ORDER.get(finding.severity.value, 9)
    epss = 0.0
    evidence = finding.evidence or ""
    marker = "epss="
    if marker in evidence:
        try:
            epss = float(evidence.split(marker, 1)[1].split()[0])
        except ValueError:
            epss = 0.0
    return (kev_rank, severity_rank, -epss, finding.cve_id or "")


def _read_index_file(path: Path) -> list[VulnIndexEntry]:
    """读取漏洞索引 JSON。"""
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    packages = payload.get("packages") if isinstance(payload, dict) else payload
    if not isinstance(packages, list):
        return []
    entries: list[VulnIndexEntry] = []
    for item in packages:
        if not isinstance(item, dict) or not item.get("name") or not item.get("cve_id"):
            continue
        entries.append(
            VulnIndexEntry(
                ecosystem=str(item.get("ecosystem") or "PyPI"),
                name=str(item["name"]),
                affected=str(item.get("affected") or ""),
                fixed=str(item.get("fixed") or ""),
                cve_id=str(item["cve_id"]),
                severity=str(item.get("severity") or "medium"),
                cvss=float(item["cvss"]) if item.get("cvss") is not None else None,
                kev=bool(item.get("kev")),
                epss=float(item.get("epss") or 0.0),
                summary=str(item.get("summary") or ""),
            )
        )
    return entries


def _read_id_set(path: str | None) -> set[str]:
    """读取 KEV CVE 编号列表。"""
    if not path:
        return set()
    file_path = Path(path)
    if not file_path.is_file():
        return set()
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    if isinstance(payload, list):
        return {str(item) for item in payload}
    if isinstance(payload, dict):
        values = payload.get("cves") or payload.get("kev") or []
        if isinstance(values, list):
            return {str(item) for item in values}
    return set()


def _read_epss_map(path: str | None) -> dict[str, float]:
    """读取 EPSS 映射。"""
    if not path:
        return {}
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    result: dict[str, float] = {}
    if isinstance(payload, dict):
        items = payload.get("scores") if isinstance(payload.get("scores"), dict) else payload
        if isinstance(items, dict):
            for key, value in items.items():
                try:
                    result[str(key)] = float(value)
                except (TypeError, ValueError):
                    continue
    return result


def _fetch_osv(dep: DependencyRecord, timeout: int) -> dict[str, Any] | None:
    """向 OSV.dev 发起单包查询。"""
    body = {
        "package": {"name": dep.name, "ecosystem": dep.ecosystem},
        "version": dep.version,
    }
    try:
        response = requests.post(OSV_QUERY_URL, json=body, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _osv_payload_to_findings(dep: DependencyRecord, payload: dict[str, Any]) -> list[VulnFinding]:
    """将 OSV 响应映射为漏洞发现。"""
    findings: list[VulnFinding] = []
    vulns = payload.get("vulns") or []
    if not isinstance(vulns, list):
        return findings
    for item in vulns:
        if not isinstance(item, dict):
            continue
        aliases = item.get("aliases") or []
        cve_id = next((alias for alias in aliases if str(alias).startswith("CVE-")), item.get("id"))
        summary = str(item.get("summary") or item.get("id") or "OSV 记录")
        findings.append(
            VulnFinding(
                vuln_type="sca_vulnerable_dependency",
                severity=RiskLevel.HIGH,
                title=f"{dep.name} {dep.version} 命中 OSV {cve_id}",
                description=f"在线 OSV 查询结果：{summary}",
                remediation=(f"请根据 {cve_id} 公告升级 {dep.name}。LightShield 只给出建议，不会自动修改项目文件。"),
                url=dep.source_file,
                cve_id=str(cve_id) if cve_id else None,
                evidence=f"package={dep.name} version={dep.version} source=osv kev=False epss=0.0000",
            )
        )
    return findings


def _merge_sca_findings(base: list[VulnFinding], extra: list[VulnFinding]) -> list[VulnFinding]:
    """按 CVE + 标题合并离线与在线结果。"""
    merged = list(base)
    seen = {(item.cve_id, item.title) for item in base}
    for item in extra:
        key = (item.cve_id, item.title)
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


def _load_osv_cache(cache_path: str | None) -> dict[str, Any]:
    """读取本地 OSV 缓存。"""
    if not cache_path:
        return {}
    path = Path(cache_path)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_osv_cache(cache_path: str | None, cache: dict[str, Any]) -> None:
    """写入本地 OSV 缓存；失败不影响扫描。"""
    if not cache_path:
        return
    path = Path(cache_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        get_logger().warning("sca", f"无法写入 OSV 缓存：{cache_path}")
