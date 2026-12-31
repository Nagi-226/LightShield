"""本地密钥泄露自检与脱敏保障测试。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from lightshield.repository.sqlite_repo import SqliteRepository
from lightshield.scanners.secret_scanner import (
    LIVE_VERIFICATION_ENABLED,
    SecretScanAdapter,
    shannon_entropy,
)
from lightshield.utils.constants import ScanStatus

RAW_AWS = "AKIA5J7Q2N9P4R8T1W3Y"
RAW_GITHUB = "ghp_abcdefghijklmnopqrstuvwxyz1234567890"


class TestSecretScanAdapter:
    """密钥扫描主路径。"""

    def test_live_verification_hard_off(self):
        """活性校验开关保持关闭。"""
        assert LIVE_VERIFICATION_ENABLED is False

    def test_detects_aws_key_and_redacts(self, tmp_path: Path):
        """命中 AWS Key 后证据中不得出现明文。"""
        leak = tmp_path / "config.env"
        leak.write_text(f"AWS_ACCESS_KEY_ID={RAW_AWS}\n", encoding="utf-8")
        result = SecretScanAdapter().scan(str(tmp_path))
        assert result.status == ScanStatus.COMPLETED
        assert result.findings
        blob = " ".join((item.evidence or "") + item.description + item.title for item in result.findings)
        assert RAW_AWS not in blob
        assert "***" in blob

    def test_detects_github_token(self, tmp_path: Path):
        """GitHub Token 可被检出且脱敏。"""
        (tmp_path / "notes.txt").write_text(f"token {RAW_GITHUB}\n", encoding="utf-8")
        result = SecretScanAdapter().scan(str(tmp_path))
        assert any(item.vuln_type == "secret_leak" for item in result.findings)
        assert all(RAW_GITHUB not in (item.evidence or "") for item in result.findings)

    def test_placeholder_filtered(self, tmp_path: Path):
        """Example / changeme / xxx 占位符被去噪。"""
        (tmp_path / ".env").write_text(
            "API_KEY=example-placeholder\nPASSWORD=changeme\nTOKEN=xxx\n",
            encoding="utf-8",
        )
        result = SecretScanAdapter().scan(str(tmp_path))
        assert result.findings == []

    def test_skips_ignored_directories(self, tmp_path: Path):
        """忽略 .git / node_modules / __pycache__。"""
        for dirname in (".git", "node_modules", "__pycache__"):
            folder = tmp_path / dirname
            folder.mkdir()
            (folder / "secret.txt").write_text(RAW_AWS, encoding="utf-8")
        result = SecretScanAdapter().scan(str(tmp_path))
        assert result.findings == []

    def test_skips_binary_and_huge_files(self, tmp_path: Path):
        """二进制与超大文件被 prefilter 跳过。"""
        (tmp_path / "blob.bin").write_bytes(b"\x00\x01" + RAW_AWS.encode("ascii"))
        huge = tmp_path / "huge.txt"
        huge.write_bytes(b"A" * 1_000_001)
        result = SecretScanAdapter().scan(str(tmp_path))
        assert result.findings == []

    def test_no_network_during_scan(self, tmp_path: Path):
        """扫描过程不得发起 HTTP 请求。"""
        (tmp_path / "a.txt").write_text(RAW_AWS, encoding="utf-8")
        with patch("requests.post") as post, patch("requests.get") as get:
            SecretScanAdapter().scan(str(tmp_path), live_verify=True)
        post.assert_not_called()
        get.assert_not_called()

    def test_sqlite_does_not_persist_plaintext(self, tmp_path: Path):
        """写入 SQLite 后库文件中不得出现明文密钥。"""
        (tmp_path / "leak.env").write_text(f"KEY={RAW_AWS}\n", encoding="utf-8")
        result = SecretScanAdapter().scan(str(tmp_path))
        db_path = tmp_path / "hist.db"
        repo = SqliteRepository(str(db_path))
        repo.save(result.to_dict())
        raw_db = db_path.read_bytes()
        assert RAW_AWS.encode("ascii") not in raw_db

    def test_invalid_target(self):
        """非本地路径返回失败。"""
        result = SecretScanAdapter().scan("127.0.0.1")
        assert result.status == ScanStatus.FAILED
        assert result.target == "127.0.0.1"

    def test_entropy_helper(self):
        """高熵字符串熵值高于重复字符。"""
        assert shannon_entropy("aaaaaaaa") < shannon_entropy("aB3$kL9#")
