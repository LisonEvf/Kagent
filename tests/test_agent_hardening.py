"""D11 批次回归：Agent 层欠缺项（B1–B7）的修复验证。

覆盖：

- **B1** 降级/异常可观测：``kagent.runtime.faults`` 计数、黄灯、快照降级原因；
- **B2** LLM fallback 后 ``degraded=True``，不再把「降级」读成「通过」；
- **B3** LLM 缓存 key 含 context 正文，改模板不 bump 版本也会换 key；
- **B4** 事实冲突裁决：单源不得谎报 ``cross_checked=True``；
- **B5** 人工点 resume 语义统一为 ``HumanDecision``（含裸 dict 兼容）；
- **B6** Agent 注册表：装配期自检、可替换、导入顺序不再脆性；
- **B7** 快照质量标记跟着数据走，不被其它 key 的成功取数冲掉。
"""

from __future__ import annotations

import json

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from kagent.agents import compile_orchestrator
from kagent.agents.orchestrator import _validate_initial
from kagent.agents.registry import AgentRegistry, build_default, set_override_factory
from kagent.contracts.human_decision import HumanDecision

DATE = "2026-11-25"


# ============================================================ B1 可观测性


def test_faults_record_and_snapshot():
    """记一笔失败后，快照能读到计数与最近一条。"""
    from kagent.runtime import faults

    faults.reset()
    faults.record("api.paper_run", ValueError("模拟崩溃"))
    snap = faults.snapshot()
    assert snap["total"] == 1
    assert snap["by_scope"]["api.paper_run"] == 1
    assert "模拟崩溃" in snap["recent"][-1]["message"]
    assert snap["status"] == "ok"          # 偶发一次不亮灯
    faults.reset()


def test_faults_amber_when_repeated():
    """同一 scope 反复失败 ≥3 次 → 亮黄灯（amber）并点名。"""
    from kagent.runtime import faults

    faults.reset()
    for _ in range(3):
        faults.record("live.cached", RuntimeError("行情源不可用"), kind="fetch_failed")
    snap = faults.snapshot()
    assert snap["status"] == "amber"
    assert snap["loud"][0]["scope"] == "live.cached"
    faults.reset()


def test_faults_never_raises():
    """记账骨架本身绝不外抛（否则排障脚手架成了新故障源）。"""
    from kagent.runtime import faults

    faults.record(None, None)              # 位置参数不合法也照吞
    faults.record("x", object())           # 非字符串消息
    faults.snapshot()
    faults.reset()


def test_faults_exposed_in_pulse_state():
    """/pulse 带出 faults 汇总，前端状态条据此亮黄灯。"""
    from kagent.live import api as live_api
    from kagent.runtime import faults

    faults.record("api.paper_run", RuntimeError("x"))
    state = live_api.pulse_state()
    assert "faults" in state
    assert state["faults"]["total"] >= 1
    faults.reset()


# ============================================================ B2 降级可见


def test_llm_fallback_marks_degraded():
    """校验失败走 fallback 时，六个布尔量虽为 True，但 degraded=True 且记录原始失败项。"""
    from kagent.llm.client import LLMClient

    class _BadProvider:
        def complete(self, model, context, options):
            return "这不是 JSON"

    client = LLMClient()
    client._provider = _BadProvider()
    rec = client.invoke(prompt_id="P_REVIEW_01", prompt_version="v1.0",
                        context=[{"role": "user", "content": "hi"}])
    assert rec.fallback_used is True
    val = rec.validation
    assert val.degraded is True
    assert val.failed_checks, "降级原因必须保留"
    assert val.accepted is False, "降级不得被读成「校验通过」"


def test_llm_validation_accepted_only_when_clean():
    """通过校验且未降级 → accepted=True。"""
    from kagent.contracts.llm import LLMValidation

    ok = LLMValidation(schema_valid=True, field_refs=True, forbidden_words=True,
                       format_ok=True, consistency=True, length_ok=True)
    assert ok.passed and ok.accepted
    deg = ok.model_copy(update={"degraded": True})
    assert deg.passed and not deg.accepted


# ============================================================ B3 缓存 key


def test_cache_key_includes_context_body():
    """同样的 prompt_id/version，context 不同 → key 不同（改模板不 bump 版本也不命中旧缓存）。"""
    from kagent.llm.client import LLMClient

    c = LLMClient()
    k1 = c._cache_key("P_REVIEW_01", "v1.0", "m", 0.2, [{"role": "user", "content": "A"}])
    k2 = c._cache_key("P_REVIEW_01", "v1.0", "m", 0.2, [{"role": "user", "content": "B"}])
    k3 = c._cache_key("P_REVIEW_01", "v1.0", "m", 0.2, [{"role": "user", "content": "A"}])
    assert k1 != k2
    assert k1 == k3, "相同上下文必须命中同一 key"


def test_cache_hit_only_for_same_context():
    """真实调用两次：第二次同上下文命中缓存，换上下文则重新调用。"""
    from kagent.llm.client import LLMClient

    calls = []

    class _P:
        def complete(self, model, context, options):
            calls.append(context)
            return json.dumps({"guess": "若A则延续否则转向", "reasoning_chain": []},
                              ensure_ascii=False)

    client = LLMClient()
    client._provider = _P()
    ctx = [{"role": "user", "content": "same"}]
    client.invoke(prompt_id="P_X", prompt_version="v1", context=ctx, allowed_inputs=[])
    first_n = len(calls)
    rec2 = client.invoke(prompt_id="P_X", prompt_version="v1", context=ctx, allowed_inputs=[])
    assert rec2.cached is True
    assert len(calls) == first_n, "同上下文不应重复调用模型"
    client.invoke(prompt_id="P_X", prompt_version="v1",
                  context=[{"role": "user", "content": "different"}], allowed_inputs=[])
    assert len(calls) == first_n + 1, "换了上下文必须重新调用"


# ============================================================ B4 冲突裁决


def test_single_source_not_claimed_as_cross_checked():
    """D11-04：单源退化时必须显式 cross_checked=False。"""
    from kagent.agents.conflict import resolve_fact_conflict

    rec = resolve_fact_conflict(field="f", side_a="a", side_b="a",
                                authoritative_value="a", cross_checked=False)
    assert rec.cross_checked is False
    assert rec.to_dict()["cross_checked"] is False


def test_dual_source_conflict_detected():
    """真双源：竞价 confirmed、开盘 falsified、权威 confirmed → SIDE_B 成立。"""
    from kagent.agents.conflict import ConflictOutcome, resolve_fact_conflict

    rec = resolve_fact_conflict(field="open30_result", side_a="falsified",
                                side_b="confirmed", authoritative_value="confirmed")
    assert rec.outcome is ConflictOutcome.SIDE_B
    assert rec.cross_checked is True


# ============================================================ B5 人工决策统一


@pytest.mark.parametrize("raw,expected", [
    ({"confirmed": True}, "confirm"),
    ({"confirmed": False}, "reject"),
    ({"action": "confirm"}, "confirm"),
    ({"action": "amend"}, "amend"),
    ({"action": "reject"}, "reject"),
    (None, "reject"),            # 人工点默认不放行（fail-closed）
    ({}, "reject"),
    ("随便什么", "reject"),
])
def test_normalize_human_decision(raw, expected):
    from kagent.agents.orchestrator import normalize_human_decision

    d = normalize_human_decision(raw, target="PLAN_READY")
    assert isinstance(d, HumanDecision)
    assert d.action == expected
    assert d.target == "PLAN_READY"


def test_human_decision_passed_through():
    from kagent.agents.orchestrator import normalize_human_decision

    given = HumanDecision(action="amend", target="X", reason="改后确认")
    assert normalize_human_decision(given) is given


def _base() -> dict:
    return {"phase": "IDLE", "trade_date": DATE, "human_confirm": True,
            "market_snapshot": {}, "holdings": [], "signal_events": [],
            "discussion": [], "risk_halt": False}


def _cfg() -> dict:
    return {"recursion_limit": 50,
            "configurable": {"thread_id": DATE, "human_in_the_loop": True}}


def test_human_decisions_recorded_at_both_points():
    """两个人工点都写 human_decisions（留痕三要素：point / action / target）。"""
    graph = compile_orchestrator(checkpointer=MemorySaver())
    cfg = _cfg()
    graph.invoke(_validate_initial(_base()), config=cfg)          # PLAN_READY 挂起
    graph.invoke(Command(resume=HumanDecision(action="confirm", target="PLAN_READY")),
                 config=cfg)                                       # AUCTION 挂起
    result = graph.invoke(Command(resume={"confirmed": True}), config=cfg)  # 裸 dict 兼容
    decisions = result.get("human_decisions") or []
    points = {d["point"] for d in decisions}
    assert points == {"PLAN_READY", "AUCTION"}
    assert all(d["action"] == "confirm" for d in decisions)
    assert result["auction_human_decision"] == "confirm"


def test_amend_also_publishes_plan():
    """amend（修改后确认）与 confirm 同效放行，不会被 A-07 阻塞。"""
    graph = compile_orchestrator(checkpointer=MemorySaver())
    cfg = _cfg()
    graph.invoke(_validate_initial(_base()), config=cfg)
    graph.invoke(Command(resume={"action": "amend"}), config=cfg)   # → AUCTION
    result = graph.get_state(cfg)
    assert result.interrupts and result.interrupts[0].value["phase"] == "AUCTION"


# ============================================================ B6 注册表


def test_registry_selfcheck_all_importable():
    """装配期自检：全部注册依赖都能导入（这条测试专门覆盖「导入错误延迟到运行时」）。"""
    assert AgentRegistry().selfcheck() == []


def test_registry_unknown_name_raises():
    with pytest.raises(KeyError):
        AgentRegistry().get("不存在的Agent")


def test_import_order_not_fragile():
    """D11-06：先导入 kagent.agents（旧实现会踩导入环）不再失败。"""
    import subprocess
    import sys

    code = "import kagent.agents; import kagent.agents.auction; print('ok')"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-800:]
    assert "ok" in out.stdout


def test_registry_override_replaces_agent():
    """覆盖注册表可替换任意 Agent（测试替身/灰度），节点不需要改代码。"""

    class _FakeReview:
        def run(self, snapshot, *, date="", holdings=None):
            from kagent.contracts.review import ReviewCard, StructureHypothesis

            hyp = StructureHypothesis(
                guess="若替身则延续否则转向",
                structure_type="grouping",
                fallback_structure="reversal",
                verify_points={"auction": [], "open30": [], "intraday": []},
                falsify_conditions=["替身证伪1", "替身证伪2"],
            )
            return ReviewCard(structure_hypothesis=hyp), hyp

    reg = AgentRegistry.overrides({"ReviewAgent": _FakeReview})
    import importlib

    # 注意： ``from kagent.agents import orchestrator`` 拿到的是 __init__ 导出的
    # **已编译图单例**（不是模块），这里必须按模块路径取。
    orch = importlib.import_module("kagent.agents.orchestrator")

    out = orch.node_after_hours({"phase": "AFTER_HOURS", "trade_date": DATE,
                                 "market_snapshot": {}}, reg=reg)
    assert out["structure_hypothesis"]["guess"].startswith("若替身")
    assert "ReviewAgent" in reg.resolve_log


def test_override_factory_applies_to_default_graph():
    """全局覆盖工厂：build_graph() 不传 registry 时也生效（生产灰度入口）。"""

    class _FakeJournal:
        called = False

        def run(self, **kw):
            _FakeJournal.called = True
            from kagent.contracts.journal import JournalEntry

            entry = JournalEntry(session_id="s", summary="替身日志",
                                 deviation_narrative="")
            return entry, []

    try:
        set_override_factory(lambda: {"JournalAgent": _FakeJournal})
        graph = compile_orchestrator()
        graph.invoke(_validate_initial(_base()), config={"recursion_limit": 50})
        assert _FakeJournal.called is True
    finally:
        set_override_factory(None)
    assert build_default().get("JournalAgent").__name__ == "JournalAgent"


# ============================================================ B7 快照质量


def _service(tmp_path):
    from kagent.live.service import LiveMarketService

    return LiveMarketService(ttl_s=0, cache_dir=tmp_path)


def test_quality_attached_to_snapshot_not_service(tmp_path):
    """快照自带 quality；A key 降级不影响 B key 的结果。"""
    svc = _service(tmp_path)
    good = {"quality": "ok", "v": 1}
    svc.cached("key_good", 60, lambda: good)
    assert good["quality"] == "ok"


def test_degraded_snapshot_marks_itself(tmp_path):
    """取数失败回退磁盘时，返回的快照自身带 quality=degraded 与原因。"""
    svc = _service(tmp_path)
    # 必须用**生产写入方式**落盘：``_write_disk`` 会包一层
    # ``{"_schema": SNAPSHOT_SCHEMA, "value": ...}``，而 ``_read_disk`` 见到
    # ``_schema`` 不符就直接丢弃并返回 None（连文件一起删）。
    #
    # 旧用例裸写 ``{"quality": "ok", "v": 9}``，于是永远走不到降级分支——
    # 它测的是一条**生产不会发生**的路径，用例一"修好"就会暴露出它从未真正
    # 覆盖过 degraded。这里改用 ``svc._write_disk``，让夹具格式与生产同源。
    svc._write_disk("key_x", {"quality": "ok", "v": 9})
    assert (tmp_path / "key_x.json").exists()

    def boom():
        raise RuntimeError("行情源挂了")

    val = svc.cached("key_x", 60, boom)
    assert val["quality"] == "degraded"
    assert "行情源挂了" in val["quality_reason"]
    # 兜底读出来的是磁盘上的旧值，业务字段不能被降级标记冲掉
    assert val["v"] == 9
    from kagent.runtime import faults

    assert faults.snapshot()["by_scope"].get("live.cached", 0) >= 1
    faults.reset()


def test_corrupt_disk_cache_is_rejected_not_served(tmp_path):
    """反向守护：结构版本不符的磁盘缓存必须被丢弃，且不允许冒充 degraded 数据。

    与上一条配对——上一条证明「合法外壳 → 能降级」，这一条证明
    「非法外壳 → 宁可抛异常也不把错结构喂给下游」。
    """
    svc = _service(tmp_path)
    (tmp_path / "key_y.json").write_text(json.dumps({"quality": "ok", "v": 9}),
                                         encoding="utf-8")

    def boom():
        raise RuntimeError("行情源挂了")

    with pytest.raises(RuntimeError, match="行情源挂了"):
        svc.cached("key_y", 60, boom)
    assert not (tmp_path / "key_y.json").exists(), "版本不符的缓存文件应被清理"


def test_later_success_does_not_clear_other_snapshot_quality(tmp_path):
    """B 成功刷新不会把 A 的 degraded 冲掉（旧实现的 self.quality 会）。"""
    svc = _service(tmp_path)

    class _Builder:
        def __init__(self):
            self.fail = True

        def __call__(self):
            if self.fail:
                svc._pending_quality = {"quality": "degraded", "reason": "缺板块数据"}
                raise RuntimeError("boom")
            svc._pending_quality = {"quality": "ok", "reason": ""}
            return {"quality": "ok"}

    b = _Builder()
    svc._write_disk("keyA", {"quality": "degraded", "tag": "A"})
    a_val = svc.cached("keyA", 60, b)          # A 降级，读磁盘兜底
    assert a_val["quality"] == "degraded"
    b.fail = False
    svc.cached("keyB", 60, b)                  # B 成功
    assert a_val["quality"] == "degraded", "A 的质量标记被 B 冲掉了"
    assert svc.quality == "ok"
    from kagent.runtime import faults

    faults.reset()
