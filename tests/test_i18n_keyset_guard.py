"""i18n 键集守卫·补充层 —— 复用 test_i18n_completeness 的扫描器与闸门。

分工（不重复造轮子）
--------------------
- 键集相等 / t·tf·_fmt·translate 字面量覆盖 / 动态前缀登记 / 内存删键反向验证：
  已由 ``tests/test_i18n_completeness.py`` 把守，本文件直接复用其函数。
- 本文件只补它扫不到的**非字面量键**盲区（逐处白名单登记，见 DYNAMIC_KEY_SITES）：
  ① JS 三元分支键 ``isDark ? "nav.toggle_light" : ...``（base.html / base_app.html）；
  ② Python 映射表值 ``SEVERITY_LABEL_KEYS``（pages.py，经 translate() 查表）；
  ③ f-string 动态键 ``f"app.scan.mode_{mode}"``（Jinja ``~`` 拼接同前缀）；
  ④ 跨模块 ``hint_key="..."`` 字面量（scanners/nmap_availability.py → pages.py _fmt）。
- 反向验证加强：在 tmp_path **克隆真实 locale 文件后删键**，走真实文件加载路径，
  证明「文件里删一个键 → 闸门必须红」，不只是内存字典层面。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

# Allow direct script execution or pytest from tests/ directory.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.test_i18n_completeness import (
    DYNAMIC_KEY_VARIANTS,
    LOCALES_DIR,
    extract_keys,
    load_locale,
    missing_keys,
    scan_targets,
)

WEB_DIR = PROJECT_ROOT / "lightshield" / "web"
PAGES_PY = WEB_DIR / "pages.py"

# =============================================================================
# 动态键白名单（非字面量调用点逐处登记；新增动态调用点必须在此登记，否则下方
# test_dynamic_sites_match_registry 会红，防止白名单悄悄失效）
# =============================================================================

# ① JS 三元分支：isDark ? "a" : "b" —— 两支都是字面量键
TERNARY_KEY_FILES = ("base.html", "base_app.html")
_TERNARY = re.compile(r"""isDark\s*\?\s*['"]([\w.]+)['"]\s*:\s*['"]([\w.]+)['"]""")

# ② Python 映射表：键名 → 该表全部取值必须存在于 locale
KEY_MAP_NAMES = ("SEVERITY_LABEL_KEYS",)
_MAP_ENTRY = re.compile(r"""['"]([\w.]+)['"]\s*:\s*['"]([\w.]+)['"]""")

# ③ f-string 动态键：前缀 → 合法后缀（与 DYNAMIC_KEY_VARIANTS 对齐）
FSTRING_KEY_PREFIXES = {"app.scan.mode_": ("full", "asset", "vuln")}
_FSTRING = re.compile(r"""f['"]([\w.]+_)\{""")

# ④ 跨模块 hint_key 字面量（producer 在 scanners，consumer 在 pages.py _fmt）
HINT_KEY_SOURCES = ("scanners/nmap_availability.py",)
_HINT_KEY = re.compile(r"""hint_key\s*=\s*['"]([\w.]+)['"]""")

# 汇总登记表：调用点类别 → (来源文件, 提取器)；供反向验证与登记一致性测试使用
DYNAMIC_KEY_SITES: dict[str, tuple[str, ...]] = {
    "js_ternary": TERNARY_KEY_FILES,
    "severity_map": ("pages.py",),
    "fstring_mode": ("pages.py",),
    "hint_key": HINT_KEY_SOURCES,
}


def _read_site(name: str) -> str:
    """按登记名读取来源文件。"""
    if name == "pages.py":
        return PAGES_PY.read_text(encoding="utf-8")
    if name in TERNARY_KEY_FILES:
        return (WEB_DIR / "templates" / name).read_text(encoding="utf-8")
    return (PROJECT_ROOT / "lightshield" / name).read_text(encoding="utf-8")


def collect_dynamic_site_keys() -> dict[str, set[str]]:
    """收集四类非字面量调用点实际用到的全部键。"""
    keys: dict[str, set[str]] = {name: set() for name in DYNAMIC_KEY_SITES}
    for fname in TERNARY_KEY_FILES:
        for a, b in _TERNARY.findall(_read_site(fname)):
            keys["js_ternary"].update((a, b))
    pages_src = _read_site("pages.py")
    for map_name in KEY_MAP_NAMES:
        block = re.search(map_name + r"[^=]*=\s*\{(.*?)\}", pages_src, re.S)
        assert block, f"pages.py 里找不到映射表 {map_name}，白名单登记已失效"
        keys["severity_map"].update(v for _, v in _MAP_ENTRY.findall(block.group(1)))
    for prefix in _FSTRING.findall(pages_src):
        assert prefix in FSTRING_KEY_PREFIXES, f"未登记的 f-string 键前缀: {prefix}"
        keys["fstring_mode"].update(f"{prefix}{s}" for s in FSTRING_KEY_PREFIXES[prefix])
    for fname in HINT_KEY_SOURCES:
        keys["hint_key"].update(_HINT_KEY.findall(_read_site(fname)))
    return keys


# =============================================================================
# 闸门：非字面量键必须存在于两份 locale
# =============================================================================


@pytest.mark.parametrize("code", ["zh-CN", "en-US"])
def test_dynamic_site_keys_exist(code):
    """四类动态调用点用到的每个键都必须存在于该 locale。"""
    locale = load_locale(code)
    problems = []
    for site, keys in collect_dynamic_site_keys().items():
        assert keys, f"动态调用点 {site} 一个键都没扫到，提取器已失效"
        problems.extend(f"{site}: {k}" for k in sorted(keys) if k not in locale)
    assert not problems, f"{code} 缺少动态调用点词条: {problems}"


def test_dynamic_sites_match_registry():
    """源码中出现的三元/f-string/hint_key 调用点必须都在白名单登记范围内。"""
    # 三元只允许出现在登记的两个模板里
    for path in sorted((WEB_DIR / "templates").glob("*.html")):
        if _TERNARY.search(path.read_text(encoding="utf-8")):
            assert path.name in TERNARY_KEY_FILES, f"未登记的三元键调用点: {path.name}"
    # hint_key 字面量 producer 只允许登记过的模块
    for path in sorted((PROJECT_ROOT / "lightshield").rglob("*.py")):
        if _HINT_KEY.search(path.read_text(encoding="utf-8")):
            rel = path.relative_to(PROJECT_ROOT / "lightshield").as_posix()
            assert rel in HINT_KEY_SOURCES, f"未登记的 hint_key 来源: {rel}"
    # f-string 前缀与既有动态前缀登记表保持一致
    assert set(FSTRING_KEY_PREFIXES) <= set(DYNAMIC_KEY_VARIANTS)
    for prefix, suffixes in FSTRING_KEY_PREFIXES.items():
        assert set(suffixes) <= set(DYNAMIC_KEY_VARIANTS[prefix])


# =============================================================================
# 反向验证加强：克隆真实 locale 文件 → 删键 → 走真实加载路径必须报缺
# =============================================================================


def _clone_locales(tmp_path: Path) -> Path:
    """把两份真实 locale 复制到临时目录（不动仓库文件）。"""
    clone = tmp_path / "locales"
    clone.mkdir()
    for code in ("zh-CN", "en-US"):
        (clone / f"{code}.json").write_bytes((LOCALES_DIR / f"{code}.json").read_bytes())
    return clone


def _load_clone(clone: Path, code: str) -> dict[str, str]:
    """用与生产相同的压平逻辑读取克隆文件。"""
    from tests.test_i18n_completeness import _flatten

    return _flatten(json.loads((clone / f"{code}.json").read_text(encoding="utf-8")))


def test_file_level_deleted_key_turns_gate_red(tmp_path, monkeypatch):
    """文件级删键：zh-CN 删一个模板在用的键 → 覆盖闸门必须红。"""
    clone = _clone_locales(tmp_path)
    static, dynamic = extract_keys(scan_targets())
    victim = sorted(static)[0]

    # 在克隆文件里删掉 victim（嵌套结构里逐层定位）
    data = json.loads((clone / "zh-CN.json").read_text(encoding="utf-8"))
    parts = victim.split(".")
    node = data
    for part in parts[:-1]:
        node = node[part]
    assert parts[-1] in node, f"victim {victim} 不在 locale 文件里，前提不成立"
    del node[parts[-1]]
    (clone / "zh-CN.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr("tests.test_i18n_completeness.LOCALES_DIR", clone)
    broken = load_locale("zh-CN")
    missing = missing_keys(static, dynamic, broken, DYNAMIC_KEY_VARIANTS)
    assert victim in missing, f"文件里删掉 {victim} 后闸门竟然没红"
    # 键集相等闸门同样必须红
    assert set(broken) != set(load_locale("en-US"))
    # en-US 未动，必须仍然全绿（证明红是删键导致，不是克隆过程损坏）
    assert missing_keys(static, dynamic, load_locale("en-US"), DYNAMIC_KEY_VARIANTS) == []


def test_file_level_deleted_dynamic_key_turns_gate_red(tmp_path, monkeypatch):
    """文件级删键：删掉动态调用点用到的键（report.sev_critical）→ 补充闸门必须红。"""
    clone = _clone_locales(tmp_path)
    victim = "report.sev_critical"
    data = json.loads((clone / "zh-CN.json").read_text(encoding="utf-8"))
    parts = victim.split(".")
    node = data
    for part in parts[:-1]:
        node = node[part]
    del node[parts[-1]]
    (clone / "zh-CN.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr("tests.test_i18n_completeness.LOCALES_DIR", clone)
    locale = load_locale("zh-CN")
    site_keys = collect_dynamic_site_keys()["severity_map"]
    assert victim in site_keys
    assert victim not in locale, "删键后仍能从文件读到，克隆加载路径失效"
