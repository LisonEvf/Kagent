"""个股单票分析契约（P_STOCK_01）。

一次单票分析 = **规则给定的事实** + **LLM 给出的判断** + **白盒的校验结果**。

## 为什么单独一个契约（而不是复用判断卡）

系统里有两种"说过的话"：

| 对象 | 主体 | 输出 | 能否把结构类型交给 LLM |
|---|---|---|---|
| 判断卡 ``Judgement`` / 阶段分析 | 市场 | 结构/主线/波动 | **不能**（规则判定） |
| 单票分析 ``StockAnalysis`` | 一只票 | 这笔票现在该不该动手 | **也不能**（情绪阶段与结构类型由事实表给定） |

所以单票分析**借用了**判断层的输出形态（``action``），但**没有放松**判断卡的硬边界：
结构类型、情绪阶段、金额/家数等数字全部来自事实表，LLM 只做组织与取舍。

## 三条与既有口径一致的地方

1. ``falsify`` 必填（≥1 条）：全系统「可证伪」口径，单票分析不例外；
2. ``source="rules"`` 时 ``fallback_used=True``，UI 必须明示——不能让降级结果看起来像 LLM 结论；
3. ``facts`` 每一条都带来源（字段/取值/采集时间/出处/质量/是否派生），可回溯到
   ``/api/v2/stock/{code}`` 的具体字段，与证据抽屉同构。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 动作取值。注意：这里**允许**出现 buy/sell —— 与叙述层的禁止词表不同，
# 单票分析本身就是判断层（详见 ``kagent/prompts/stock_analysis.py`` 的说明）。
StockAction = Literal["buy", "watch", "avoid", "sell"]

# 触发来源。manual = 用户点「一键分析」；watch = 自选票自动复算；
# pulse_alert = 被脉冲观察到硬事件后触发；schedule = 定时兜底。
AnalysisTrigger = Literal["manual", "watch", "pulse_alert", "schedule"]

ACTION_LABEL: dict[str, str] = {
    "buy": "可考虑",
    "watch": "继续观察",
    "avoid": "回避",
    "sell": "减仓/离场",
}

# 持仓票的 action 语义（P_STOCK_04）：同一张卡，持仓与未持仓读法不同。
# 未持仓时 sell 不可执行（没有股份），校验层会拦；持仓时 avoid 只是"不加仓"。
ACTION_LABEL_HELD: dict[str, str] = {
    "buy": "加仓",
    "watch": "持有观察",
    "avoid": "不加仓",
    "sell": "减仓/离场",
}

# 动作 → 严重度（决定告警级别；不是买卖指令，只是"这条结论有多需要你看一眼"）
ACTION_URGENCY: dict[str, str] = {
    "buy": "warn",
    "watch": "info",
    "avoid": "warn",
    "sell": "danger",
}


class FactRef(BaseModel):
    """一条事实：LLM 只能引用这里出现过的数。

    结构与证据抽屉 ``inputs`` 同构（field / value / source / quality ），
    但 ``value`` 统一是**格式化后的字符串**——LLM 要引用的是"3.62%"这种，
    不是 0.0361783 这种，避免"引用了但格式对不上"的白名单误判。
    """

    field: str = Field(..., description="事实表中的键名，如 close / main_net_yi / ma20_dev")
    value: str = Field(..., description="给人看的取值文本，如 12.34 / +3.62% / 1.21 亿")
    source: str = Field(default="opentdx", description="数据出处，如 opentdx:stock / opentdx:market_snapshot")
    collected_at: str = Field(default="", description="采集时刻 ISO 字符串")
    quality: str = Field(default="ok", description="ok | degraded")
    derived: bool = Field(default=False, description="是否派生值（MA/筹码/偏离等）")

    def to_dict(self) -> dict:
        return self.model_dump()


class AnalysisPlan(BaseModel):
    """交易计划（**预期判断**，不属于事实）。

    v2 新增：目标位/止损/盈亏比/仓位都是模型的判断，不是盘面数据，
    因此不参与"数字白名单"校验——这是 v1 把主观判断憋死的主因之一。
    """

    entry: str = Field(default="", description="入场条件（什么信号/价位出现才算）")
    target_price: float = 0.0
    stop_loss: float = 0.0
    rrr: float = Field(default=0.0, description="盈亏比 = 预期盈利 / 预期亏损")
    kelly_pct: float = Field(default=0.0, description="半凯利建议仓位（0~1）")
    size_reason: str = ""

    def to_dict(self) -> dict:
        return self.model_dump()


class StockAnalysis(BaseModel):
    """一次单票分析的完整记录（落盘到 ``data/memory/stock_analysis.jsonl``）。"""

    id: str = Field(..., description="SA-YYYYMMDD-HHMMSS-<code>")
    code: str
    name: str = ""
    market: str = ""
    as_of: str = Field(default="", description="交易日 YYYY-MM-DD")
    at: str = Field(default="", description="生成时刻 ISO 字符串")
    trigger: AnalysisTrigger = "manual"

    # ---- 判断层（LLM 组织，规则兜底时由触发事实生成）----
    action: StockAction = "watch"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    p_bull: float = Field(default=0.0, ge=0.0, le=1.0, description="主观多头概率")

    # ---- 八节报告（v3：让模型给可执行建议，而不是复述事实）----
    verdict: str = Field(default="", description="结论先行：一句判断 + 动作")
    structure: str = Field(default="", description="大级别结构（缠论走势/中枢/均线/突破）")
    divergence: str = Field(default="", description="背驰分析")
    buy_sell_point: str = Field(default="", description="买卖点定位（第几类/无明确买卖点）")
    sentiment: str = Field(default="", description="市场情绪（事实表给定，LLM 只转述）")
    money: str = Field(default="", description="资金意图")
    pattern: str = Field(default="", description="识别到的形态及其强弱")
    bull_factors: list[str] = Field(default_factory=list, description="多头因素（含权重）")
    bear_factors: list[str] = Field(default_factory=list, description="空头因素（含权重）")
    judgement: str = Field(default="", description="多空权衡（核心主观输出）")
    plan: AnalysisPlan = Field(default_factory=AnalysisPlan)
    dont_do: list[str] = Field(default_factory=list, description="明确不该做的事")
    reason: str = Field(default="", description="一句话总结")
    falsify: list[str] = Field(default_factory=list, description="证伪条件，必填 ≥1")

    # ---- 历史对照（来自 .hermes 会话存档）----
    history_used: list[dict] = Field(
        default_factory=list, description="本次分析引用的历史判定（date/text），供 UI 展示对照")

    # ---- 持仓视角（P_STOCK_04）----
    holding: dict = Field(
        default_factory=dict,
        description="持仓上下文（成本/浮盈/规则止损/距止损/T+1/建议档 stance）；空=未持仓")
    position_view: list[str] = Field(
        default_factory=list,
        description="调仓落地说明：把 action 翻译成「对你这个仓位意味着什么」"
                    "（如「T+1 锁定：今日只能等，不补仓不做 T」）")

    # ---- 事实层 ----
    facts: list[FactRef] = Field(default_factory=list)
    facts_text: list[str] = Field(default_factory=list,
                                  description="事实表人话行（喂 LLM 的原文，留档可回放）")

    # ---- 白盒 ----
    source: Literal["llm", "rules"] = "rules"
    fallback_used: bool = False
    failed_checks: list[str] = Field(default_factory=list)
    plan_notes: list[str] = Field(
        default_factory=list,
        description="程序对模型计划做的**校正**（如盈亏比按价位反算）。不影响结论，仅供核对")
    model: str = ""
    latency_ms: int = 0
    prompt_id: str = "P_STOCK_01"
    prompt_version: str = "v1.0"
    trace_id: str = Field(
        default="", description="对应 AnalysisTrace.id，供 UI 打开「分析轨迹」；空=无轨迹")
    failure_kind: str = Field(
        default="",
        description="降级原因分类：truncated/refusal/tool_loop/format/numeric/forbidden/"
                    "action/falsify/confidence/provider/empty/unsupported/other。"
                    "不同类别修法完全不同，UI 据此给不同提示")
    failure_hint: dict[str, str] = Field(
        default_factory=dict,
        description="{'kind','label','hint'}：给人看的一句话原因 + 该怎么修")

    @field_validator("falsify")
    @classmethod
    def _falsify_required(cls, v: list[str]) -> list[str]:
        """**证伪条件必填**：全系统「可证伪」口径，单票分析不例外。

        降级路径由 ``rules_fallback`` 负责给出默认证伪条件；走到这里还空，
        说明调用方漏了——直接报错比静默产出"不可证伪的结论"更安全。
        """
        cleaned = [str(x).strip() for x in v if str(x).strip()]
        if not cleaned:
            raise ValueError("falsify 至少需要 1 条证伪条件")
        return cleaned[:5]

    @property
    def label(self) -> str:
        return ACTION_LABEL.get(self.action, self.action)

    @property
    def held(self) -> bool:
        """该票是否为持仓标的（决定 action 的读法与 UI 徽章文案）。"""
        return bool((self.holding or {}).get("held"))

    @property
    def label_for_holder(self) -> str:
        """按持仓与否给出徽章文案：持仓票「可考虑」→「加仓」，「回避」→「不加仓」。"""
        table = ACTION_LABEL_HELD if self.held else ACTION_LABEL
        return table.get(self.action, self.action)

    @property
    def urgency(self) -> str:
        return ACTION_URGENCY.get(self.action, "info")

    @property
    def accepted(self) -> bool:
        """真正可采信：LLM 产出且未降级。"""
        return self.source == "llm" and not self.fallback_used

    def to_dict(self) -> dict:
        return self.model_dump()

    @classmethod
    def from_dict(cls, d: dict) -> "StockAnalysis":
        return cls(**{k: v for k, v in d.items() if k in cls.model_fields})


class WatchItem(BaseModel):
    """自选（持续观察）条目。"""

    code: str
    name: str = ""
    added_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    note: str = ""
    # 最近一次分析的结果摘要（列表页快速渲染，不用回读 JSONL）
    last_analysis_id: str = ""
    last_action: str = ""
    last_confidence: float = 0.0
    last_at: str = ""
    # 下次允许自动复算的时刻（毫秒时间戳；0 = 立即可）
    next_due_ms: int = 0

    def to_dict(self) -> dict:
        return self.model_dump()


__all__ = [
    "ACTION_LABEL",
    "ACTION_LABEL_HELD",
    "ACTION_URGENCY",
    "AnalysisPlan",
    "AnalysisTrigger",
    "FactRef",
    "StockAction",
    "StockAnalysis",
    "WatchItem",
]