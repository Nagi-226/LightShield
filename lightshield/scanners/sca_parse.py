"""本地依赖与锁文件解析。

覆盖 Python 的 requirements.txt / pyproject.toml / poetry.lock，
以及 JS/TS 的 package.json / package-lock.json。只读解析，不改写用户文件。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REQ_LINE_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*(?:\[.*?\])?\s*([=<>!~]=?|===)?\s*([^;#\s]+)?")
_PINNED_EQ_RE = re.compile(r"^==\s*([A-Za-z0-9_.+\-]+)$")


@dataclass(frozen=True)
class DependencyRecord:
    """一条已解析的依赖记录。"""

    name: str
    version: str | None
    ecosystem: str
    source_file: str
    specifier: str = ""


def normalize_package_name(name: str, ecosystem: str) -> str:
    """规范化包名以便与漏洞索引匹配。"""
    value = name.strip()
    if ecosystem == "PyPI":
        return value.lower().replace("_", "-")
    return value.lower()


def discover_manifests(root: Path) -> list[Path]:
    """发现项目中的依赖清单与锁文件。"""
    names = (
        "requirements.txt",
        "pyproject.toml",
        "poetry.lock",
        "package.json",
        "package-lock.json",
    )
    found: list[Path] = []
    search_root = root if root.is_dir() else root.parent
    for name in names:
        direct = search_root / name
        if direct.is_file():
            found.append(direct)
    if root.is_file() and root.name in names and root not in found:
        found.append(root)
    return found


def parse_project_dependencies(root: Path) -> list[DependencyRecord]:
    """解析项目目录中的全部受支持清单。"""
    records: list[DependencyRecord] = []
    seen: set[tuple[str, str, str | None, str]] = set()
    for manifest in discover_manifests(root):
        for record in parse_manifest(manifest):
            key = (record.ecosystem, record.name, record.version, record.source_file)
            if key in seen:
                continue
            seen.add(key)
            records.append(record)
    return records


def parse_manifest(path: Path) -> list[DependencyRecord]:
    """按文件名分派解析器。"""
    name = path.name.lower()
    if name == "requirements.txt" or name.startswith("requirements"):
        return parse_requirements(path)
    if name == "pyproject.toml":
        return parse_pyproject(path)
    if name == "poetry.lock":
        return parse_poetry_lock(path)
    if name == "package.json":
        return parse_package_json(path)
    if name == "package-lock.json":
        return parse_package_lock(path)
    return []


def parse_requirements(path: Path, _depth: int = 0) -> list[DependencyRecord]:
    """解析 requirements.txt，支持有限深度的 -r 引用。"""
    records: list[DependencyRecord] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-r") or line.startswith("--requirement"):
            nested = _nested_requirement_path(path, line)
            if nested is not None and _depth < 3:
                records.extend(parse_requirements(nested, _depth=_depth + 1))
            continue
        if line.startswith("-"):
            continue
        record = _parse_requirement_line(line, str(path))
        if record is not None:
            records.append(record)
    return records


def _nested_requirement_path(base: Path, line: str) -> Path | None:
    """解析 -r 引用的相对路径。"""
    parts = line.replace("--requirement", "-r").split(None, 1)
    if len(parts) < 2:
        return None
    candidate = (base.parent / parts[1].strip()).resolve()
    if candidate.is_file():
        return candidate
    return None


def _parse_requirement_line(line: str, source_file: str) -> DependencyRecord | None:
    """解析单行 PEP 508 风格依赖。"""
    cleaned = line.split(";", 1)[0].strip()
    match = _REQ_LINE_RE.match(cleaned)
    if not match:
        return None
    name = normalize_package_name(match.group(1), "PyPI")
    operator = match.group(2) or ""
    version_token = match.group(3) or ""
    specifier = f"{operator}{version_token}".strip()
    version = version_token if operator in {"==", "==="} else _first_exact_or_lower_bound(specifier)
    return DependencyRecord(
        name=name,
        version=version,
        ecosystem="PyPI",
        source_file=source_file,
        specifier=specifier,
    )


def _first_exact_or_lower_bound(specifier: str) -> str | None:
    """从范围说明中提取可用于匹配的版本（精确值或下界）。"""
    if not specifier:
        return None
    pinned = _PINNED_EQ_RE.match(specifier.replace(" ", ""))
    if pinned:
        return pinned.group(1)
    lower = re.search(r">=\s*([A-Za-z0-9_.+\-]+)", specifier)
    if lower:
        return lower.group(1)
    bare = re.search(r"([0-9][A-Za-z0-9_.+\-]*)", specifier)
    if bare:
        return bare.group(1)
    return None


def parse_pyproject(path: Path) -> list[DependencyRecord]:
    """解析 pyproject.toml 中的 PEP 621 与 Poetry 依赖。"""
    data = load_toml(path)
    records: list[DependencyRecord] = []
    project_raw = data.get("project")
    project = project_raw if isinstance(project_raw, dict) else {}
    for item in project.get("dependencies") or []:
        record = _parse_requirement_line(str(item), str(path))
        if record is not None:
            records.append(record)
    optional = project.get("optional-dependencies") or {}
    if isinstance(optional, dict):
        for group_items in optional.values():
            if not isinstance(group_items, list):
                continue
            for item in group_items:
                record = _parse_requirement_line(str(item), str(path))
                if record is not None:
                    records.append(record)
    poetry = _nested_dict(data, "tool", "poetry")
    records.extend(_parse_poetry_dep_table(poetry.get("dependencies"), str(path)))
    groups_raw = poetry.get("group")
    groups = groups_raw if isinstance(groups_raw, dict) else {}
    for group in groups.values():
        if isinstance(group, dict):
            records.extend(_parse_poetry_dep_table(group.get("dependencies"), str(path)))
    return records


def _parse_poetry_dep_table(table: Any, source_file: str) -> list[DependencyRecord]:
    """解析 Poetry dependencies 表。"""
    records: list[DependencyRecord] = []
    if not isinstance(table, dict):
        return records
    for name, spec in table.items():
        if str(name).lower() == "python":
            continue
        specifier = _poetry_spec_to_string(spec)
        version = _first_exact_or_lower_bound(specifier.replace("^", ">=").replace("~", ">="))
        records.append(
            DependencyRecord(
                name=normalize_package_name(str(name), "PyPI"),
                version=version,
                ecosystem="PyPI",
                source_file=source_file,
                specifier=specifier,
            )
        )
    return records


def _poetry_spec_to_string(spec: Any) -> str:
    """将 Poetry 依赖说明转为字符串。"""
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        version = spec.get("version")
        if isinstance(version, str):
            return version
    return ""


def parse_poetry_lock(path: Path) -> list[DependencyRecord]:
    """解析 poetry.lock 中的精确版本。"""
    data = load_toml(path)
    records: list[DependencyRecord] = []
    packages = data.get("package")
    if not isinstance(packages, list):
        return records
    for item in packages:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        version = item.get("version")
        if not name or not version:
            continue
        records.append(
            DependencyRecord(
                name=normalize_package_name(str(name), "PyPI"),
                version=str(version),
                ecosystem="PyPI",
                source_file=str(path),
                specifier=f"=={version}",
            )
        )
    return records


def parse_package_json(path: Path) -> list[DependencyRecord]:
    """解析 package.json 的依赖字段。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    records: list[DependencyRecord] = []
    for field_name in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        block = data.get(field_name) or {}
        if not isinstance(block, dict):
            continue
        for name, spec in block.items():
            specifier = str(spec)
            version = _npm_version_from_spec(specifier)
            records.append(
                DependencyRecord(
                    name=normalize_package_name(str(name), "npm"),
                    version=version,
                    ecosystem="npm",
                    source_file=str(path),
                    specifier=specifier,
                )
            )
    return records


def parse_package_lock(path: Path) -> list[DependencyRecord]:
    """解析 package-lock.json（兼容 lockfileVersion 1/2/3）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    records: list[DependencyRecord] = []
    packages = data.get("packages")
    if isinstance(packages, dict):
        for pkg_path, meta in packages.items():
            if not pkg_path or not isinstance(meta, dict):
                continue
            name = meta.get("name") or pkg_path.split("node_modules/")[-1]
            version = meta.get("version")
            if not name or not version:
                continue
            records.append(
                DependencyRecord(
                    name=normalize_package_name(str(name), "npm"),
                    version=str(version),
                    ecosystem="npm",
                    source_file=str(path),
                    specifier=f"=={version}",
                )
            )
    dependencies = data.get("dependencies")
    if isinstance(dependencies, dict):
        records.extend(_parse_lock_v1_deps(dependencies, str(path)))
    return records


def _parse_lock_v1_deps(block: dict[str, Any], source_file: str) -> list[DependencyRecord]:
    """递归解析 lockfileVersion 1 的 dependencies 树。"""
    records: list[DependencyRecord] = []
    for name, meta in block.items():
        if not isinstance(meta, dict):
            continue
        version = meta.get("version")
        if version:
            records.append(
                DependencyRecord(
                    name=normalize_package_name(str(name), "npm"),
                    version=str(version),
                    ecosystem="npm",
                    source_file=source_file,
                    specifier=f"=={version}",
                )
            )
        nested = meta.get("dependencies")
        if isinstance(nested, dict):
            records.extend(_parse_lock_v1_deps(nested, source_file))
    return records


def _npm_version_from_spec(specifier: str) -> str | None:
    """从 npm 版本说明中提取可比较版本。"""
    value = specifier.strip()
    if not value or value in {"*", "latest"}:
        return None
    value = value.lstrip("^~>=<")
    value = value.split(" ", 1)[0]
    if re.match(r"^[0-9]", value):
        return value
    return None


def load_toml(path: Path) -> dict[str, Any]:
    """加载 TOML。优先使用标准库 tomllib，Python 3.10 回退到轻量解析器。"""
    loader = _stdlib_toml_loader()
    if loader is None:
        return parse_toml_lite(path)
    try:
        with path.open("rb") as handle:
            data = loader(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _stdlib_toml_loader() -> Any:
    """返回 tomllib.load；不可用时返回 None。"""
    try:
        import tomllib
    except ImportError:
        return None
    return tomllib.load



def parse_toml_lite(path: Path) -> dict[str, Any]:
    """轻量 TOML 子集解析，覆盖本模块需要的表、数组表与字符串。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    pending_key: str | None = None
    pending_items: list[str] = []

    def flush_array() -> None:
        nonlocal pending_key, pending_items
        if pending_key is not None:
            current[pending_key] = pending_items
        pending_key = None
        pending_items = []

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if pending_key is not None:
            if line.startswith("]"):
                flush_array()
                continue
            pending_items.extend(_quoted_strings(line))
            if "]" in line:
                flush_array()
            continue
        if line.startswith("[[") and line.endswith("]]"):
            flush_array()
            table_name = line[2:-2].strip()
            current = _ensure_array_table(root, table_name)
            continue
        if line.startswith("[") and line.endswith("]"):
            flush_array()
            table_name = line[1:-1].strip()
            current = _ensure_table(root, table_name)
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().strip('"')
        value = value.strip()
        if value.startswith("[") and not value.endswith("]"):
            pending_key = key
            pending_items = _quoted_strings(value)
            continue
        current[key] = _parse_toml_value(value)
    flush_array()
    return root


def _ensure_table(root: dict[str, Any], dotted: str) -> dict[str, Any]:
    """按点分路径创建嵌套表。"""
    node = root
    for part in dotted.split("."):
        existing = node.get(part)
        if not isinstance(existing, dict):
            existing = {}
            node[part] = existing
        node = existing
    return node


def _ensure_array_table(root: dict[str, Any], dotted: str) -> dict[str, Any]:
    """创建 [[array of tables]] 并返回最新一项。"""
    parts = dotted.split(".")
    node: Any = root
    for part in parts[:-1]:
        existing = node.get(part) if isinstance(node, dict) else None
        if not isinstance(existing, dict):
            existing = {}
            node[part] = existing
        node = existing
    last = parts[-1]
    bucket = node.get(last)
    if not isinstance(bucket, list):
        bucket = []
        node[last] = bucket
    item: dict[str, Any] = {}
    bucket.append(item)
    return item


def _parse_toml_value(value: str) -> Any:
    """解析 TOML 标量或单行数组。"""
    if value.startswith("[") and value.endswith("]"):
        return _quoted_strings(value)
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    if value.lower() in {"true", "false"}:
        return value.lower() == "true"
    return value


def _quoted_strings(text: str) -> list[str]:
    """提取文本中的引号字符串。"""
    return [first or second for first, second in re.findall(r'"([^"]+)"|\'([^\']+)\'', text)]


def _nested_dict(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    """按路径读取嵌套字典。"""
    node: Any = data
    for key in keys:
        if not isinstance(node, dict):
            return {}
        node = node.get(key)
    return node if isinstance(node, dict) else {}
