"""本地密钥/凭据泄露自检。

分层流水线：prefilter → matcher → scoring。
默认且严格关闭对外活性校验，不向第三方服务发送验证请求。
命中后立即脱敏，明文不会写入 ScanResult。
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lightshield.adapters.base import BaseAdapter, ScanResult, VulnFinding
from lightshield.utils.constants import RiskLevel, ScanStatus
from lightshield.utils.local_target import is_local_scan_target, iter_project_files, resolve_local_target
from lightshield.utils.logger import get_logger
from lightshield.utils.redact import fingerprint_secret, redact_secret

# 合规红线：禁止任何对外活性校验
LIVE_VERIFICATION_ENABLED = False

_PLACEHOLDER_MARKERS = (
    "example",
    "changeme",
    "change_me",
    "placeholder",
    "dummy",
    "sample",
    "your-",
    "your_",
    "xxx",
    "todo",
    "replace",
    "redacted",
    "notasecret",
    "<",
    ">",
    "${",
)

_ENV_KEY_RE = re.compile(
    r"(?i)^\s*(?:export\s+)?([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|ACCESS_KEY|"
    r"PRIVATE_KEY|CLIENT_SECRET)[A-Z0-9_]*)\s*=\s*['\"]?([^\s'\"]+)"
)


@dataclass(frozen=True)
class SecretRule:
    """一条密钥匹配规则。"""

    rule_id: str
    title: str
    pattern: re.Pattern[str]
    severity: RiskLevel
    base_score: float
    require_entropy: bool = False


@dataclass
class SecretHit:
    """一次尚未脱敏的内部命中（不得离开本模块）。"""

    rule_id: str
    title: str
    severity: RiskLevel
    path: str
    line_no: int
    raw_value: str
    score: float


SECRET_RULES: tuple[SecretRule, ...] = (
    SecretRule(
        "aws-access-key",
        "疑似 AWS Access Key",
        re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
        RiskLevel.CRITICAL,
        0.95,
    ),
    SecretRule(
        "github-pat",
        "疑似 GitHub Token",
        re.compile(r"\b(ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,})\b"),
        RiskLevel.CRITICAL,
        0.95,
    ),
    SecretRule(
        "gitlab-pat",
        "疑似 GitLab Token",
        re.compile(r"\b(glpat-[A-Za-z0-9_\-]{20,})\b"),
        RiskLevel.HIGH,
        0.9,
    ),
    SecretRule(
        "slack-token",
        "疑似 Slack Token",
        re.compile(r"\b(xox[baprs]-[A-Za-z0-9\-]{10,})\b"),
        RiskLevel.HIGH,
        0.9,
    ),
    SecretRule(
        "openai-key",
        "疑似 OpenAI API Key",
        re.compile(r"\b(sk-(?:proj-)?[A-Za-z0-9]{20,})\b"),
        RiskLevel.CRITICAL,
        0.92,
    ),
    SecretRule(
        "anthropic-key",
        "疑似 Anthropic API Key",
        re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{20,})\b"),
        RiskLevel.CRITICAL,
        0.92,
    ),
    SecretRule(
        "google-api-key",
        "疑似 Google API Key",
        re.compile(r"\b(AIza[0-9A-Za-z_\-]{35})\b"),
        RiskLevel.HIGH,
        0.88,
    ),
    SecretRule(
        "stripe-live-key",
        "疑似 Stripe 生产密钥",
        re.compile(r"\b((?:sk|rk)_live_[0-9a-zA-Z]{16,})\b"),
        RiskLevel.CRITICAL,
        0.93,
    ),
    SecretRule(
        "private-key",
        "发现私钥材料",
        re.compile(r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)"),
        RiskLevel.CRITICAL,
        0.97,
    ),
    SecretRule(
        "db-connection-string",
        "数据库连接串含明文口令",
        re.compile(
            r"((?:postgres|postgresql|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s:]+:[^@\s]+@)",
            re.IGNORECASE,
        ),
        RiskLevel.HIGH,
        0.9,
    ),
)


class SecretScanAdapter(BaseAdapter):
    """本地密钥泄露自检适配器。"""

    def __init__(self, name: str = "SecretScanAdapter"):
        """初始化密钥扫描适配器。"""
        super().__init__(name=name)
        self._logger = get_logger()

    def validate_target(self, target: str) -> bool:
        """校验目标为已存在的本地路径。"""
        return is_local_scan_target(target)

    def capabilities(self) -> list[str]:
        """返回密钥扫描能力标识。"""
        return ["secret_scan", "credential_scan"]

    def scan(self, target: str, **kwargs: Any) -> ScanResult:
        """扫描本地目录中的密钥泄露。

        忽略 kwargs 中任何 live/verify 开关：活性校验被硬关闭。
        """
        started = time.time()
        scan_id = self._log_scan_start(target, "secret_scan")
        if LIVE_VERIFICATION_ENABLED or kwargs.get("live_verify"):
            # 即使调用方误传开关，也拒绝外联校验
            self._logger.warning("secret_scan", "已拒绝活性校验请求：本模块保持完全离线")

        if not self.validate_target(target):
            result = ScanResult(
                status=ScanStatus.FAILED,
                target=target,
                error="密钥扫描仅接受已存在的本地项目目录或文件",
                duration_seconds=time.time() - started,
            )
            self._log_scan_end(scan_id, result)
            return result

        root = resolve_local_target(target)
        assert root is not None
        try:
            findings = scan_path_for_secrets(root)
            result = ScanResult(
                status=ScanStatus.COMPLETED,
                target=target,
                findings=findings,
                duration_seconds=round(time.time() - started, 3),
            )
        except Exception as exc:  # noqa: BLE001
            self._logger.error("secret_scan", "密钥扫描失败", exception=exc)
            result = ScanResult(
                status=ScanStatus.FAILED,
                target=target,
                error=str(exc),
                duration_seconds=round(time.time() - started, 3),
            )
        self._log_scan_end(scan_id, result)
        return result


def scan_path_for_secrets(root: Path) -> list[VulnFinding]:
    """对本地路径执行 prefilter → matcher → scoring，并返回已脱敏发现。"""
    findings: list[VulnFinding] = []
    seen: set[tuple[str, int, str]] = set()
    for file_path in iter_project_files(root):
        hits = match_file(file_path)
        for hit in hits:
            scored = score_hit(hit)
            if scored is None:
                continue
            key = (scored.path, scored.line_no, scored.rule_id)
            if key in seen:
                continue
            seen.add(key)
            findings.append(hit_to_finding(scored))
    return findings


def match_file(path: Path) -> list[SecretHit]:
    """对单个文件运行规则匹配。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    hits: list[SecretHit] = []
    lines = text.splitlines()
    for line_no, line in enumerate(lines, 1):
        hits.extend(_match_line_rules(path, line_no, line))
        env_hit = _match_env_assignment(path, line_no, line)
        if env_hit is not None:
            hits.append(env_hit)
    return hits


def score_hit(hit: SecretHit) -> SecretHit | None:
    """结合占位符与香农熵过滤低置信命中。"""
    value = hit.raw_value.strip().strip("'\"")
    if _is_placeholder(value):
        return None
    entropy = shannon_entropy(value)
    rule = next((item for item in SECRET_RULES if item.rule_id == hit.rule_id), None)
    score = hit.score
    if rule and rule.require_entropy and entropy < 3.2:
        return None
    if entropy >= 3.5:
        score = min(1.0, score + 0.05)
    elif entropy < 2.5 and hit.rule_id == "env-plaintext":
        return None
    if score < 0.6:
        return None
    return SecretHit(
        rule_id=hit.rule_id,
        title=hit.title,
        severity=hit.severity,
        path=hit.path,
        line_no=hit.line_no,
        raw_value=value,
        score=score,
    )


def hit_to_finding(hit: SecretHit) -> VulnFinding:
    """将内部命中转为已脱敏的 VulnFinding。明文在此丢弃。"""
    redacted = redact_secret(hit.raw_value)
    fingerprint = fingerprint_secret(hit.raw_value)
    location = f"{hit.path}:{hit.line_no}"
    return VulnFinding(
        vuln_type="secret_leak",
        severity=hit.severity,
        title=f"{hit.title}（{Path(hit.path).name}:{hit.line_no}）",
        description=(f"在 {location} 发现疑似凭据。置信度 {hit.score:.2f}。原文已脱敏，未做任何对外活性校验。"),
        remediation=(
            "立即轮换该凭据，并从代码与历史提交中移除明文。"
            "改用环境变量或密钥管理服务注入。LightShield 不会自动改写文件。"
        ),
        url=location,
        evidence=f"rule={hit.rule_id} location={location} value={redacted} fingerprint={fingerprint}",
    )


def shannon_entropy(value: str) -> float:
    """计算字符串香农熵。"""
    if not value:
        return 0.0
    length = len(value)
    frequencies: dict[str, int] = {}
    for char in value:
        frequencies[char] = frequencies.get(char, 0) + 1
    entropy = 0.0
    for count in frequencies.values():
        probability = count / length
        entropy -= probability * math.log2(probability)
    return entropy


def _match_line_rules(path: Path, line_no: int, line: str) -> list[SecretHit]:
    """用内置规则匹配一行。"""
    hits: list[SecretHit] = []
    for rule in SECRET_RULES:
        for match in rule.pattern.finditer(line):
            raw = match.group(1) if match.lastindex else match.group(0)
            hits.append(
                SecretHit(
                    rule_id=rule.rule_id,
                    title=rule.title,
                    severity=rule.severity,
                    path=str(path),
                    line_no=line_no,
                    raw_value=raw,
                    score=rule.base_score,
                )
            )
    return hits


def _match_env_assignment(path: Path, line_no: int, line: str) -> SecretHit | None:
    """匹配 .env / 配置中的明文凭据赋值。"""
    match = _ENV_KEY_RE.search(line)
    if not match:
        return None
    value = match.group(2)
    if len(value) < 8:
        return None
    return SecretHit(
        rule_id="env-plaintext",
        title=f"配置项 {match.group(1)} 含明文凭据",
        severity=RiskLevel.HIGH,
        path=str(path),
        line_no=line_no,
        raw_value=value,
        score=0.75,
    )


def _is_placeholder(value: str) -> bool:
    """判断是否为常见占位符。"""
    lowered = value.lower()
    if lowered in {"true", "false", "null", "none"}:
        return True
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)
