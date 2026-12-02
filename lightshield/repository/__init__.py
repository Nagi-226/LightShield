"""扫描结果持久化子包 — 为 v1.0 web 化预留的 Repository 抽象。

当前 (v0.0.20)：JSON 文件存储，单用户场景。
v1.0.0：SQLite 存储，Web Panel 多会话。
v2.0.0：PostgreSQL + Redis 缓存，SaaS 多租户。

切换方式：修改 config.py → repository_backend，调用方只依赖 ScanRepository 抽象。
"""

__all__ = ["ScanRepository", "JsonFileRepository", "SqliteRepository", "get_repository"]

# 这里必须有**实际导入**：`__all__` 只声明名字，不会把名字绑进模块命名空间。
# 曾经的坑：`__all__` 列了 `get_repository` 却没有对应 import，于是
#   from lightshield.repository import get_repository
# 直接 ImportError，而 `__all__` 看上去一切正常，排查时极易误判成"名字写错了"。
# `sqlite_repo` 仅依赖标准库 sqlite3，随包导入无额外开销。
from lightshield.repository.base import (  # noqa: E402
    JsonFileRepository,
    ScanRepository,
    get_repository,
)
from lightshield.repository.sqlite_repo import SqliteRepository  # noqa: E402
