"""P0 CLI：sca / secrets / SARIF 导出。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from lightshield.cli import create_parser, main

RAW_AWS = "AKIA5J7Q2N9P4R8T1W3Y"


class TestP0Parser:
    """新子命令参数解析。"""

    def test_sca_and_secrets_subcommands(self):
        """Sca / secrets 子命令可解析。"""
        parser = create_parser()
        sca_args = parser.parse_args(["sca", "./proj", "--confirm-ownership"])
        secret_args = parser.parse_args(["secrets", "./proj", "--output-format", "sarif"])
        assert sca_args.command == "sca"
        assert sca_args.osv_online is False
        assert secret_args.command == "secrets"
        assert secret_args.output_format == "sarif"

    def test_scan_accepts_sarif_format(self):
        """既有 scan 命令接受 sarif 输出格式。"""
        parser = create_parser()
        args = parser.parse_args(["scan", "127.0.0.1", "--output-format", "sarif"])
        assert args.output_format == "sarif"


class TestP0Commands:
    """本地自检命令执行。"""

    def test_sca_command_offline(self, tmp_path: Path):
        """Sca 命令默认可离线完成并写出报告。"""
        (tmp_path / "requirements.txt").write_text("jinja2==3.1.2\n", encoding="utf-8")
        out_dir = tmp_path / "reports"
        code = main(
            [
                "sca",
                str(tmp_path),
                "--confirm-ownership",
                "--output-dir",
                str(out_dir),
                "--output-format",
                "sarif",
            ]
        )
        assert code == 0
        reports = list(out_dir.glob("*.sarif"))
        assert reports
        document = json.loads(reports[0].read_text(encoding="utf-8"))
        assert document["version"] == "2.1.0"

    def test_secrets_command_redacts_cli_and_report(self, tmp_path: Path, capsys):
        """Secrets 命令的终端与报告均不含明文。"""
        (tmp_path / "leak.env").write_text(f"AWS_ACCESS_KEY_ID={RAW_AWS}\n", encoding="utf-8")
        out_dir = tmp_path / "reports"
        code = main(
            [
                "secrets",
                str(tmp_path),
                "--confirm-ownership",
                "--output-dir",
                str(out_dir),
            ]
        )
        captured = capsys.readouterr()
        assert code == 0
        assert RAW_AWS not in captured.out
        reports = list(out_dir.glob("*.md"))
        assert reports
        assert RAW_AWS not in reports[0].read_text(encoding="utf-8")

    def test_sca_rejects_missing_path(self):
        """不存在的路径返回错误码。"""
        code = main(["sca", "/path/does/not/exist-lightshield", "--confirm-ownership"])
        assert code == 1

    def test_osv_online_flag_default_off(self, tmp_path: Path):
        """未传 --osv-online 时不得访问网络。"""
        (tmp_path / "requirements.txt").write_text("jinja2==3.1.2\n", encoding="utf-8")
        with patch("lightshield.scanners.sca.requests.post") as mocked:
            code = main(
                [
                    "sca",
                    str(tmp_path),
                    "--confirm-ownership",
                    "--output-dir",
                    str(tmp_path / "reports"),
                ]
            )
        assert code == 0
        mocked.assert_not_called()
