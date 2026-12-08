"""「输出不是 JSON」治理：失败分类拆细 + 重试回灌 + 结论走 function calling。

## 这组测试在保护什么

用户反馈「个股分析经常出现输出不是 JSON」。排查后发现那只是一个**折叠标签**：

- 被 max_tokens 截断 → 报「不是 JSON」（该加预算，却被导向改提示词）
- 模型拒答 → 报「不是 JSON」（该换模型）
- 工具轮次用尽没交卷 → 报「不是 JSON」（该强制收口）
- 19 字段大 JSON 少个逗号 → 报「不是 JSON」（这才是真的格式问题）

四者修法完全不同，混成一句等于把排查方向堵死。本文件钉住三件事：

1. ``classify_failure`` 能把它们分开，且**证据优先**（finish_reason 压过文本猜测）；
2. 结论改走 ``submit_analysis`` 函数调用后，语法类失败不再可能发生；
3. 不支持 tools 的 provider 会**降级**到纯文本 JSON，而不是整体失败。
"""

from __future__ import annotations

import json

import pytest

from kagent.live import analysis_failures as F
from kagent.live import analysis_submit as S
from kagent.live.narrator import looks_truncated
from kagent.live.stock_analyst import StockAnalyst
from kagent.llm.providers import ProviderResult
from tests.test_stock_analysis import BASE_PAYLOAD, StubService, payload

# ---------------------------------------------------------------- 失败分类


@pytest.mark.parametrize("errs,raw,finish,tool_rounds,expect", [
    # 截断：finish_reason=length 是硬证据
    (["输出不是 JSON：xxx"], '{"action": "watch"', "length", 0, F.KIND_TRUNCATED),
    # 围栏 + 截断（旧实现因为开头是 ``` 而误判成格式问题）
    (["输出不是 JSON"], "```json\n{\"action\": \"watch\", \"conf", "", 0, F.KIND_TRUNCATED),
    # 拒答：模型压根不给结论
    (["输出不是 JSON：抱歉，我无法分析。"], "抱歉，我无法分析。", "", 0, F.KIND_REFUSAL),
    (["输出不是 JSON：not json"], "not json", "", 0, F.KIND_FORMAT),
    # 工具轮次用尽、正文里一句 JSON 都没有 → 不是格式问题，是没收口
    (["输出不是 JSON"], "好的，我查完了这些数据。", "", 3, F.KIND_TOOL_LOOP),
    # 前置废话 + 完整 JSON → 由 _salvage_json 救回，根本不算失败（另一条用例覆盖）
    # 这里测的是"有 JSON 结构但语法坏到救不回来"
    (["输出不是 JSON"], 'analysis: {"action": "watch", "confi', "", 0, F.KIND_TRUNCATED),
    (["输出不是 JSON"], '分析如下：action 是 watch', "", 0, F.KIND_FORMAT),
    # provider 侧
    (["LLM 调用失败：openai 超时（120s）"], "", "", 0, F.KIND_PROVIDER),
    (["模型返回空内容（推理模型…"], "", "", 0, F.KIND_EMPTY),
    (["provider 不支持函数调用"], "", "", 0, F.KIND_UNSUPPORTED),
])
def test_classify_failure_splits_the_folded_label(errs, raw, finish, tool_rounds, expect):
    """同一个「不是 JSON」被拆成多种类别，且各自给出正确的修法方向。"""
    assert F.classify_failure(errs, raw, finish, tool_rounds=tool_rounds) == expect


def test_finish_reason_beats_text_guessing():
    """模型拒答 + finish=length：优先按截断处理——它是可观测的硬证据。

    这类"截断后只剩一句无关文字"的场景，若按拒答处理会建议用户换模型，
    而真实问题只是预算不够。
    """
    assert F.classify_failure(
        ["输出不是 JSON"], "抱歉，我无法分析。", "length") == F.KIND_TRUNCATED


def test_every_kind_has_a_hint():
    """每种失败都必须能给出"该怎么修"，否则分类没有意义。

    包括校验类细分（numeric/forbidden/action…）——它们是真实联调里最常见的失败，
    以前这些走的是「未知失败 / 请查看轨迹」，等于什么都没说。
    """
    kinds = [F.KIND_TRUNCATED, F.KIND_EMPTY, F.KIND_REFUSAL, F.KIND_TOOL_LOOP,
             F.KIND_FORMAT, F.KIND_VALIDATE, F.KIND_PROVIDER, F.KIND_UNSUPPORTED,
             F.KIND_OTHER,
             "numeric", "forbidden", "action", "falsify", "confidence",
             "consistency", "schema"]
    for kind in kinds:
        info = F.describe(kind, ["示例错误"])
        assert info.hint, f"{kind} 缺少修复建议"
        assert info.label
        if kind != F.KIND_OTHER:   # other 本来就是"未知"兜底类别
            assert "未知失败" not in info.label, f"{kind} 落到了『未知失败』兜底"
        assert info.to_dict()["kind"] == kind


# ---------------------------------------------------------------- 截断识别


@pytest.mark.parametrize("raw,expect", [
    ('{"a": 1', True),                      # 裸 JSON 未闭合
    ('```json\n{"a": 1', True),             # 围栏 + 未闭合（旧实现漏判的正是这个）
    ('分析如下：{"a": 1', True),              # 前置废话
    ('{"a": 1}', False),                    # 闭合
    ('```json\n{"a": 1}\n```', False),
    ("模型无法分析", False),                   # 不是 JSON，别误报成截断
    ("", False),
])
def test_looks_truncated_handles_fenced_output(raw, expect):
    """截断判定要能看穿 markdown 围栏——旧实现只看是否以 { 开头。"""
    assert looks_truncated(raw) is expect


# ---------------------------------------------------------------- 重试回灌


def test_retry_feedback_carries_the_actual_errors():
    """重试不能原地重发：必须把上一次的具体错误回灌给模型。"""
    fb = F.retry_feedback(
        ["action 非法：'buy_now'（允许 buy/watch/avoid/sell）"],
        '{"action": "buy_now"}', "")
    assert "buy_now" in fb
    assert "buy/watch/avoid/sell" in fb
    # 默认 mode="tool"：要求重新调用函数，而不是"只输出 JSON 文本"
    #（后者会和工具协议打架，把模型带回文本路径，等于白改 function calling）
    assert "submit_analysis" in fb
    # 纯文本模式才要求"只输出 JSON"
    fb_text = F.retry_feedback(
        ["action 非法：'buy_now'"], '{"action": "buy_now"}', "", mode="text")
    assert "只输出一个合法 JSON" in fb_text
    assert "submit_analysis" not in fb_text


def test_retry_feedback_mentions_truncation():
    fb = F.retry_feedback(["输出被 max_tokens 截断"], '{"a": 1', "length")
    assert "截断" in fb


def test_retry_feedback_empty_when_nothing_to_say():
    assert F.retry_feedback([], "", "") == ""


# ---------------------------------------------------------------- submit_analysis


def test_submit_schema_matches_validator():
    """schema 里的约束要覆盖 validate_payload 会拒绝的那些字段。

    两边不一致的后果：模型按 schema 生成，却仍被服务端判错，白跑一轮。
    """
    schema = S.submit_schema()
    props = schema["properties"]
    assert props["action"]["enum"] == ["buy", "watch", "avoid", "sell"]
    assert props["confidence"]["minimum"] == 0
    assert props["confidence"]["maximum"] == 1
    assert props["falsify"]["minItems"] == 2
    # 必填项必须都是 validate_payload 真正需要的
    for key in ("action", "confidence", "verdict", "structure", "judgement", "reason", "falsify"):
        assert key in schema["required"]
        assert key in props


@pytest.mark.parametrize("args", [
    {"action": "watch", "verdict": "x"},                     # 已解析 dict
    '{"action": "watch", "verdict": "x"}',                   # JSON 字符串
    '{"analysis": {"action": "watch", "verdict": "x"}}',     # 多包一层
    '{"result": {"action": "watch", "verdict": "x"}}',
])
def test_parse_submit_args_accepts_common_shapes(args):
    got = S.parse_submit_args(args)
    assert got is not None and got["action"] == "watch"


@pytest.mark.parametrize("args", [None, "", "not json", "[1,2]", 42])
def test_parse_submit_args_rejects_garbage(args):
    assert S.parse_submit_args(args) is None


def test_submit_tool_is_a_valid_function_schema():
    tool = S.submit_tool()
    assert tool["type"] == "function"
    assert tool["function"]["name"] == S.SUBMIT_TOOL
    # 能被 json 序列化（会被原样发给 OpenAI 兼容端点）
    json.dumps(tool)


# ---------------------------------------------------------------- 端到端（假 provider）


class ToolProvider:
    """模拟支持 function calling 的模型。

    ``script`` 是每轮返回的动作列表：
      - ``("tool", name, args)``：请求调用工具
      - ``("text", text)``：直接回文本
    记录每次请求的 tools / tool_choice，供断言。
    """

    name = "openai"
    model = "fake-tool-model"

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.seen = []          # 每次调用拿到的 (tools_count, tool_choice)

    def complete(self, messages, **kw):
        self.seen.append((len(kw.get("tools") or []), kw.get("tool_choice")))
        step = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if step[0] == "tool":
            return ProviderResult(
                text="", model=self.model, provider="openai", latency_ms=5,
                tool_calls=[{"id": "call_1", "name": step[1], "arguments": step[2],
                             "raw_arguments": json.dumps(step[2], ensure_ascii=False)}],
            )
        return ProviderResult(text=step[1], model=self.model, provider="openai", latency_ms=5)


def _analyst(provider) -> StockAnalyst:
    return StockAnalyst(service=StubService(), provider=provider)


def test_submit_analysis_via_function_call_is_accepted():
    """模型用 submit_analysis 交卷 → 直接通过，不需要从文本抽 JSON。"""
    p = ToolProvider([("tool", S.SUBMIT_TOOL, dict(BASE_PAYLOAD))])
    r = _analyst(p).analyze("300308")
    assert r.source == "llm"
    assert r.action == "watch"
    assert r.confidence == pytest.approx(0.62)


def test_data_tool_then_submit_then_final_round_forces_submit():
    """先查数据、再交卷：每一轮都应该带上 submit_analysis 工具。

    数据轮给"数据工具 + submit_analysis"，收口轮**只给** submit_analysis
    并 tool_choice 强制——这是"不再查一轮、必须交卷"的机制保证。
    """
    p = ToolProvider([
        ("tool", "get_kline_detail", {"days": 30}),
        ("tool", S.SUBMIT_TOOL, dict(BASE_PAYLOAD)),
    ])
    r = _analyst(p).analyze("300308")
    assert r.source == "llm"
    assert p.calls >= 2
    # 第一次请求必须同时包含数据工具与 submit_analysis
    assert p.seen[0][0] >= 2


def test_final_round_tool_choice_forces_submit():
    """模型一直查数据不交卷 → 最后一轮必须只留 submit_analysis 并强制指定。"""
    p = ToolProvider([("tool", "get_kline_detail", {"days": 30})])  # 永远查数据
    r = _analyst(p).analyze("300308")
    # 一直查数据的模型最终会降级，但不能无限循环
    assert p.calls <= 8
    assert r.source == "rules"
    # 出现过"只给了 1 个工具（submit_analysis）"的收口轮
    assert any(n == 1 for n, _ in p.seen)


def test_text_reply_still_accepted_as_fallback():
    """模型不调工具、直接回文本 JSON → 仍然认（P2 兼容）。"""
    p = ToolProvider([("text", payload())])
    r = _analyst(p).analyze("300308")
    assert r.source == "llm"


def test_provider_without_tools_support_degrades_to_text_mode():
    """provider 的 complete 不接受 tools 参数 → 自动走纯文本 JSON 模式。"""

    class NoToolsProvider:
        name = "gateway"
        model = "gw"

        def complete(self, messages, **kw):
            if "tools" in kw:
                raise TypeError(
                    "complete() got an unexpected keyword argument 'tools'")
            return ProviderResult(text=payload(), model="gw", provider="gateway",
                                  latency_ms=5)

    r = _analyst(NoToolsProvider()).analyze("300308")
    assert r.source == "llm", "不支持 tools 的 provider 也必须能出 LLM 结论"


def test_retry_sends_feedback_about_previous_error():
    """第二次请求里必须带着上一次的具体错误，而不是原样重发。"""
    seen_msgs: list[list[dict]] = []

    class Recording(ToolProvider):
        def complete(self, messages, **kw):
            seen_msgs.append([dict(m) for m in messages])
            return super().complete(messages, **kw)

    p = Recording([("text", payload(action="buy_now")), ("text", payload())])
    r = _analyst(p).analyze("300308")
    assert r.source == "llm"
    assert len(seen_msgs) >= 2
    second = json.dumps(seen_msgs[1], ensure_ascii=False)
    assert "buy_now" in second, "重试要告诉模型具体错在哪"
    assert "不合格" in second


def test_refusal_is_classified_not_called_json_error():
    """拒答要明确标成 refusal，而不是笼统的"输出不是 JSON"。"""
    p = ToolProvider([("text", "抱歉，我无法分析。")])
    r = _analyst(p).analyze("300308")
    assert r.source == "rules"
    assert r.failure_kind == F.KIND_REFUSAL
    assert "拒答" in r.failure_hint["label"]
    assert r.failure_hint["hint"]


def test_truncation_is_classified_from_finish_reason():
    """finish_reason=length 必须归到 truncated，并提示调大预算。"""

    class Truncating(ToolProvider):
        def complete(self, messages, **kw):
            self.calls += 1
            return ProviderResult(text='{"action": "watch", "confide',
                                  model="m", provider="openai", latency_ms=5,
                                  finish_reason="length")

    r = _analyst(Truncating([("text", "")])).analyze("300308")
    assert r.source == "rules"
    assert r.failure_kind == F.KIND_TRUNCATED
    assert "llm_max_output_tokens" in r.failure_hint["hint"]