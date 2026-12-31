"""统一脱敏管道。

任何命中的密钥/凭据原文，在写入 SQLite、日志、CLI/Web 输出、
Markdown/PDF/SARIF 报告以及 Bark 通知之前，都必须经过本模块打码。
默认只保留极短前后缀，并附加不可逆指纹，避免持久产物落盘明文。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from lightshield.adapters.base import ScanResult, VulnFinding

# 已脱敏标记：重复进入管道时保持幂等
_ALREADY_REDACTED_RE = re.compile(r"\*\*\*|\[fp:[0-9a-f]{8,}\]")

# 高置信密钥形态：即使没有字段名也要打码
_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{36}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bsk-proj-[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    re.compile(r"\bsk_live_[0-9a-zA-Z]{16,}\b"),
    re.compile(r"\brk_live_[0-9a-zA-Z]{16,}\b"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(
        r"\b(?:postgres|postgresql|mysql|mongodb|mongodb\+srv|redis|amqp)://[^\s:]+:[^@\s]+@",
        re.IGNORECASE,
    ),
)

# 字段赋值形态：password=... / api_key: ...
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|"
    r"auth[_-]?token|client[_-]?secret|private[_-]?key)\b(\s*[=:]\s*)([^\s,;'\"]+)"
)

_FINGERPRINT_LEN = 8


def fingerprint_secret(value: str) -> str:
    """计算密钥的短指纹（SHA-256 前缀），用于关联而不还原原文。"""
    digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()
    return digest[:_FINGERPRINT_LEN]


def redact_secret(value: str | None) -> str:
    """将单条密钥打码为短前后缀 + *** + 指纹。

    Args:
        value: 原始密钥；空值返回空字符串

    Returns:
        脱敏后的展示字符串
    """
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    if _ALREADY_REDACTED_RE.search(text) and "***" in text:
        return text
    fingerprint = fingerprint_secret(text)
    if len(text) <= 4:
        return f"***[fp:{fingerprint}]"
    prefix = text[:2]
    suffix = text[-2:]
    return f"{prefix}***{suffix}[fp:{fingerprint}]"


def redact_text(text: object) -> str:
    """扫描自由文本并打码其中的密钥/凭据。

    Args:
        text: 任意输出文本

    Returns:
        脱敏后的文本；None 视为空串
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""

    redacted = text
    for pattern in _SECRET_VALUE_PATTERNS:
        redacted = pattern.sub(lambda match: redact_secret(match.group(0)), redacted)
    redacted = _ASSIGNMENT_RE.sub(_replace_assignment, redacted)
    return redacted


def _replace_assignment(match: re.Match[str]) -> str:
    """替换字段赋值中的敏感值。"""
    key, sep, value = match.group(1), match.group(2), match.group(3)
    if "***" in value or value.lower() in {"none", "null", "true", "false"}:
        return match.group(0)
    return f"{key}{sep}{redact_secret(value)}"


def redact_finding(finding: VulnFinding) -> VulnFinding:
    """返回脱敏后的漏洞发现副本，不修改入参。"""
    return VulnFinding(
        vuln_type=finding.vuln_type,
        severity=finding.severity,
        title=redact_text(finding.title),
        description=redact_text(finding.description),
        remediation=finding.remediation,
        url=finding.url,
        parameter=finding.parameter,
        port=finding.port,
        cve_id=finding.cve_id,
        cvss_score=finding.cvss_score,
        evidence=redact_text(finding.evidence) if finding.evidence else finding.evidence,
    )


def redact_findings(findings: list[VulnFinding] | None) -> list[VulnFinding]:
    """批量脱敏漏洞发现。"""
    if not findings:
        return []
    return [redact_finding(item) for item in findings]


def redact_scan_result(result: ScanResult) -> ScanResult:
    """返回脱敏后的扫描结果副本。"""
    return ScanResult(
        status=result.status,
        target=result.target,
        ports=list(result.ports),
        services=list(result.services),
        os_info=result.os_info,
        findings=redact_findings(result.findings),
        raw_output=redact_text(result.raw_output) if result.raw_output else result.raw_output,
        error=redact_text(result.error) if result.error else result.error,
        duration_seconds=result.duration_seconds,
    )


def redact_mapping(payload: Mapping[str, Any] | dict[str, Any]) -> dict[str, Any]:
    """递归脱敏字典中的字符串字段，供 SQLite / JSON 落盘前调用。"""
    return {str(key): _redact_value(value) for key, value in payload.items()}


def _redact_value(value: Any) -> Any:
    """按类型递归脱敏。"""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return redact_mapping(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    return value


def contains_raw_secret(text: str, secret: str) -> bool:
    """判断文本是否仍包含指定明文密钥（测试与自检用）。"""
    if not text or not secret:
        return False
    return secret in text
