"""本地目录自检目标校验。

SCA 与密钥扫描针对用户自有项目目录，不走 IP/域名 R2 校验。
本模块只接受已存在的本地文件或目录，拒绝 URL 与空路径。
"""

from __future__ import annotations

from pathlib import Path

# 扫描时默认跳过的目录名
IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".tox",
        ".nox",
        "dist",
        "build",
        ".eggs",
        "site-packages",
        ".idea",
        ".vscode",
        "vendor",
        ".next",
        "coverage",
        "htmlcov",
        ".lightshield",
    }
)


def normalize_local_target(target: object) -> str:
    """将输入规范为去空白字符串。"""
    if not isinstance(target, str):
        return ""
    return target.strip()


def resolve_local_target(target: str) -> Path | None:
    """解析本地自检路径；非法或不存在时返回 None。"""
    value = normalize_local_target(target)
    if not value or "://" in value:
        return None
    try:
        path = Path(value).expanduser()
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return None
    if not resolved.exists():
        return None
    if not (resolved.is_dir() or resolved.is_file()):
        return None
    return resolved


def is_local_scan_target(target: str) -> bool:
    """判断目标是否为可扫描的本地文件或目录。"""
    return resolve_local_target(target) is not None


def iter_project_files(
    root: Path,
    *,
    max_file_bytes: int = 1_000_000,
    skip_binary: bool = True,
) -> list[Path]:
    """列出项目内可扫描文件，跳过忽略目录、超大文件与二进制。

    Args:
        root: 项目根目录或单个文件
        max_file_bytes: 单文件大小上限
        skip_binary: 是否跳过疑似二进制文件

    Returns:
        可扫描文件路径列表
    """
    if root.is_file():
        return [root] if _is_scannable_file(root, max_file_bytes, skip_binary) else []

    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in IGNORED_DIR_NAMES for part in path.parts):
            continue
        if _is_scannable_file(path, max_file_bytes, skip_binary):
            files.append(path)
    files.sort()
    return files


def _is_scannable_file(path: Path, max_file_bytes: int, skip_binary: bool) -> bool:
    """判断单个文件是否进入扫描。"""
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size <= 0 or size > max_file_bytes:
        return False
    return not (skip_binary and _looks_binary(path))


def _looks_binary(path: Path) -> bool:
    """通过扩展名与文件头判断是否为二进制。"""
    binary_suffixes = {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".7z",
        ".rar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".pyc",
        ".pyo",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".mp3",
        ".mp4",
        ".wasm",
        ".bin",
        ".class",
        ".o",
        ".a",
    }
    if path.suffix.lower() in binary_suffixes:
        return True
    try:
        with path.open("rb") as handle:
            chunk = handle.read(8192)
    except OSError:
        return True
    return b"\x00" in chunk
