"""记忆层接口（plan §13.9 / §13.10）。

记忆分四层：
- **情景记忆** episodic：只追加（INSERT no update/delete），对应 review_cards 等 6 表
- **工作记忆** working：Redis，当日状态 + 事件流，TTL 到次日 8:30
- **语义记忆** semantic：版本化（version + effective_from），对应 threshold_config 等
- **程序记忆** procedural：prompt / rule 版本表

接口统一为 async。Phase 0 提供 :class:`InMemoryMemoryStore`（测试/本地）；
:class:`PostgresMemoryStore` 在 ``postgres.py``。

硬边界（plan §0 协议 4）：情景记忆只追加不修改；徽章只能由验证 Agent 写入。
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, TypeVar

from kagent.contracts import (
    DeviationRecord,
    DivergenceFlag,
    JournalEntry,
    LLMCallRecord,
    ReviewCard,
    RiskVerdict,
    ScenarioPlan,
    SignalEvent,
    StructureHypothesis,
    VerificationResult,
)

if TYPE_CHECKING:
    from kagent.runtime.single_writer import SingleWriter

T = TypeVar("T")


class MemoryStore(ABC):
    """记忆层抽象接口。"""

    # ---------- 情景记忆：只追加 ----------
    @abstractmethod
    async def insert_review_card(self, card: ReviewCard) -> str: ...

    @abstractmethod
    async def insert_structure_hypothesis(self, hyp: StructureHypothesis) -> str: ...

    @abstractmethod
    async def insert_scenario_plan(self, plan: ScenarioPlan) -> str: ...

    @abstractmethod
    async def insert_verification(self, result: VerificationResult) -> str: ...

    @abstractmethod
    async def insert_risk_verdict(self, verdict: RiskVerdict) -> str: ...

    @abstractmethod
    async def insert_deviation(self, dev: DeviationRecord) -> str: ...

    @abstractmethod
    async def append_event(self, event: SignalEvent, trade_date: str = "") -> str: ...

    # 查询（只读，不修改已有记录）
    @abstractmethod
    async def get_review_card(self, card_id: str) -> ReviewCard | None: ...

    @abstractmethod
    async def list_structure_hypotheses(self, as_of: str) -> list[StructureHypothesis]: ...

    # ---------- 回放查询（D1 API 只读，plan §5.1）----------
    @abstractmethod
    async def list_scenario_plans(self, as_of: str) -> list[dict]:
        """按日期只读回放预案（不修改已有记录）。"""

    @abstractmethod
    async def list_verdicts(self, hypothesis_id: str) -> list[dict]:
        """按假设卡 id 只读回放三段验证汇总（任一阶段匹配即返回）。"""

    @abstractmethod
    async def list_review_cards(self, as_of: str) -> list[dict]:
        """按日期只读回放复盘卡。"""

    # ---------- 工作记忆：Redis TTL ----------
    @abstractmethod
    async def work_set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None: ...

    @abstractmethod
    async def work_get(self, key: str) -> Any | None: ...

    @abstractmethod
    async def work_delete(self, key: str) -> None: ...

    @abstractmethod
    async def work_stream_append(self, stream: str, entry: dict) -> str: ...

    @abstractmethod
    async def work_stream_range(self, stream: str, start: str, end: str) -> list[dict]: ...

    # ---------- 语义记忆：版本化 ----------
    @abstractmethod
    async def upsert_threshold(self, key: str, value: Any, version: str,
                               approved_by: str | None = None) -> None: ...

    @abstractmethod
    async def get_effective_threshold(self, key: str) -> Any | None: ...

    @abstractmethod
    async def list_threshold_versions(self, key: str) -> list[dict]: ...

    @abstractmethod
    async def pending_threshold_change(self, flag: DivergenceFlag) -> None: ...

    # ---------- 程序记忆 ----------
    @abstractmethod
    async def upsert_prompt(self, prompt_id: str, version: str, template: str,
                            schema: dict) -> None: ...

    @abstractmethod
    async def get_prompt(self, prompt_id: str, version: str) -> dict | None: ...

    @abstractmethod
    async def upsert_rule(self, rule_id: str, version: str, body: dict) -> None: ...

    # ---------- LLM 调用记录（§16.6 白盒）----------
    @abstractmethod
    async def record_llm_call(self, rec: LLMCallRecord) -> None: ...

    @abstractmethod
    async def record_journal(self, entry: JournalEntry) -> None: ...

    # ---------- 连接巡检（goal：PostgreSQL/Redis 连接与巡检）----------
    @abstractmethod
    async def health(self) -> dict[str, Any]:
        """返回连接健康状态：``{"store": str, "ok": bool, ...}``。

        成功返回 ``ok=True``；连接失效时抛异常（由调用方捕获标 degraded）。
        """


class InMemoryMemoryStore(MemoryStore):
    """进程内实现：用于本地运行与单元测试。

    情景记忆通过「不实现任何修改/删除方法」天然保证只追加——存储后不可变，
    查询只读。徽章写入受调用方（验证 Agent）约束。
    """

    def __init__(self, event_single_writer: SingleWriter | None = None) -> None:
        # 懒加载 single_writer（避免 kagent.runtime → api → memory.store 循环导入）
        from kagent.runtime.single_writer import SingleWriter

        self._episodic: dict[str, dict[str, Any]] = {}
        self._working: dict[str, Any] = {}
        self._work_ttl: dict[str, datetime] = {}
        self._semantic: dict[str, list[dict]] = {}   # key -> [版本记录...]（追加，取最新有效）
        self._procedural_prompts: dict[str, dict] = {}
        self._procedural_rules: dict[str, dict] = {}
        # D5 单写者：串行化 append_event，跨进程走 Redis（client），进程内走 asyncio 锁
        self._event_writer = event_single_writer or SingleWriter()

    @staticmethod
    def _uid(prefix: str) -> str:
        """唯一 ID：时间戳 + uuid4 后缀。

        仅靠 ``datetime.now()`` 微秒段不足以去重（本机紧循环中时钟分辨率粗，
        多次调用返回同一值），故追加 uuid4 后缀避免键碰撞丢数据。
        """
        return f"{prefix}-{datetime.now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}"

    # ---------- 情景记忆 ----------
    async def insert_review_card(self, card: ReviewCard) -> str:
        cid = card.model_dump().get("id") or self._uid("RC")
        self._episodic[f"RC:{cid}"] = card.model_dump()
        return cid

    async def insert_structure_hypothesis(self, hyp: StructureHypothesis) -> str:
        hid = hyp.model_dump().get("id") or self._uid("SH")
        self._episodic[f"SH:{hid}"] = hyp.model_dump()
        return hid

    async def insert_scenario_plan(self, plan: ScenarioPlan) -> str:
        pid = plan.model_dump().get("id") or self._uid("SP")
        self._episodic[f"SP:{pid}"] = plan.model_dump()
        return pid

    async def insert_verification(self, result: VerificationResult) -> str:
        # B4/002 双保险：written_by 白名单校验（徽章只能由验证 Agent 写入）
        from kagent.agents.badge import BadgeProjection
        for v in (result.auction, result.open30, result.intraday):
            if v is not None:
                BadgeProjection.check_writer(v.written_by)
        vid = result.model_dump().get("id") or self._uid("VV")
        self._episodic[f"VV:{vid}"] = result.model_dump()
        return vid

    async def insert_risk_verdict(self, verdict: RiskVerdict) -> str:
        rid = verdict.model_dump().get("id") or self._uid("RV")
        self._episodic[f"RV:{rid}"] = verdict.model_dump()
        return rid

    async def insert_deviation(self, dev: DeviationRecord) -> str:
        did = dev.model_dump().get("id") or self._uid("DV")
        self._episodic[f"DV:{did}"] = dev.model_dump()
        return did

    async def append_event(self, event: SignalEvent, trade_date: str = "") -> str:
        # D5 单写者：拿不到锁（Redis 被占用）→ 跳过，返回已有 event_id
        if not await self._event_writer.acquire(trade_date):
            return event.event_id
        try:
            eid = event.event_id
            # 幂等：同 event_id 只存一条（并发 10 写 → DB 只有 1 条）
            if f"EVT:{eid}" not in self._episodic:
                self._episodic[f"EVT:{eid}"] = event.model_dump()
            return eid
        finally:
            self._event_writer.release()

    async def get_review_card(self, card_id: str) -> ReviewCard | None:
        raw = self._episodic.get(f"RC:{card_id}")
        return ReviewCard(**raw) if raw else None

    async def list_structure_hypotheses(self, as_of: str) -> list[StructureHypothesis]:
        out: list[StructureHypothesis] = []
        for raw in self._episodic.values():
            if raw.get("as_of", "") <= as_of:
                out.append(StructureHypothesis(**raw))
        return out

    # ---------- 回放查询（D1 API 只读）----------
    async def list_scenario_plans(self, as_of: str) -> list[dict]:
        return [raw for k, raw in self._episodic.items()
                if k.startswith("SP:") and raw.get("date") == as_of]

    async def list_verdicts(self, hypothesis_id: str) -> list[dict]:
        out: list[dict] = []
        for raw in self._episodic.values():
            stages = (raw.get("auction"), raw.get("open30"), raw.get("intraday"))
            if any(v and v.get("hypothesis_id") == hypothesis_id for v in stages):
                out.append(raw)
        return out

    async def list_review_cards(self, as_of: str) -> list[dict]:
        return [raw for k, raw in self._episodic.items()
                if k.startswith("RC:") and raw.get("date") == as_of]

    # ---------- 工作记忆 ----------
    async def work_set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        self._working[key] = value
        if ttl_seconds is not None:
            self._work_ttl[key] = datetime.now() + timedelta(seconds=ttl_seconds)

    async def work_get(self, key: str) -> Any | None:
        exp = self._work_ttl.get(key)
        if exp and datetime.now() > exp:
            self._working.pop(key, None)
            self._work_ttl.pop(key, None)
            return None
        return self._working.get(key)

    async def work_delete(self, key: str) -> None:
        self._working.pop(key, None)
        self._work_ttl.pop(key, None)

    async def work_stream_append(self, stream: str, entry: dict) -> str:
        eid = f"{stream}-{len(self._working.get(stream, [])) + 1}"
        entry2 = dict(entry)
        entry2.setdefault("event_id", eid)
        self._working.setdefault(stream, []).append(entry2)
        return eid

    async def work_stream_range(self, stream: str, start: str, end: str) -> list[dict]:
        items = self._working.get(stream, [])
        return [e for e in items if start <= str(e.get("event_id", "")) <= end]

    # ---------- 语义记忆 ----------
    async def upsert_threshold(self, key: str, value: Any, version: str,
                               approved_by: str | None = None) -> None:
        self._semantic.setdefault(key, []).append({
            "key": key, "value": value, "version": version,
            "effective_from": datetime.now().isoformat(),
            "approved_by": approved_by,
        })

    async def get_effective_threshold(self, key: str) -> Any | None:
        versions = self._semantic.get(key)
        if not versions:
            return None
        return versions[-1]["value"]

    async def list_threshold_versions(self, key: str) -> list[dict]:
        return list(self._semantic.get(key, []))

    async def pending_threshold_change(self, flag: DivergenceFlag) -> None:
        self._working.setdefault("pending_threshold_changes", []).append(flag.model_dump())

    # ---------- 程序记忆 ----------
    async def upsert_prompt(self, prompt_id: str, version: str, template: str,
                            schema: dict) -> None:
        self._procedural_prompts[f"{prompt_id}@{version}"] = {
            "prompt_id": prompt_id, "version": version,
            "template": template, "schema": schema,
        }

    async def get_prompt(self, prompt_id: str, version: str) -> dict | None:
        return self._procedural_prompts.get(f"{prompt_id}@{version}")

    async def upsert_rule(self, rule_id: str, version: str, body: dict) -> None:
        self._procedural_rules[f"{rule_id}@{version}"] = {
            "rule_id": rule_id, "version": version, "body": body,
        }

    # ---------- LLM 记录 ----------
    async def record_llm_call(self, rec: LLMCallRecord) -> None:
        self._episodic[f"LLM:{rec.call_id}"] = rec.model_dump()

    async def record_journal(self, entry: JournalEntry) -> None:
        self._episodic[f"JL:{entry.session_id}-{uuid.uuid4().hex[:8]}"] = entry.model_dump()

    # ---------- 连接巡检 ----------
    async def health(self) -> dict[str, Any]:
        return {"store": "in_memory", "ok": True}
