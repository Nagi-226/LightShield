"""本地 SCA 离线自检单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from lightshield.scanners.sca import ScaAdapter, compare_versions, spec_matches
from lightshield.scanners.sca_parse import (
    parse_package_json,
    parse_package_lock,
    parse_poetry_lock,
    parse_pyproject,
    parse_requirements,
)
from lightshield.utils.constants import ScanStatus


def _write(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


class TestManifestParsers:
    """依赖清单解析。"""

    def test_parse_requirements(self, tmp_path: Path):
        """requirements.txt 解析钉扎版本。"""
        path = _write(tmp_path / "requirements.txt", "jinja2==3.1.2\nrequests>=2.31.0\n# comment\n")
        records = parse_requirements(path)
        names = {item.name: item.version for item in records}
        assert names["jinja2"] == "3.1.2"
        assert "requests" in names

    def test_parse_pyproject(self, tmp_path: Path):
        """pyproject.toml 解析 PEP 621 依赖。"""
        path = _write(
            tmp_path / "pyproject.toml",
            '[project]\nname = "demo"\ndependencies = ["jinja2==3.1.2", "flask>=2.0"]\n',
        )
        records = parse_pyproject(path)
        assert any(item.name == "jinja2" and item.version == "3.1.2" for item in records)

    def test_parse_poetry_lock(self, tmp_path: Path):
        """poetry.lock 解析精确版本。"""
        path = _write(
            tmp_path / "poetry.lock",
            '[[package]]\nname = "jinja2"\nversion = "3.1.2"\n\n[[package]]\nname = "werkzeug"\nversion = "2.3.0"\n',
        )
        records = parse_poetry_lock(path)
        names = {item.name: item.version for item in records}
        assert names["jinja2"] == "3.1.2"
        assert names["werkzeug"] == "2.3.0"

    def test_parse_package_json_and_lock(self, tmp_path: Path):
        """package.json 与 package-lock.json 解析。"""
        pkg = _write(
            tmp_path / "package.json",
            json.dumps({"dependencies": {"lodash": "4.17.20"}, "devDependencies": {"minimist": "1.2.5"}}),
        )
        lock = _write(
            tmp_path / "package-lock.json",
            json.dumps(
                {
                    "lockfileVersion": 3,
                    "packages": {
                        "": {"name": "demo"},
                        "node_modules/lodash": {"version": "4.17.20"},
                    },
                }
            ),
        )
        json_records = parse_package_json(pkg)
        lock_records = parse_package_lock(lock)
        assert any(item.name == "lodash" and item.version == "4.17.20" for item in json_records)
        assert any(item.name == "lodash" and item.version == "4.17.20" for item in lock_records)


class TestVersionMatch:
    """版本比较与受影响区间。"""

    def test_compare_versions(self):
        """语义化版本比较。"""
        assert compare_versions("3.1.2", "3.1.4") < 0
        assert compare_versions("4.17.21", "4.17.21") == 0
        assert compare_versions("2.0.0", "1.9.9") > 0

    def test_spec_matches(self):
        """受影响区间匹配。"""
        assert spec_matches("3.1.2", "<3.1.4")
        assert not spec_matches("3.1.4", "<3.1.4")
        assert spec_matches("2.1.0", ">=2.0.0,<2.2.2")


class TestScaAdapter:
    """SCA 适配器离线扫描。"""

    def test_offline_scan_finds_vulnerable_jinja2(self, tmp_path: Path):
        """默认离线扫描能命中内置索引中的 Jinja2 漏洞。"""
        _write(tmp_path / "requirements.txt", "jinja2==3.1.2\n")
        with patch("lightshield.scanners.sca.requests.post") as mocked:
            result = ScaAdapter().scan(str(tmp_path))
        mocked.assert_not_called()
        assert result.status == ScanStatus.COMPLETED
        assert result.target == str(tmp_path)
        assert any(item.cve_id == "CVE-2024-34064" for item in result.findings)
        assert all("不会自动修改" in item.remediation for item in result.findings)

    def test_does_not_modify_project_files(self, tmp_path: Path):
        """扫描不得改写用户依赖文件。"""
        req = _write(tmp_path / "requirements.txt", "jinja2==3.1.2\n")
        before = req.read_text(encoding="utf-8")
        ScaAdapter().scan(str(tmp_path))
        assert req.read_text(encoding="utf-8") == before

    def test_invalid_target_returns_failed(self):
        """非法目标返回失败结果且保留 target 字段。"""
        result = ScaAdapter().scan("127.0.0.1")
        assert result.status == ScanStatus.FAILED
        assert result.target == "127.0.0.1"

    def test_npm_lodash_finding(self, tmp_path: Path):
        """JS 锁文件中的 lodash 旧版本可被检出。"""
        _write(tmp_path / "package.json", json.dumps({"dependencies": {"lodash": "4.17.20"}}))
        result = ScaAdapter().scan(str(tmp_path))
        assert any(item.cve_id == "CVE-2021-23337" for item in result.findings)

    def test_online_flag_queries_osv(self, tmp_path: Path):
        """仅在显式开启时查询 OSV。"""
        _write(tmp_path / "requirements.txt", "jinja2==3.1.2\n")
        fake = {"vulns": [{"id": "OSV-TEST-1", "aliases": ["CVE-2099-0001"], "summary": "demo"}]}
        with patch("lightshield.scanners.sca._fetch_osv", return_value=fake) as mocked:
            result = ScaAdapter().scan(str(tmp_path), osv_online=True, cache_path=str(tmp_path / "cache.json"))
        mocked.assert_called()
        assert any(item.cve_id == "CVE-2099-0001" for item in result.findings)

    def test_kev_overlay_raises_priority(self, tmp_path: Path):
        """本地 KEV 索引可将命中提升为严重。"""
        _write(tmp_path / "requirements.txt", "jinja2==3.1.2\n")
        kev = tmp_path / "kev.json"
        kev.write_text(json.dumps({"cves": ["CVE-2024-34064"]}), encoding="utf-8")
        result = ScaAdapter().scan(str(tmp_path), kev_index=str(kev))
        matched = [item for item in result.findings if item.cve_id == "CVE-2024-34064"]
        assert matched
        assert matched[0].severity.value == "critical"
        assert "kev=True" in (matched[0].evidence or "")
