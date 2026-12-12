"""区间通道契约（融合方案 A2）。

与 ``kagent/contracts/market.py`` 并列，**不复用**其中的阶段枚举。

硬约束 C2：``iv_idx`` 是 ``int``（0–9，由 scanner 配置决定），
``session_phase`` 是粗粒度 ``str`` 枚举。两者 1:5 映射，**禁止互相赋值**。
这里的 ``field_validator`` 把关：任何字符串形式的 ``iv_idx`` 都会被拒绝。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

IV_IDX_MAX = 9

# 证据等级（见 scanner docs/decisions.yaml EV-1）
EvidenceLevel = Literal["O", "O1", "M1", "M2"]


class IntervalRef(BaseModel):
    """区间引用：下标 + 代码 + 边界时刻。三者必须自洽。"""

    iv_idx: int = Field(ge=0, le=IV_IDX_MAX)
    iv_code: str
    start: str  # HH:MM
    end: str    # HH:MM

    @field_validator("iv_idx", mode="before")
    @classmethod
    def _reject_str(cls, v):
        # C2：绝不允许拿 session_phase 之类的字符串灌进来
        if isinstance(v, str):
            raise ValueError("iv_idx 必须是 int，不得用 session_phase 等字符串赋值（融合方案 C2）")
        return v

    @field_validator("iv_code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class RuleHit(BaseModel):
    """一条规则命中。

    **不管 Kagent 要不要，全部落库、全部展示**（融合方案 G3 / C6）。
    ``entered_kagent`` 只记录「是否被 Kagent 决策链采用」，不参与过滤。
    """

    rule_id: str                    # 如 "2★"、"35"
    rule_name: str
    direction: Literal["bullish", "bearish", "neutral", "faking"]
    strength: float = Field(ge=0.0, le=1.0)
    evidence_level: EvidenceLevel
    # 是否进入了 Kagent 的决策链（当前一律 False；D 阶段打开告警后才可能为 True）
    entered_kagent: bool = False
    # 人读的一句话依据（由规则生成，不经 LLM）
    basis: str = ""
    # 确认条件 / 否证条件：规则自己会算，但以前落库时被丢掉了。
    # 这两项是规则匹配**唯一能被人拿去继续判断**的部分——
    # 只看到「为什么触发」而看不到「什么情况下作废」，人就只能自己脑补。
    confirm: list[str] = Field(default_factory=list)
    falsify: list[str] = Field(default_factory=list)


class IntervalFeature(BaseModel):
    """单个标的在一个评估区间上的全部量价特征。

    价格一律来自**差分 VWAP**（``vwap_diff``），``last_price`` 只做交叉校验，
    不参与形态计算（融合方案 C4）。
    """

    code: str
    iv: IntervalRef

    # ── 量能（同时点基线口径，见 scanner SPEC §2）──
    z_pts: float | None = None          # 同时点累计量 z 分
    pctl120: float | None = None        # 历史百分位
    n_valid: int = 0                    # 基线有效样本日数

    # ── 价格形态（差分 VWAP 口径）──
    iv_ret: float | None = None         # 区间收益
    close_pos: float | None = None      # 收盘位置 (C-L)/(H-L)
    upper_shadow: float | None = None
    lower_shadow: float | None = None
    body_ratio: float | None = None

    # ── 带量极值（DEC-59）──
    suppressed_extreme: bool = False    # 极值未被采信（无量支撑）

    # ── 数据质量 ──
    pending_missing: bool = False       # 数据不足，不出方向
    illiquid: bool = False              # 连续 ≥5 分钟零成交，降级为 M1

    hits: list[RuleHit] = Field(default_factory=list)


class IvBatch(BaseModel):
    """一个边界的扫描结果（全市场）。"""

    hday: str
    iv: IntervalRef
    triggered_at: str                   # ISO8601
    quality: Literal["ok", "degraded", "missing"] = "ok"
    n_symbols: int = 0
    n_hits: int = 0
    features: list[IntervalFeature] = Field(default_factory=list)


class CoverageReport(BaseModel):
    """历史分时覆盖自检（融合方案 G1 / B1）。"""

    hdays_required: int
    hdays_available: int
    coverage_ratio: float = Field(ge=0.0)
    recent_hdays: list[str] = Field(default_factory=list)
    missing_hdays: list[str] = Field(default_factory=list)
    status: Literal["ok", "backfilling", "insufficient"]

    @property
    def sufficient(self) -> bool:
        return self.status == "ok"


class BackfillStatus(BaseModel):
    """静默回补进度（融合方案 G1 / B2）。"""

    running: bool = False
    started_at: str | None = None
    finished_at: str | None = None
    target_hdays: list[str] = Field(default_factory=list)
    done_hdays: list[str] = Field(default_factory=list)
    current: str | None = None          # 当前正在补的交易日
    done_symbols: int = 0
    total_symbols: int = 0
    failed_symbols: int = 0
    last_error: str | None = None