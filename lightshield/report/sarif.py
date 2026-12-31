"""SARIF v2.1.0 报告导出。

将 ScanResult / VulnFinding 映射为标准 SARIF JSON，
证据字段在导出前再次走统一脱敏管道。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from lightshield import __version__
from lightshield.adapters.base import ScanResult, VulnFinding
from lightshield.utils.constants import RiskLevel
from lightshield.utils.redact import redact_findings, redact_text

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"

_LEVEL_MAP = {
    RiskLevel.CRITICAL: "error",
    RiskLevel.HIGH: "error",
    RiskLevel.MEDIUM: "warning",
    RiskLevel.LOW: "note",
    RiskLevel.INFO: "note",
}


def findings_to_sarif(
    scan_result: ScanResult,
    findings: list[VulnFinding] | None = None,
) -> dict[str, Any]:
    """将扫描发现转换为 SARIF 2.1.0 文档对象。"""
    safe_findings = redact_findings(findings if findings is not None else scan_result.findings)
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for finding in safe_findings:
        rule_id = _rule_id(finding)
        if rule_id not in rules:
            rules[rule_id] = _rule_descriptor(rule_id, finding)
        results.append(_result_descriptor(rule_id, finding, scan_result.target))

    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "LightShield",
                        "version": __version__,
                        "informationUri": "https://github.com/Nagi-226/LightShield",
                        "rules": list(rules.values()),
                    }
                },
                "invocations": [
                    {
                        "executionSuccessful": True,
                        "endTimeUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                ],
                "results": results,
            }
        ],
    }


def sarif_to_json(
    scan_result: ScanResult,
    findings: list[VulnFinding] | None = None,
) -> str:
    """导出格式化后的 SARIF JSON 文本。"""
    document = findings_to_sarif(scan_result, findings)
    return json.dumps(document, ensure_ascii=False, indent=2)


def validate_sarif_document(document: dict[str, Any]) -> list[str]:
    """对 SARIF 文档做最小结构校验，返回问题列表。"""
    errors: list[str] = []
    if document.get("version") != SARIF_VERSION:
        errors.append("version 必须为 2.1.0")
    runs = document.get("runs")
    if not isinstance(runs, list) or not runs:
        errors.append("runs 必须为非空数组")
        return errors
    run = runs[0]
    driver = ((run.get("tool") or {}).get("driver") or {}) if isinstance(run, dict) else {}
    if not driver.get("name"):
        errors.append("tool.driver.name 缺失")
    results = run.get("results") if isinstance(run, dict) else None
    if not isinstance(results, list):
        errors.append("results 必须为数组")
        return errors
    for index, result in enumerate(results):
        if not isinstance(result, dict):
            errors.append(f"results[{index}] 必须为对象")
            continue
        if not result.get("ruleId"):
            errors.append(f"results[{index}].ruleId 缺失")
        if result.get("level") not in {"error", "warning", "note", "none"}:
            errors.append(f"results[{index}].level 非法")
        message = result.get("message") or {}
        if not isinstance(message, dict) or not message.get("text"):
            errors.append(f"results[{index}].message.text 缺失")
    return errors


def _rule_id(finding: VulnFinding) -> str:
    """生成稳定规则 ID。"""
    if finding.cve_id:
        return f"LS-{finding.vuln_type}-{finding.cve_id}"
    return f"LS-{finding.vuln_type}"


def _rule_descriptor(rule_id: str, finding: VulnFinding) -> dict[str, Any]:
    """构造 SARIF reportingDescriptor。"""
    return {
        "id": rule_id,
        "name": finding.vuln_type,
        "shortDescription": {"text": redact_text(finding.title)},
        "fullDescription": {"text": redact_text(finding.description)},
        "help": {"text": finding.remediation},
        "defaultConfiguration": {"level": _LEVEL_MAP.get(finding.severity, "warning")},
    }


def _result_descriptor(rule_id: str, finding: VulnFinding, target: str) -> dict[str, Any]:
    """构造 SARIF result。"""
    location = _location_from_finding(finding, target)
    message_parts = [redact_text(finding.title), redact_text(finding.description)]
    if finding.evidence:
        message_parts.append(f"证据: {redact_text(finding.evidence)}")
    if finding.remediation:
        message_parts.append(f"修复建议: {finding.remediation}")
    result: dict[str, Any] = {
        "ruleId": rule_id,
        "level": _LEVEL_MAP.get(finding.severity, "warning"),
        "message": {"text": " | ".join(part for part in message_parts if part)},
        "locations": [location],
    }
    if finding.cve_id:
        result["taxa"] = [{"id": finding.cve_id, "toolComponent": {"name": "CVE"}}]
    return result


def _location_from_finding(finding: VulnFinding, target: str) -> dict[str, Any]:
    """从 finding 提取文件路径与行号。"""
    uri = finding.url or target
    region: dict[str, int] = {}
    if finding.url and ":" in finding.url:
        path_part, maybe_line = finding.url.rsplit(":", 1)
        if maybe_line.isdigit():
            uri = path_part
            region["startLine"] = int(maybe_line)
    physical: dict[str, Any] = {"artifactLocation": {"uri": uri}}
    if region:
        physical["region"] = region
    if finding.port:
        physical.setdefault("region", {})
        # 端口不是 SARIF 行号，放入逻辑位置
    location: dict[str, Any] = {"physicalLocation": physical}
    if finding.port:
        location["logicalLocations"] = [{"name": f"port-{finding.port}", "kind": "member"}]
    return location
