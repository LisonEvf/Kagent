"""记忆层包（plan §13.9 / §13.10）。

记忆分四层：
- episodic（情景）：review_cards 等 6 表 + 追加式事件表，只追加
- working（工作）：Redis，当日状态 + 事件流，TTL 到次日 8:30
- semantic（语义）：threshold_config 等，版本化
- procedural（程序）：agent_prompts / rule_versions，版本化

统一接口 :class:`MemoryStore`。本地/测试用 :class:`InMemoryMemoryStore`，
生产用 :class:`PostgresMemoryStore`（情景+语义+程序）+ :class:`RedisMemoryStore`（工作）。
"""

from __future__ import annotations

from .store import InMemoryMemoryStore, MemoryStore

__all__ = ["MemoryStore", "InMemoryMemoryStore"]

try:  # 生产依赖，缺省不导入
    from .postgres_store import PostgresMemoryStore
    from .redis_store import RedisMemoryStore

    __all__ += ["PostgresMemoryStore", "RedisMemoryStore"]
except Exception as exc:  # noqa: BLE001 - 本地无 psycopg2/redis 时静默跳过
    from kagent.runtime import faults as _faults
    _faults.record('silent.memory.__init__:24', exc, kind="degraded")
