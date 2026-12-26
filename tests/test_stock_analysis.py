"""个股单票分析（P_STOCK_01）测试。

覆盖四块：
1. 事实表与数字白名单（LLM 只能引用事实表里的数）；
2. 校验链的每一条失败路径（都必须降级，不能放行）；
3. 预算闸门（手动不受间隔限制，但仍受每小时/每日上限约束）；
4. 记忆落盘与回读、API 契约、以及"不新增下单接口"的红线。
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kagent.api.app import create_app
from kagent.api.event_bus import EventBus
from kagent.contracts.stock_analysis import StockAnalysis
from kagent.llm.providers import ProviderResult
from kagent.live import stock_analyst as sa_mod
from kagent.live import stock_memory
from kagent.live.stock_analyst import AnalysisBudget, StockAnalyst, validate_payload
from kagent.live.stock_facts import build_stock_facts
from kagent.memory.store import InMemoryMemoryStore

from tests.test_live_v2 import STOCK, make_snapshot

# ---------------------------------------------------------------- 夹具


@pytest.fixture(autouse=True)
def _isolate_memory(tmp_path, monkeypatch):
    """记忆文件隔离到临时目录（绝不写仓库 data/）。"""
    monkeypatch.setenv("KAGENT_STOCK_ANALYSIS_PATH", str(tmp_path / "stock_analysis.jsonl"))
    yield


class StubService:
    def __init__(self, stock=None, snap=None, raise_on_stock=False):
        self._stock = stock or STOCK
        self._snap = snap if snap is not None else make_snapshot()
        self.raise_on_stock = raise_on_stock

    def market_snapshot(self, force: bool = False) -> dict:
        return self._snap

    def stock(self, code: str) -> dict:
        if self.raise_on_stock:
            raise RuntimeError("opentdx 连接失败")
        return self._stock


class FakeProvider:
    """按顺序返回预设文本；用尽后重复最后一条。"""

    name = "fake"
    model = "fake-model"

    def __init__(self, *texts: str):
        self._texts = list(texts) or [""]
        self.calls = 0

    def complete(self, messages, **kw):
        text = self._texts[min(self.calls, len(self._texts) - 1)]
        self.calls += 1
        return ProviderResult(text=text, model=self.model, provider="fake", latency_ms=12)


BASE_PAYLOAD = {
    "action": "watch",
    "confidence": 0.62,
    "p_bull": 0.58,
    "verdict": "位置偏高，暂不介入，等回踩 MA20 确认",
    "structure": "现价 516.15 位于区间 100% 分位",
    "divergence": "上涨段 MACD 面积未见萎缩，无顶背驰",
    "buy_sell_point": "三类买点区域（回调不进中枢）",
    "sentiment": "结构为情绪高潮，涨停 534 家",
    "money": "主力净流入 +39.63 亿",
    "pattern": "高位放量，尚未出现明确出货信号",
    "bull_factors": ["主力净流入 +39.63 亿"],
    "bear_factors": ["位于区间高位"],
    "judgement": "多头资金真实流入，但位置偏高，等回踩确认再考虑",
    "plan": {"entry": "回踩不破 MA20 再介入", "target_price": 560.0,
             "stop_loss": 470.0, "rrr": 0.95, "kelly_pct": 5.0,
             "size_reason": "位置偏高，先用小仓位试探"},
    "dont_do": ["不追高", "不在区间顶部加仓"],
    "reason": "结构资金同时支持但位置偏高",
    "falsify": ["跌破 MA20", "主力净额转负"],
}


def payload(**over) -> str:
    return json.dumps({**BASE_PAYLOAD, **over}, ensure_ascii=False)


def make_analyst(*texts: str, service=None, budget=None) -> StockAnalyst:
    return StockAnalyst(service=service or StubService(),
                        provider=FakeProvider(*texts), budget=budget)


# ---------------------------------------------------------------- 事实表


def test_facts_cover_quote_kline_market():
    sheet = build_stock_facts(STOCK, make_snapshot(), None,
                              as_of="2026-11-27", collected_at="2026-11-29T18:00")
    text = sheet.text
    assert "516.15" in text                 # 现价
    assert "情绪高潮" in text               # 结构类型（规则给定）
    assert "非持仓标的" in text
    fields = {r.field for r in sheet.refs}
    assert {"close", "amount_yi", "main_net_yi", "structure"} <= fields


def _stock_with_bars(n: int) -> dict:
    """构造 n 根日 K 的个股（用于验证 MA5/10/20 需要足够历史）。"""
    bars = [{"d": f"2026-11-{i + 1:02d}", "o": 100 + i, "h": 101 + i, "l": 99 + i,
             "c": 100 + i, "v": 1_000_000.0, "amt": 1e8, "turnover": 1.0}
            for i in range(min(n, 28))]
    return {**STOCK, "kline": bars,
            "quote": {**STOCK["quote"], "close": float(bars[-1]["c"])}}


def test_facts_emit_ma_only_with_enough_bars():
    """均线是派生的：历史不足就不该编一条出来（这正是"不猜"的口径）。"""
    ma_fields = lambda sheet: [r for r in sheet.refs if r.field in ("ma5", "ma10", "ma20")]

    short = build_stock_facts(_stock_with_bars(2), make_snapshot(), None, as_of="2026-11-27")
    assert "MA20" not in short.text
    assert ma_fields(short) == []

    full = build_stock_facts(_stock_with_bars(28), make_snapshot(), None, as_of="2026-11-27")
    assert "MA20" in full.text
    assert {r.field for r in ma_fields(full)} == {"ma5", "ma10", "ma20"}


def test_facts_include_holding_when_present():
    holding = {"code": "300308", "name": "中际旭创", "cost": 400.0,
               "shares": 100, "bought_at": "2026-11-20"}
    sheet = build_stock_facts(STOCK, make_snapshot(), holding, as_of="2026-11-27")
    assert "持有 100 股" in sheet.text
    assert "400.000" in sheet.text
    assert "cost" in {r.field for r in sheet.refs}


def test_facts_survive_missing_market_snapshot():
    """市场快照缺失不能炸——只降级市场段。"""
    sheet = build_stock_facts(STOCK, {}, None, as_of="2026-11-27")
    assert "市场快照不可用" in sheet.text
    assert "516.15" in sheet.text


def test_allowed_numbers_blocks_fabrication():
    """白名单的核心：事实表外的数字必须被判为编造。"""
    from kagent.live.narrator import check_numbers

    sheet = build_stock_facts(STOCK, make_snapshot(), None, as_of="2026-11-27")
    ok, _ = check_numbers(["现价 516.15，主力净流入 +39.63 亿"], sheet.allowed)
    assert ok is True
    ok2, bad = check_numbers(["主力净流入 88.88 亿"], sheet.allowed)
    assert ok2 is False and "88.88" in bad


# ---------------------------------------------------------------- 校验链


@pytest.mark.parametrize(
    "payload_text,expect",
    [
        (payload(money="主力净流入 88.88 亿"), "数字"),
        (payload(action="buy_now"), "action"),
        (payload(falsify=[]), "falsify"),
        (payload(reason="必涨，稳赚"), "禁止词"),
        (payload(confidence=1.7), "confidence"),
        # 从「不是 JSON」改成「拒答」：模型只回一句"无法分析"属于拒答，
        # 修法是换模型；而格式问题才要改提示词。混成一句会把排查方向带偏。
        ("抱歉，我无法分析。", "拒答"),
        ('{"action":"watch","confidence":0.6,"struct', "截断"),
    ],
)
def test_every_invalid_output_degrades(payload_text: str, expect: str):
    """七种坏输出都必须降级，且原因可读。**放行任何一条都是真 bug。**"""
    a = make_analyst(payload_text, payload_text)   # 两次都给坏输出
    r = a.analyze("300308")
    assert r.source == "rules"
    assert r.fallback_used is True
    assert r.failed_checks, "降级必须写明原因"
    assert expect in r.failed_checks[0]
    # 降级版本同样可证伪、同样有事实溯源
    assert r.falsify
    assert r.facts


def test_valid_output_is_accepted_and_retry_not_needed():
    a = make_analyst(payload())
    r = a.analyze("300308")
    assert r.source == "llm"
    assert r.fallback_used is False
    assert r.action == "watch"
    assert r.confidence == pytest.approx(0.62)
    assert a.provider().calls == 1
    assert r.model == "fake-model"


def test_first_bad_then_good_retries_once():
    """第一次不合格、第二次合格 → 采信第二次（与 LLMClient 的重试口径一致）。"""
    a = make_analyst("not json", payload())
    r = a.analyze("300308")
    assert r.source == "llm"
    assert a.provider().calls == 2


def test_illegal_action_never_reaches_contract():
    """回归：曾经把非法 action 当成合法结果返回，直到 pydantic 才炸。"""
    a = make_analyst(payload(action="buy_now"), payload(action="buy_now"))
    r = a.analyze("300308")
    assert r.source == "rules"
    assert r.action == "watch"          # 降级后的保守动作
    StockAnalysis(**r.to_dict())        # 契约层再验一次，必须能构造


def test_validate_payload_normalises_action_on_error():
    clean, errs = validate_payload({**BASE_PAYLOAD, "action": "BUY_NOW"},
                                   {"516.15", "100", "534", "39.63"})
    assert any("action" in e for e in errs)
    assert clean["action"] == "watch"


# ---------------------------------------------------------------- 取数失败


def test_stock_fetch_failure_returns_rules_not_raise():
    a = make_analyst(payload(), service=StubService(raise_on_stock=True))
    r = a.analyze("300308")
    assert r.source == "rules"
    assert "个股行情不可用" in r.failed_checks[0]
    assert r.falsify


def test_empty_code_is_safe():
    a = make_analyst(payload())
    r = a.analyze("")
    assert r.source == "rules"
    assert "代码为空" in r.failed_checks[0]


def test_offline_provider_degrades_explicitly():
    class Offline:
        name = "offline"
        model = ""

    a = StockAnalyst(service=StubService(), provider=Offline())
    r = a.analyze("300308")
    assert r.source == "rules"
    assert "offline" in r.failed_checks[0]


# ---------------------------------------------------------------- 预算闸门


def test_manual_trigger_skips_interval_but_auto_does_not():
    budget = AnalysisBudget()
    a = StockAnalyst(service=StubService(), provider=FakeProvider(payload()), budget=budget)

    r1 = a.analyze("300308", trigger="manual")
    assert r1.source == "llm"

    # 自动触发：受 300s 间隔约束 → 降级且说明原因
    r2 = a.analyze("300308", trigger="watch")
    assert r2.source == "rules"
    assert "不足" in r2.failed_checks[0]

    # 手动触发：不受间隔限制
    r3 = a.analyze("300308", trigger="manual")
    assert r3.source == "llm"


def test_hourly_budget_still_caps_manual(monkeypatch):
    """手动可以绕过"同标间隔"，但**不能**绕过全局每小时上限。"""
    monkeypatch.setattr(sa_mod, "threshold_config",
                        lambda k, d=None: 2 if k == "stock_analysis.hourly_budget" else d)
    budget = AnalysisBudget()
    a = StockAnalyst(service=StubService(), provider=FakeProvider(payload()), budget=budget)
    assert a.analyze("300308", trigger="manual").source == "llm"
    assert a.analyze("300308", trigger="manual").source == "llm"
    third = a.analyze("300308", trigger="manual")
    assert third.source == "rules"
    assert "每小时上限" in third.failed_checks[0]


def test_daily_budget_caps(monkeypatch):
    monkeypatch.setattr(sa_mod, "threshold_config",
                        lambda k, d=None: 1 if k == "stock_analysis.daily_budget" else d)
    a = StockAnalyst(service=StubService(), provider=FakeProvider(payload()))
    assert a.analyze("300308", trigger="manual").source == "llm"
    second = a.analyze("300308", trigger="manual")
    assert second.source == "rules"
    assert "每日上限" in second.failed_checks[0]


# ---------------------------------------------------------------- 记忆


def test_memory_append_and_read_back():
    a = make_analyst(payload())
    r = a.analyze("300308")
    stock_memory.append(r)

    assert stock_memory.count() == 1
    latest = stock_memory.latest("300308")
    assert latest is not None and latest["action"] == "watch"
    assert stock_memory.for_code("300308")[0]["code"] == "300308"
    assert stock_memory.latest("000001") is None


def test_history_lines_feed_next_prompt():
    a = make_analyst(payload())
    r = a.analyze("300308")
    stock_memory.append(r)

    lines = stock_memory.history_lines("300308")
    assert lines and "动作=watch" in lines[0]
    # 只回灌结构化短行，不回灌整段 reason（控制白名单污染面）
    assert "结构资金同时支持" not in "".join(lines)


def test_memory_tolerates_corrupt_lines():
    p = stock_memory._path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"code":"300308","action":"watch"}\n{坏行\n', encoding="utf-8")
    assert stock_memory.count() == 1        # 坏行跳过，不整体报错


def test_facts_include_history_section():
    stock_memory.append({"id": "SA-1", "code": "300308", "action": "avoid",
                         "confidence": 0.7, "at": "2026-11-28T10:00:00",
                         "source": "llm", "falsify": ["跌破 MA20"]})
    a = make_analyst(payload())
    r = a.analyze("300308")
    assert "近期结论" in "\n".join(r.facts_text)


# ---------------------------------------------------------------- API


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from kagent.live import api as live_api

    monkeypatch.setattr(live_api, "_service", StubService())
    live_api._cache.clear()
    app: FastAPI = create_app(InMemoryMemoryStore(), EventBus())
    return TestClient(app)


def _poll_job(client: TestClient, code: str, timeout_s: float = 5.0) -> dict:
    """轮询后台作业直到 done（POST 是异步的，返回 job_id 而非结果）。"""
    import time as _t

    deadline = _t.time() + timeout_s
    while _t.time() < deadline:
        r = client.get(f"/api/v2/stock/{code}/analysis/job").json()
        if r.get("state") == "done":
            return r
        _t.sleep(0.02)
    raise AssertionError(f"分析作业超时未完成：{r}")


def test_api_stock_analysis_endpoint(client: TestClient, monkeypatch):
    """POST 触发分析 → 后台跑 → 落盘 → GET latest 读回。"""
    import kagent.live.api_stock_analysis as api_sa

    monkeypatch.setattr(api_sa, "get_analyst", lambda: make_analyst(payload()))

    r = client.post("/api/v2/stock/300308/analysis")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["job_id"]

    job = _poll_job(client, "300308")
    assert job["ok"] is True
    assert job["analysis"]["source"] == "llm"
    assert job["analysis"]["code"] == "300308"

    latest = client.get("/api/v2/stock/300308/analysis/latest").json()
    assert latest["state"] == "done"
    assert latest["analysis"]["id"] == job["analysis"]["id"]

    hist = client.get("/api/v2/stock/300308/analysis?n=5").json()
    assert hist["n"] >= 1


def test_api_analysis_degrades_with_200_not_500(client: TestClient, monkeypatch):
    """LLM 不可用时接口仍返回 200 + 规则兜底（不能让面板空白）。"""
    import kagent.live.api_stock_analysis as api_sa

    monkeypatch.setattr(api_sa, "get_analyst",
                        lambda: StockAnalyst(service=StubService(raise_on_stock=True),
                                             provider=FakeProvider(payload())))
    r = client.post("/api/v2/stock/300308/analysis")
    assert r.status_code == 200
    job = _poll_job(client, "300308")
    assert job["analysis"]["source"] == "rules"


def test_api_analysis_has_no_order_endpoint(client: TestClient):
    """红线：单票分析不引入任何下单接口。"""
    paths = {route.path for route in client.app.routes}
    for forbidden in ("/orders", "/order", "/trade", "/api/v2/order"):
        assert forbidden not in paths


# ---------------------------------------------------------------- 长等待 / 长上下文


def test_timeout_follows_global_by_default(monkeypatch):
    """默认跟随全局 llm_request_timeout_s（不再写死）。"""
    from kagent.config import settings

    monkeypatch.setattr(settings, "llm_request_timeout_s", 240.0)
    assert StockAnalyst()._effective_timeout() == pytest.approx(240.0)


def test_timeout_can_be_overridden_per_analysis(monkeypatch):
    """单票分析可单独设超时，且 provider 与报错口径一致。"""
    from kagent.rules.thresholds import upsert_threshold_config
    from kagent.llm import settings_store

    # 需要真实 provider（offline 没有 timeout 属性），所以给一份带 key 的配置
    settings_store.save_override({
        "llm_provider": "openai", "llm_base_url": "http://127.0.0.1:9999/v1",
        "llm_api_key": "test-key", "llm_model": "test-model",
    })
    upsert_threshold_config("stock_analysis.timeout_s", 45.0)
    a = StockAnalyst()
    assert a._effective_timeout() == pytest.approx(45.0)
    prov = a._build_provider()
    assert getattr(prov, "timeout", None) == pytest.approx(45.0), \
        f"provider 没拿到单票覆盖值：{prov!r}"


def test_output_budget_not_stuck_at_900(monkeypatch):
    """回归：曾经写死 900，而全局是 4000 —— 推理模型思考写满后 content 为空。"""
    from kagent.config import settings

    monkeypatch.setattr(settings, "llm_max_output_tokens", 4000)
    assert StockAnalyst()._output_budget() == 4000


def test_output_budget_uses_runtime_override():
    """UI 的运行时覆盖必须生效，不能被启动时静态 settings 的 16000 盖掉。"""
    from kagent.llm import settings_store

    settings_store.save_override({"llm_max_output_tokens": 4321})
    assert StockAnalyst()._output_budget() == 4321


@pytest.fixture(autouse=True)
def _no_network_layers(monkeypatch):
    """测试绝不访问 openkph 网络。

    ``build_stock_facts`` 默认会拉三层资金数据；测试里必须关掉，
    否则单测会变成 25 秒的慢测试且依赖外网（离线 CI 直接红）。
    需要验证三层数据的用例请显式注入 ``FakeLayers``。
    """
    from kagent.live import openkph_source

    monkeypatch.setattr(openkph_source, "fetch_flow_layers",
                        lambda *a, **k: openkph_source.FlowLayers(
                            available=False, reason="test: network disabled"))
    yield


@pytest.fixture(autouse=True)
def _isolate_llm_settings(tmp_path, monkeypatch):
    """隔离 LLM 运行时覆盖文件。

    ``KAGENT_LLM_SETTINGS`` 若指向真实的 data/settings/llm.json，
    里面用户配的 llm_request_timeout_s 会盖掉测试里 monkeypatch 的全局值，
    让"跟随全局"的断言变得不可靠。
    """
    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "llm_isolated.json"))
    from kagent.rules.thresholds import reset_threshold_config

    reset_threshold_config()
    yield
    reset_threshold_config()


def test_wait_budget_exceeds_timeout_times_retries(monkeypatch):
    """前端等待必须 > 后端超时 × 重试次数，否则前端先放弃、后台还在跑。"""
    from kagent.config import settings
    from kagent.live.api_stock_analysis import wait_budget_s

    monkeypatch.setattr(settings, "llm_request_timeout_s", 120.0)
    budget = wait_budget_s()
    assert budget > 120.0 * 2, f"等待预算 {budget}s 不足以覆盖两次 {120.0}s 超时"


def test_timeout_failure_does_not_retry(monkeypatch):
    """超时重试无意义：把超时调大后，两次重试会让用户白等一个完整周期。"""
    from kagent.llm.providers import ProviderError

    class TimeoutProvider:
        name = "openai"
        model = "slow"

        def __init__(self):
            self.calls = 0

        def complete(self, messages, **kw):
            self.calls += 1
            raise ProviderError("openai 超时（120s）：模型未在预算内返回")

    prov = TimeoutProvider()
    a = StockAnalyst(service=StubService(), provider=prov)
    r = a.analyze("300308")
    assert r.source == "rules"
    assert prov.calls == 1, "超时不该重试（重试只会让用户再等一个完整超时周期）"
    assert "超时" in r.failed_checks[0]


def test_kline_depth_is_configurable():
    """上下文深度可配：拉长能看到更多 K 线行。"""
    from kagent.live import stock_facts
    from kagent.rules.thresholds import upsert_threshold_config

    stock = _stock_with_bars(28)
    upsert_threshold_config("stock_analysis.kline_lines", 5)
    sheet5 = stock_facts.build_stock_facts(stock, {}, None, as_of="2026-11-27")
    rows5 = sum(1 for line in sheet5.lines if " 开" in line)

    upsert_threshold_config("stock_analysis.kline_lines", 20)
    sheet20 = stock_facts.build_stock_facts(stock, {}, None, as_of="2026-11-27")
    rows20 = sum(1 for line in sheet20.lines if " 开" in line)

    assert rows5 == 5
    assert rows20 == 20
    assert rows20 > rows5


def test_volume_ratio_fact_present():
    """量能对比是整理/突破判定的关键输入，必须进事实表（且可回溯）。"""
    from kagent.live.stock_facts import build_stock_facts

    sheet = build_stock_facts(_stock_with_bars(28), {}, None, as_of="2026-11-27")
    assert "vol_vs_ma5" in {r.field for r in sheet.refs}
    assert "倍" in sheet.text


def _base_allowed() -> set:
    """BASE_PAYLOAD 里出现的全部数字（替换 reason 后仍要能通过白名单）。"""
    from kagent.live.narrator import build_allowed_numbers

    fields = [str(BASE_PAYLOAD[k]) for k in
              ("structure", "sentiment", "money", "reason")] + list(BASE_PAYLOAD["falsify"])
    return build_allowed_numbers(fields)


@pytest.mark.parametrize("phrase", [
    "当前涨幅已高，不适合追高",
    "不建议抄底，等右侧确认",
    "避免满仓过夜",
    "若跌破止损应清仓离场",
])
def test_legitimate_analysis_phrasing_is_not_blocked(phrase: str):
    """回归：把「追高/抄底/满仓/清仓」当禁止词会误伤正常分析。

    系统自己的铁律就是「涨幅超 10% 不追（追高）」——模型按铁律说
    「不适合追高」是**正确**的分析。早期版本把它判成违规，
    结果合法的 LLM 结论被静默降级，用户只看到"降级"而不知原因。
    """
    clean, errs = validate_payload({**BASE_PAYLOAD, "reason": phrase}, _base_allowed())
    assert errs == [], f"合法表述被拦截：{phrase} -> {errs}"


@pytest.mark.parametrize("phrase", ["后市必涨", "稳赚不赔", "绝对安全", "零风险套利"])
def test_genuinely_unfalsifiable_phrasing_is_blocked(phrase: str):
    """真正该拦的是不可证伪的煽动性表述。"""
    _, errs = validate_payload({**BASE_PAYLOAD, "reason": phrase}, _base_allowed())
    assert any("禁止词" in e for e in errs), f"应被拦截：{phrase}"

# ---------------------------------------------------------------- v2：放开主观判断


def test_target_and_stop_are_not_whitelisted():
    """v1 用白名单校验**所有**数字，导致模型说不出"目标位 1650"。

    v2 区分：正文引用必须来自事实表，但 plan 里的预期值完全放开。
    """
    allowed = _base_allowed()
    assert "560" not in allowed and "470" not in allowed      # 确认测试前提
    _, errs = validate_payload(BASE_PAYLOAD, allowed, close=516.15)
    assert errs == [], f"预期值不该被白名单拦截：{errs}"


def test_derived_numbers_allowed_in_body():
    """基于事实的**推算**（偏离度、倍数）应放行，不能当成编造。

    用真实事实表（含昨收 430.18 / 现价 516.15），验证"两数相减算出涨幅"不被拦。
    """
    from kagent.live.stock_facts import build_stock_facts

    sheet = build_stock_facts(STOCK, make_snapshot(), None, as_of="2026-11-27")
    clean, errs = validate_payload(
        {**BASE_PAYLOAD, "structure": "现价 516.15 比昨收 430.18 高 19.98%"}, sheet.allowed)
    assert errs == [], f"推算被误拦：{errs}"


def test_fabricated_number_still_blocked():
    """编造盘面数据仍要拦——这是底线，不因放开主观判断而放松。"""
    _, errs = validate_payload({**BASE_PAYLOAD, "money": "主力净流入 88.88 亿"}, _base_allowed())
    assert any("编造" in e for e in errs)


def test_plan_target_must_be_above_close_for_buy():
    """一致性校验：做多计划的目标位必须高于现价（这是**判断自洽**，比白名单更有价值）。"""
    bad = {**BASE_PAYLOAD, "action": "buy",
           "plan": {**BASE_PAYLOAD["plan"], "target_price": 400.0}}
    _, errs = validate_payload(bad, _base_allowed(), close=516.15)
    assert any("目标位" in e for e in errs)


def test_plan_stop_must_be_below_close():
    bad = {**BASE_PAYLOAD, "plan": {**BASE_PAYLOAD["plan"], "stop_loss": 600.0}}
    _, errs = validate_payload(bad, _base_allowed(), close=516.15)
    assert any("止损位" in e for e in errs)


def test_buy_requires_consistent_bull_probability():
    bad = {**BASE_PAYLOAD, "action": "buy", "p_bull": 0.2}
    _, errs = validate_payload(bad, _base_allowed(), close=516.15)
    assert any("p_bull" in e for e in errs)


def test_judgement_is_required():
    """judgement 是核心主观输出，空了说明模型没做权衡。"""
    no_judge = {k: v for k, v in BASE_PAYLOAD.items() if k != "judgement"}
    _, errs = validate_payload(no_judge, _base_allowed(), close=516.15)
    assert any("judgement" in e for e in errs)


def test_bull_bear_factors_parsed():
    clean, errs = validate_payload(BASE_PAYLOAD, _base_allowed(), close=516.15)
    assert errs == []
    assert clean["bull_factors"] == ["主力净流入 +39.63 亿"]
    assert clean["bear_factors"] == ["位于区间高位"]


def test_kelly_pct_normalises_fraction_to_percent():
    """仓位既可给 0.05 也可给 5，统一成百分数。"""
    p = {**BASE_PAYLOAD, "plan": {**BASE_PAYLOAD["plan"], "kelly_pct": 0.05}}
    clean, _ = validate_payload(p, _base_allowed(), close=516.15)
    assert clean["plan"]["kelly_pct"] == pytest.approx(5.0)


def test_p_bull_defaults_to_confidence_when_absent():
    """v1 风格的输出（无 p_bull）不应被判不合规。"""
    p = {k: v for k, v in BASE_PAYLOAD.items() if k != "p_bull"}
    clean, errs = validate_payload(p, _base_allowed(), close=516.15)
    assert errs == []
    assert clean["p_bull"] == pytest.approx(clean["confidence"])


def test_full_v2_output_builds_contract():
    """v2 完整输出应能构造契约对象（含 plan / 多空因素）。"""
    a = make_analyst(payload())
    r = a.analyze("300308")
    assert r.source == "llm"
    assert r.judgement
    assert r.bull_factors and r.bear_factors
    assert r.plan.target_price > 0
    assert r.p_bull > 0
    StockAnalysis(**r.to_dict())     # 契约层再验一次


def test_percentage_derivation_allowed_but_fabrication_blocked():
    """v2 的核心平衡：放行「基于事实的推算」，但拦住「编造」。

    实测教训：``check_numbers`` 只有在传入 facts 时才构造推算池，
    v1 从没传过 → 一切推算都被判编造。修好后又要防止放过头：
    早期版本的 ``a/b*100`` 规则让编造的 88.88 通过 1330/1462=90.95 混了进来。
    """
    from kagent.live.narrator import check_numbers

    facts = ["现价 1521.00", "筹码峰 1330.13", "MA20 1462.48"]
    allowed = {"1521", "1521.00", "1330", "1330.13", "1462", "1462.48"}

    # 合法的百分比推论 → 放行
    assert check_numbers(["距筹码峰 14.4%"], allowed, facts=facts)[0] is True
    assert check_numbers(["比 MA20 高 4.0%"], allowed, facts=facts)[0] is True

    # 编造的金额 → 拦截
    assert check_numbers(["主力净流入 88.88 亿"], allowed, facts=facts)[0] is False
    assert check_numbers(["主力净流入 39.63 亿"], allowed, facts=facts)[0] is False


def test_validator_receives_facts_lines():
    """接线回归：分析器必须把事实表原文传给校验器，否则推算池为空。"""
    import inspect

    src = inspect.getsource(validate_payload)
    assert "facts=facts_lines" in src, "validate_payload 必须把 facts 传给 check_numbers"
    a_src = inspect.getsource(make_analyst.__globals__["StockAnalyst"].analyze)
    assert "facts_lines=facts.lines" in a_src, "分析器必须把 facts.lines 传进来"


def test_rrr_is_corrected_from_prices_not_rejected():
    """实测教训：宁德时代模型报 RRR=1.46，按价位反算是 3.34。

    盈亏比是纯算术（(target-close)/(close-stop)），没有主观空间；
    直接作废整条高质量分析是错的——应**按价位校正**并留下说明。
    """
    p = {**BASE_PAYLOAD, "action": "buy", "p_bull": 0.7,
         "plan": {**BASE_PAYLOAD["plan"], "target_price": 560.0,
                  "stop_loss": 470.0, "rrr": 1.46}}
    clean, errs = validate_payload(p, _base_allowed(), close=516.15)
    assert errs == [], f"不该因盈亏比作废整条分析：{errs}"
    # (560-516.15)/(516.15-470) = 0.95
    assert clean["plan"]["rrr"] == pytest.approx(0.95, abs=0.01)
    assert clean.get("plan_notes"), "校正必须留痕"


def test_plan_notes_do_not_mark_analysis_as_failed():
    """校正说明不能进 failed_checks，否则 UI 会把成功分析显示成降级。"""
    p = {**BASE_PAYLOAD, "action": "buy", "p_bull": 0.7,
         "plan": {**BASE_PAYLOAD["plan"], "rrr": 9.99}}
    a = make_analyst(payload())
    r = a.analyze("300308")
    assert r.source == "llm"
    assert r.failed_checks == []
    assert isinstance(r.plan_notes, list)


def test_timeout_reads_runtime_override_not_code_default(monkeypatch):
    """回归：``_effective_timeout`` 曾经直读 ``config.settings``（代码默认值），
    绕过 ``data/settings/llm.json`` 的运行时覆盖 —— 用户在 UI 里改超时
    对单票分析完全无效，而阶段分析却生效。同一模型两套超时，排查时极易误判。
    """
    from kagent.llm import settings_store

    settings_store.save_override({
        "llm_provider": "openai", "llm_base_url": "http://127.0.0.1:9999/v1",
        "llm_api_key": "k", "llm_model": "m", "llm_request_timeout_s": 300.0,
    })
    from kagent.config import settings

    monkeypatch.setattr(settings, "llm_request_timeout_s", 20.0)   # 代码默认值是干扰项

    a = StockAnalyst()
    assert a._effective_timeout() == pytest.approx(300.0)
    assert getattr(a._build_provider(), "timeout", None) == pytest.approx(300.0)


def test_threshold_still_wins_over_runtime_override():
    """单票分析阈值 > 运行时配置（口径优先级不能被改坏）。"""
    from kagent.llm import settings_store
    from kagent.rules.thresholds import upsert_threshold_config

    settings_store.save_override({
        "llm_provider": "openai", "llm_base_url": "http://127.0.0.1:9999/v1",
        "llm_api_key": "k", "llm_model": "m", "llm_request_timeout_s": 300.0,
    })
    upsert_threshold_config("stock_analysis.timeout_s", 45.0)
    assert StockAnalyst()._effective_timeout() == pytest.approx(45.0)


def test_wait_budget_capped(monkeypatch):
    """超时 300s 时 wait_budget 公式给 630s，超过 10 分钟会让用户以为卡死。

    实测模型只需 11~14s，超时值只是最坏护栏。封顶 420s 覆盖真实最坏路径。
    """
    from kagent.live import api_stock_analysis
    from kagent.live.stock_analyst import StockAnalyst

    monkeypatch.setattr(StockAnalyst, "_effective_timeout", staticmethod(lambda: 300.0))
    budget = api_stock_analysis.wait_budget_s()
    assert budget <= 420, f"等待预算 {budget}s 过长"
    assert budget >= 300, "至少要覆盖一次完整超时"


# ---------------------------------------------------------------- v3：历史存档相关


def test_date_and_code_tokens_are_excluded():
    """回归：历史判定行的 `2026-06-17：600487 …` 曾把 2026 和 600487 判成编造数字。

    原因：``\\b`` 在中文语境失效（冒号是非 ASCII），日期没被完整剔除；
    且股票代码本就没从"数据断言"里排除。两者都会让整条分析被降级。
    """
    from kagent.live.narrator import _tokens

    toks = _tokens("2026-06-17：600487 亨通光电 大单净额 -2.05 亿")
    assert "2026" not in toks, "年份不该被当成数据断言"
    assert "600487" not in toks, "股票代码是标识符，不该被当成数据断言"
    assert "2.05" in toks, "真实金额仍应被校验"


def test_history_line_passes_numeric_check():
    """带日期的历史行 + 事实表内的数字应通过校验。"""
    from kagent.live.narrator import check_numbers

    ok, bad = check_numbers(
        ["2026-12-07：600487 主力净流入 3.14 亿"],
        {"3.14"}, facts=["主力 3.14 亿"])
    assert ok, f"历史行被误判编造：{bad}"


def test_history_used_recorded_in_analysis(monkeypatch):
    """分析记录应带上本次引用的历史判定，供 UI 做前后对照。"""
    from kagent.live import session_archive

    monkeypatch.setattr(session_archive, "history_for",
                        lambda code, limit=4: [
                            {"date": "2026-06-17", "code": code,
                             "text": "大单净额 -2.05 亿全程流出，应当清仓"}])
    a = make_analyst(payload())
    r = a.analyze("600487")
    assert r.history_used
    assert r.history_used[0]["date"] == "2026-06-17"


def test_dont_do_is_captured_and_checked():
    """dont_do（"现在不该做的事"）应进入记录，并参与禁止词校验。"""
    a = make_analyst(payload())
    r = a.analyze("300308")
    assert r.dont_do == ["不追高", "不在区间顶部加仓"]

    bad = payload(dont_do=["后市必涨，可以梭哈"])
    r2 = make_analyst(bad, bad).analyze("300308")
    assert r2.source == "rules"
    assert any("禁止词" in e for e in r2.failed_checks)


def test_verdict_is_required():
    """verdict（结论先行）是 v3 的核心输出，空了说明没给判断。"""
    p = {k: v for k, v in BASE_PAYLOAD.items() if k != "verdict"}
    _, errs = validate_payload(p, _base_allowed(), close=516.15)
    assert any("verdict" in e for e in errs)


def test_eight_section_fields_present():
    """八节结构的字段都应能被承载（结构/背驰/买卖点/资金/形态等）。"""
    a = make_analyst(payload())
    r = a.analyze("300308")
    for field in ("verdict", "structure", "divergence", "buy_sell_point",
                  "sentiment", "money", "pattern", "judgement"):
        assert getattr(r, field), f"{field} 缺失"
    assert r.plan and r.dont_do and r.falsify


def test_llm_buy_cannot_escape_rule_boundary():
    """LLM 只能给研究观点：buy 一律降为 watch，仓位数字清空。"""
    p = payload(action="buy", p_bull=0.7)
    r = make_analyst(p).analyze("300308")
    assert r.source == "llm"
    assert r.action == "watch"
    assert r.plan.kelly_pct == 0.0
    assert any("硬降级" in x for x in r.plan_notes)


def test_llm_kelly_is_cleared_even_for_watch():
    r = make_analyst(payload()).analyze("300308")
    assert r.source == "llm"
    assert r.plan.kelly_pct == 0.0
    assert any("自报仓位" in x for x in r.plan_notes)


def test_intraday_volume_is_not_compared_to_full_day_average():
    """10:19 的半日累计量 ÷ 前5日全天均量 = 0.40x，是口径错误，不是缩量。"""
    from kagent.live.stock_facts import FactSheet, _add_kline

    bars = [
        {"d": f"2026-12-{i + 16:02d}", "o": 10, "h": 11, "l": 9, "c": 10,
         "v": 1_000_000.0}
        for i in range(5)
    ]
    bars.append({"d": "2026-12-25", "o": 10, "h": 11, "l": 9, "c": 10,
                 "v": 400_000.0})
    sheet = FactSheet(as_of="2026-12-25",
                      collected_at="2026-12-25T10:19:00")
    _add_kline(sheet, {"kline": bars, "quote": {"vol_ratio": 1.96}}, "ok")
    assert "盘中量比（同时间口径）1.96" in sheet.text
    assert "不能直接除以前 5 日全天均量" in sheet.text
    assert "vol_vs_ma5" not in {r.field for r in sheet.refs}

    final = FactSheet(as_of="2026-12-25",
                      collected_at="2026-12-25T15:10:00")
    _add_kline(final, {"kline": bars, "quote": {"vol_ratio": 1.96}}, "ok")
    assert "vol_vs_ma5" in {r.field for r in final.refs}
