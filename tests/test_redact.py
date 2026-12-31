"""统一脱敏管道单元测试。"""

from __future__ import annotations

from lightshield.adapters.base import ScanResult, VulnFinding
from lightshield.utils.constants import RiskLevel, ScanStatus
from lightshield.utils.redact import (
    contains_raw_secret,
    fingerprint_secret,
    redact_finding,
    redact_mapping,
    redact_scan_result,
    redact_secret,
    redact_text,
)

RAW_AWS = "AKIA5J7Q2N9P4R8T1W3Y"
RAW_GITHUB = "ghp_abcdefghijklmnopqrstuvwxyz1234567890"


class TestRedactSecret:
    """单条密钥打码。"""

    def test_keeps_short_prefix_suffix_and_fingerprint(self):
        """脱敏结果保留极短前后缀并带指纹，不含完整原文。"""
        masked = redact_secret(RAW_AWS)
        assert RAW_AWS not in masked
        assert masked.startswith("AK")
        assert "***" in masked
        assert fingerprint_secret(RAW_AWS) in masked

    def test_short_value_fully_masked(self):
        """过短字符串全部打码。"""
        masked = redact_secret("abcd")
        assert "abcd" not in masked
        assert "***" in masked

    def test_empty_and_none(self):
        """空值安全返回。"""
        assert redact_secret("") == ""
        assert redact_secret(None) == ""

    def test_idempotent(self):
        """已脱敏文本再次进入管道保持稳定。"""
        once = redact_secret(RAW_AWS)
        twice = redact_secret(once)
        assert twice == once


class TestRedactText:
    """自由文本脱敏。"""

    def test_redacts_aws_and_github_tokens(self):
        """文本中的云厂商与 GitHub Token 被打码。"""
        text = f"key={RAW_AWS} token={RAW_GITHUB}"
        masked = redact_text(text)
        assert RAW_AWS not in masked
        assert RAW_GITHUB not in masked

    def test_redacts_assignment(self):
        """password= 赋值被打码。"""
        masked = redact_text("password=SuperSecretValue99")
        assert "SuperSecretValue99" not in masked

    def test_redacts_private_key_block(self):
        """私钥块被打码。"""
        begin = "-----BEGIN " + "RSA PRIVATE KEY-----"
        end = "-----END " + "RSA PRIVATE KEY-----"
        block = begin + "\nMIIBVgIBADANBgkqhkiG9w0BAQEFAASCAUAwggE+\n" + end
        masked = redact_text(block)
        assert "MIIBVgIBADANBgkqhkiG9w0BAQEFAASCAUAwggE+" not in masked

    def test_redacts_db_url(self):
        """数据库连接串中的口令被打码。"""
        masked = redact_text("postgres://admin:S3cretPass@127.0.0.1:5432/app")
        assert "S3cretPass" not in masked


class TestRedactStructures:
    """结构化对象脱敏。"""

    def test_finding_and_scan_result(self):
        """VulnFinding 与 ScanResult 副本不含明文。"""
        finding = VulnFinding(
            vuln_type="secret_leak",
            severity=RiskLevel.HIGH,
            title="leak",
            description=f"found {RAW_AWS}",
            remediation="rotate",
            evidence=RAW_GITHUB,
        )
        safe = redact_finding(finding)
        assert RAW_AWS not in (safe.description or "")
        assert RAW_GITHUB not in (safe.evidence or "")
        result = ScanResult(status=ScanStatus.COMPLETED, target="proj", findings=[finding], raw_output=RAW_AWS)
        safe_result = redact_scan_result(result)
        assert RAW_AWS not in (safe_result.raw_output or "")
        assert RAW_GITHUB not in (safe_result.findings[0].evidence or "")

    def test_mapping_recursive(self):
        """字典递归脱敏。"""
        payload = {"evidence": RAW_AWS, "nested": {"token": RAW_GITHUB}}
        safe = redact_mapping(payload)
        dumped = str(safe)
        assert not contains_raw_secret(dumped, RAW_AWS)
        assert not contains_raw_secret(dumped, RAW_GITHUB)
