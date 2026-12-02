"""i18n 完整性校验 —— 拦住「加了模板却忘加词条」。

规则
----
1. 扫描 ``templates/*.html`` 与 ``web/pages.py`` 里所有 i18n 调用
   （``t`` / ``tf`` / ``_fmt`` / ``translate``）的**字面量键**；
2. 两份 locale（``zh-CN`` / ``en-US``）的键集必须**完全一致**；
3. 模板里用到、但 locale 里缺失的键 → 红；
4. **反向验证**：故意删掉一个键 → 校验器必须报缺（否则上面的闸门是摆设）；
5. 动态键前缀（如 ``app.history.type_``）有显式登记表；
   模板出现**未登记**的动态前缀 → 红（防止新增动态键却漏了词条）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = PROJECT_ROOT / "lightshield" / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
LOCALES_DIR = WEB_DIR / "locales"

# 动态键前缀 → 合法后缀。模板里出现未登记的前缀 → 测试失败。
DYNAMIC_KEY_VARIANTS: dict[str, tuple[str, ...]] = {
    "app.history.type_": ("scan", "harden"),
    "app.scan.mode_": ("full", "asset", "vuln"),
}

# 被当作 i18n 取值的调用名（取最后一段）
_KEY_CALL_NAMES = {"t", "tf", "_fmt", "translate"}

# 形如 a.b.c 的点号键
_KEY_SHAPE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")

# 调用点：标识符（可带点）后跟 (
_CALL = re.compile(r"(?<![\w])([A-Za-z_][A-Za-z0-9_.]*)\s*\(")


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    """把嵌套 locale 压成点号键字典。"""
    flat: dict[str, str] = {}
    for key, value in data.items():
        if key == "_meta":
            continue
        dotted = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten(value, dotted))
        elif isinstance(value, str):
            flat[dotted] = value
    return flat


def load_locale(code: str) -> dict[str, str]:
    """读取并压平一个 locale 文件。"""
    data = json.loads((LOCALES_DIR / f"{code}.json").read_text(encoding="utf-8"))
    return _flatten(data)


def _iter_call_literals(src: str):
    """产出每个 i18n 调用点里的字符串字面量。"""
    for match in _CALL.finditer(src):
        name = match.group(1)
        if name.split(".")[-1] not in _KEY_CALL_NAMES:
            continue
        index = match.end()
        depth = 1
        literals: list[str] = []
        while index < len(src) and depth > 0:
            ch = src[index]
            if ch in "'\"":
                quote = ch
                index += 1
                buf: list[str] = []
                while index < len(src) and src[index] != quote:
                    buf.append(src[index])
                    index += 1
                literals.append("".join(buf))
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            index += 1
        yield from literals


def extract_keys(paths: list[Path]) -> tuple[set[str], set[str]]:
    """扫描文件，返回 (静态键集合, 动态前缀集合)。"""
    static: set[str] = set()
    dynamic: set[str] = set()
    for path in paths:
        src = path.read_text(encoding="utf-8")
        for literal in _iter_call_literals(src):
            if "{" in literal:
                # f-string / 模板插值：取前缀部分
                prefix = literal.split("{", 1)[0]
                if prefix.endswith("_"):
                    dynamic.add(prefix)
                continue
            if not _KEY_SHAPE.match(literal):
                continue
            if literal.endswith("_"):
                dynamic.add(literal)
            else:
                static.add(literal)
    return static, dynamic


def scan_targets() -> list[Path]:
    """扫描目标：所有页面模板 + 页面视图。"""
    targets = sorted(TEMPLATES_DIR.glob("*.html"))
    targets.append(WEB_DIR / "pages.py")
    return targets


def missing_keys(
    static: set[str],
    dynamic: set[str],
    locale: dict[str, str],
    variants: dict[str, tuple[str, ...]] | None = None,
) -> list[str]:
    """返回该 locale 里**缺失**的键。

    Args:
        static: 静态键集合。
        dynamic: 动态前缀集合。
        locale: 压平后的 locale 字典。
        variants: 动态前缀 → 合法后缀；None 表示不检查动态键。

    Returns:
        缺失键的列表（可能为空）。
    """
    missing = [key for key in sorted(static) if key not in locale]
    if variants is not None:
        for prefix in sorted(dynamic):
            for suffix in variants.get(prefix, ()):
                key = f"{prefix}{suffix}"
                if key not in locale:
                    missing.append(key)
    return missing


# =============================================================================
# 闸门
# =============================================================================


def test_all_used_keys_exist_in_zh_cn():
    """模板用到的每个键都必须存在于 zh-CN。"""
    static, dynamic = extract_keys(scan_targets())
    missing = missing_keys(static, dynamic, load_locale("zh-CN"), DYNAMIC_KEY_VARIANTS)
    assert not missing, f"zh-CN 缺少词条: {missing}"


def test_all_used_keys_exist_in_en_us():
    """模板用到的每个键都必须存在于 en-US。"""
    static, dynamic = extract_keys(scan_targets())
    missing = missing_keys(static, dynamic, load_locale("en-US"), DYNAMIC_KEY_VARIANTS)
    assert not missing, f"en-US 缺少词条: {missing}"


def test_dynamic_key_prefixes_are_declared():
    """模板里出现未登记的动态前缀 → 失败（防止加了动态键却忘加词条）。"""
    _, dynamic = extract_keys(scan_targets())
    undeclared = sorted(dynamic - set(DYNAMIC_KEY_VARIANTS))
    assert not undeclared, f"未登记的动态键前缀: {undeclared}（请在 DYNAMIC_KEY_VARIANTS 登记）"


def test_locales_have_identical_key_sets():
    """两份 locale 的键集必须完全一致（只加 zh 忘了加 en 也要红）。"""
    zh = set(load_locale("zh-CN"))
    en = set(load_locale("en-US"))
    assert zh == en, f"只在 zh-CN: {sorted(zh - en)}；只在 en-US: {sorted(en - zh)}"


# =============================================================================
# 反向验证：证明这条闸门本身有效
# =============================================================================


def test_checker_detects_a_deleted_key():
    """故意删掉一个键 → 校验器必须报缺。"""
    static, dynamic = extract_keys(scan_targets())
    locale = load_locale("zh-CN")
    assert static, "扫描器没抓到任何键，闸门本身失效"

    victim = sorted(static)[0]
    broken = dict(locale)
    broken.pop(victim, None)

    missing = missing_keys(static, dynamic, broken, DYNAMIC_KEY_VARIANTS)
    assert victim in missing, f"删掉 {victim} 后校验器竟然没报缺"
    assert missing_keys(static, dynamic, locale, DYNAMIC_KEY_VARIANTS) == []


def test_checker_detects_a_deleted_dynamic_variant():
    """故意删掉一个动态键变体 → 校验器必须报缺。"""
    static, dynamic = extract_keys(scan_targets())
    locale = load_locale("zh-CN")

    prefix = "app.history.type_"
    assert prefix in dynamic, "动态前缀没被扫到，测试前提不成立"
    victim = f"{prefix}scan"
    assert victim in locale

    broken = dict(locale)
    broken.pop(victim, None)
    missing = missing_keys(static, dynamic, broken, DYNAMIC_KEY_VARIANTS)
    assert victim in missing, f"删掉 {victim} 后校验器竟然没报缺"


@pytest.mark.parametrize("code", ["zh-CN", "en-US"])
def test_locale_file_is_valid_json(code):
    """每个 locale 文件必须是合法 JSON（否则应用启动即崩）。"""
    data = json.loads((LOCALES_DIR / f"{code}.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict) and data
