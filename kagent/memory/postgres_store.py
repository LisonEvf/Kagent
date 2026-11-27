"""PostgreSQL 记忆层实现（plan §13.10 / §13.11）。

生产环境实现。情景记忆表只追加（INSERT-only，DDL 已约束无触发器 DELETE）。
工作记忆在 Redis 实现（见 redis_store.py）。语义记忆版本化，取
effective_from 最新有效版本。

注意：本模块仅在导入 psycopg2 失败时提供占位，保证 InMemory 实现可独立测试。
"""

from __future__ import annotations

from typing import Any

from .store import MemoryStore

try:  # psycopg2 为可选依赖
    import psycopg2
    import psycopg2.extras
    _HAS_PYPSycopg2 = True
except Exception:  # noqa: BLE001
    _HAS_PYPSycopg2 = False


class PostgresMemoryStore(MemoryStore):
    """PostgreSQL 实现。

    未安装 psycopg2 时，__init__ 抛 ImportError，引导用户安装或切 InMemory。
    """

    def __init__(self, database_url: str, redis_client: object | None = None) -> None:
        if not _HAS_PYPSycopg2:
            raise ImportError(
                "psycopg2 未安装，无法使用 PostgresMemoryStore。"
                "安装：pip install psycopg2-binary；或本地/测试用 InMemoryMemoryStore。"
            )
        self._url = database_url
        self._conn = None
        # D5 单写者：跨进程串行化 append_event（Redis SET NX PX 5000）
        from kagent.runtime.single_writer import SingleWriter
        self._event_writer = SingleWriter(client=redis_client)

    def _connect(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg2.connect(self._url)
        return self._conn

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
            self._conn = None

    # 情景记忆：只追加（INSERT-only）
    async def insert_review_card(self, card) -> str:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO review_cards
                   (id, session_id, as_of, verdict, structure_type,
                    reasoning_chain, rules_hit, prompt_id, prompt_version, parsed_output)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (card.id, card.session_id, card.as_of, card.verdict, card.structure_type,
                 card.reasoning_chain, card.rules_hit, card.prompt_id, card.prompt_version,
                 card.parsed_output),
            )
        conn.commit()
        return card.id

    async def insert_structure_hypothesis(self, hyp) -> str:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO structure_hypotheses
                   (id, session_id, as_of, guess, trigger_types, verify_points,
                    falsify_conditions, structure_type)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (hyp.id, hyp.session_id, hyp.as_of, hyp.guess, hyp.trigger_types,
                 hyp.verify_points, hyp.falsify_conditions, hyp.structure_type),
            )
        conn.commit()
        return hyp.id

    async def insert_scenario_plan(self, plan) -> str:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO scenario_plans
                   (id, session_id, as_of, scenarios, structure_hypothesis_ref, threshold_refs)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (plan.id, plan.session_id, plan.as_of, plan.scenarios,
                 plan.structure_hypothesis_ref, plan.threshold_refs),
            )
        conn.commit()
        return plan.id

    async def insert_verification(self, result) -> str:
        # B4/002 双保险：written_by 白名单校验（徽章只能由验证 Agent 写入）
        from kagent.agents.badge import BadgeProjection
        verdicts = (result.auction, result.open30, result.intraday)
        for v in verdicts:
            if v is not None:
                BadgeProjection.check_writer(v.written_by)
        conn = self._connect()
        with conn.cursor() as cur:
            for v in verdicts:
                if v is None:
                    continue
                cur.execute(
                    """INSERT INTO verification_verdicts
                       (id, session_id, as_of, hypothesis_id, stage, structure_type,
                        verdict, written_by, confirmed, falsified, pending,
                        matched_points, failed_points, evidence_refs, event_id)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (f"VV-{v.stage}-{v.hypothesis_id}", result.session_id, result.as_of,
                     v.hypothesis_id, v.stage, v.structure_type, v.result,
                     v.written_by, v.confirmed, v.falsified, v.pending,
                     v.matched_points, v.failed_points, v.evidence_refs, v.event_id),
                )
        conn.commit()
        return f"VV-{result.overall}"

    async def insert_risk_verdict(self, verdict) -> str:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO risk_verdicts
                   (id, session_id, as_of, passed, blocks, reasons)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (verdict.id, verdict.session_id, verdict.as_of, verdict.passed,
                 verdict.blocks, verdict.reasons),
            )
        conn.commit()
        return verdict.id

    async def insert_deviation(self, dev) -> str:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO deviation_records
                   (id, session_id, plan_scenario, actual_scenario, deviation, cause,
                    expected_verify, actual_verify, approved_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (dev.id, dev.session_id, dev.plan_scenario, dev.actual_scenario, dev.deviation,
                 dev.cause, dev.expected_verify, dev.actual_verify, dev.approved_by),
            )
        conn.commit()
        return dev.id

    async def append_event(self, event, trade_date: str = "") -> str:
        # D5 单写者：拿不到 Redis 锁（同日期被占用）→ 跳过（跨进程并发去重）
        if not await self._event_writer.acquire(trade_date):
            return event.event_id
        try:
            conn = self._connect()
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO signal_events
                       (id, agent_id, kind, conclusion, structure_type, verdict, code, sector, evidence)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (event.event_id, event.agent_id, event.kind, event.conclusion,
                     event.structure_type, event.verdict, event.code, event.sector, event.evidence),
                )
            conn.commit()
            return event.event_id
        finally:
            self._event_writer.release()

    async def get_review_card(self, card_id: str):
        conn = self._connect()
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM review_cards WHERE id = %s", (card_id,))
            row = cur.fetchone()
        return dict(row) if row else None

    async def list_structure_hypotheses(self, as_of: str):
        conn = self._connect()
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM structure_hypotheses WHERE as_of <= %s ORDER BY as_of",
                (as_of,),
            )
            return [dict(r) for r in cur.fetchall()]

    # 回放查询：D1 API 实现见 kagent.api（InMemory 见 store.py）；此处占位。
    async def list_scenario_plans(self, as_of: str):
        raise NotImplementedError("回放查询请使用 InMemory 实现或 D1 API 层")

    async def list_verdicts(self, hypothesis_id: str):
        raise NotImplementedError("回放查询请使用 InMemory 实现或 D1 API 层")

    async def list_review_cards(self, as_of: str):
        raise NotImplementedError("回放查询请使用 InMemory 实现或 D1 API 层")

    # 工作记忆：Redis 实现见 redis_store.py；此处抛 NotImplementedError
    async def work_set(self, key, value, ttl_seconds=None):
        raise NotImplementedError("工作记忆请使用 Redis 实现（kagent.memory.RedisMemoryStore）")

    async def work_get(self, key):
        raise NotImplementedError("工作记忆请使用 Redis 实现")

    async def work_delete(self, key):
        raise NotImplementedError("工作记忆请使用 Redis 实现")

    async def work_stream_append(self, stream, entry):
        raise NotImplementedError("工作记忆请使用 Redis 实现")

    async def work_stream_range(self, stream, start, end):
        raise NotImplementedError("工作记忆请使用 Redis 实现")

    # 语义记忆：版本化
    async def upsert_threshold(self, key, value, version, approved_by=None):
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO threshold_config (key, value, version, approved_by)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (key, version) DO UPDATE SET value = EXCLUDED.value""",
                (key, value, version, approved_by),
            )
        conn.commit()

    async def get_effective_threshold(self, key):
        conn = self._connect()
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT value FROM threshold_config WHERE key = %s
                   ORDER BY effective_from DESC LIMIT 1""",
                (key,),
            )
            row = cur.fetchone()
        return row["value"] if row else None

    async def list_threshold_versions(self, key):
        conn = self._connect()
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM threshold_config WHERE key = %s ORDER BY effective_from", (key,))
            return [dict(r) for r in cur.fetchall()]

    async def pending_threshold_change(self, flag):
        # 待人工确认的阈值变更：写入 deviation_records 或单独队列；此处记入 divergence_flags
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO divergence_flags
                   (id, target, observed, configured, gap_pct, direction, suggestion, confirmed)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (flag.id, flag.target, flag.observed, flag.configured, flag.gap_pct,
                 flag.direction, flag.suggestion, False),
            )
        conn.commit()

    # 程序记忆
    async def upsert_prompt(self, prompt_id, version, template, schema):
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_prompts (prompt_id, version, template, schema)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (prompt_id, version) DO UPDATE SET
                     template = EXCLUDED.template, schema = EXCLUDED.schema,
                     updated_at = now()""",
                (prompt_id, version, template, schema),
            )
        conn.commit()

    async def get_prompt(self, prompt_id, version):
        conn = self._connect()
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM agent_prompts WHERE prompt_id = %s AND version = %s",
                (prompt_id, version),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    async def upsert_rule(self, rule_id, version, body):
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO rule_versions (rule_id, version, body)
                   VALUES (%s,%s,%s)
                   ON CONFLICT (rule_id, version) DO UPDATE SET body = EXCLUDED.body,
                     updated_at = now()""",
                (rule_id, version, body),
            )
        conn.commit()

    async def record_llm_call(self, rec):
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO llm_calls
                   (id, agent_id, prompt_id, prompt_version, model, temperature, input_refs,
                    input_tokens, output_tokens, latency_ms, raw_response, parsed_output,
                    validation, fallback_used, cached)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (rec.call_id, rec.agent_id, rec.prompt_id, rec.prompt_version, rec.model,
                 rec.temperature, rec.input_refs, rec.input_tokens, rec.output_tokens,
                 rec.latency_ms, rec.raw_response, rec.parsed_output, rec.validation,
                 rec.fallback_used, rec.cached),
            )
        conn.commit()

    async def record_journal(self, entry):
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO journal_entries
                   (id, session_id, summary, deviation_narrative, cited_event_ids, verify_hit_rate)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (entry.id, entry.session_id, entry.summary, entry.deviation_narrative,
                 entry.cited_event_ids, entry.verify_hit_rate),
            )
        conn.commit()

    # ---------- 连接巡检 ----------
    async def health(self) -> dict[str, Any]:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return {"store": "postgres", "ok": True}
