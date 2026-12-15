"""记忆层包（plan §13.9 / §13.10）。

记忆分四层：
- episodic（情景）：review_cards 等 6 表 + 追加式事件表，只追加
- working（工作）：Redis，当日状态 + 事件流，TTL 到次日 8:30
- semantic（语义）：threshold_config 等，版本化
- procedural（程序）：agent_prompts / rule_versions，版本化

统一接口 :class:`MemoryStore`；当前唯一实现是 :class:`InMemoryMemoryStore`。

D15-14：原 ``postgres_store.py`` / ``redis_store.py`` 是「生产用」的接口草稿
（含 7 处 ``NotImplementedError``），全仓零引用、本机也没有 PostgreSQL/Redis；
按 P1-5「要么接线、要么删除」的约定已删除（git 历史可找回）。要做持久化时
按 ``MemoryStore`` 接口重写即可，不必保留一个从未运行过的壳。
"""

from __future__ import annotations

from .store import InMemoryMemoryStore, MemoryStore

__all__ = ["MemoryStore", "InMemoryMemoryStore"]
