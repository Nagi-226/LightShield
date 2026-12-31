"""SARIF v2.1.0 导出测试。"""

from __future__ import annotations

import json
from pathlib import Path

from lightshield.adapters.base import ScanResult, VulnFinding
from lightshield.report.reporter import ReportGenerator
from lightshield.report.sarif import findings_to_sarif, sarif_to_json, validate_sarif_document
from lightshield.utils.constants import RiskLevel, ScanStatus

RAW_AWS = "AKIA5J7Q2N9P4R8T1W3Y"


def _sample_result() -> tuple[ScanResult, list[VulnFinding]]:
    findings = [
        VulnFinding(
            vuln_type="sca_vulnerable_dependency",
            severity=RiskLevel.HIGH,
            title="jinja2 3.1.2 存在已知漏洞 CVE-2024-34064",
            description="Jinja2 沙箱绕过",
            remediation="升级到 3.1.4",
            url="requirements.txt",
            cve_id="CVE-2024-34064",
            cvss_score=5.4,
            evidence="package=jinja2 version=3.1.2",
        ),
        VulnFinding(
            vuln_type="secret_leak",
            severity=RiskLevel.CRITICAL,
            title="疑似 AWS Access Key（config.env:1）",
            description="发现疑似凭据",
            remediation="立即轮换",
            url="config.env:1",
            evidence=f"value={RAW_AWS}",
        ),
    ]
    result = ScanResult(status=ScanStatus.COMPLETED, target="demo-project", findings=findings)
    return result, findings


class TestSarifExport:
    """SARIF 结构与脱敏。"""

    def test_document_structure(self):
        """导出文档满足最小 SARIF 2.1.0 结构。"""
        scan, findings = _sample_result()
        document = findings_to_sarif(scan, findings)
        assert document["version"] == "2.1.0"
        assert document["runs"][0]["tool"]["driver"]["name"] == "LightShield"
        assert validate_sarif_document(document) == []
        result = document["runs"][0]["results"][1]
        assert result["ruleId"]
        assert result["level"] == "error"
        location = result["locations"][0]["physicalLocation"]
        assert location["artifactLocation"]["uri"] == "config.env"
        assert location["region"]["startLine"] == 1

    def test_sarif_redacts_secrets(self):
        """SARIF 文本不得包含明文密钥。"""
        scan, findings = _sample_result()
        text = sarif_to_json(scan, findings)
        assert RAW_AWS not in text
        payload = json.loads(text)
        assert payload["version"] == "2.1.0"

    def test_reporter_sarif_format(self, tmp_path: Path):
        """ReportGenerator 支持 sarif 格式并落盘。"""
        scan, findings = _sample_result()
        reporter = ReportGenerator(output_dir=str(tmp_path))
        path = reporter.generate_and_save(scan, findings=findings, fmt="sarif")
        assert path.endswith(".sarif")
        content = Path(path).read_text(encoding="utf-8")
        assert RAW_AWS not in content
        document = json.loads(content)
        assert validate_sarif_document(document) == []

    def test_markdown_report_also_redacts(self, tmp_path: Path):
        """Markdown 报告同样不得输出明文密钥。"""
        scan, findings = _sample_result()
        reporter = ReportGenerator(output_dir=str(tmp_path))
        report = reporter.generate(scan, findings=findings, fmt="markdown")
        assert isinstance(report, str)
        assert RAW_AWS not in report
