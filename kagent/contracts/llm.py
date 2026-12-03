"""LLM 调用白盒记录契约（对应 plan §16.6 / §16.7）。

:class:`LLMCallRecord` 记录每一次 LLM 调用，写入 ``llm_calls`` 表，
供证据抽屉"LLM 推理"TAB 展示；校验失败走 fallback 并标记 ``fallback_used``。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class LLMValidation(BaseModel):
    """LLM 输出校验结果（plan §16.5 六道校验）。

    ``degraded``（D11-02）：本次是否**走了 fallback 降级**。降级时六个布尔量会被
    置为 True（因为 fallback 输出本身是规则模板，天然合规），但``degraded=True``
    必须保留——否则下游只看布尔量会把「降级」读成「校验通过」。
    """

    schema_valid: bool
    field_refs: bool  # reasoning_chain.input_field 均在输入白名单
    forbidden_words: bool  # 无"买入/卖出/加仓/减仓/满仓/清仓/建议仓位"
    format_ok: bool  # guess 匹配 ^若.+则.+否则.+$ 等
    consistency: bool  # 与规则引擎结论一致
    length_ok: bool
    errors: list[str] = Field(default_factory=list)
    # 是否走了规则模板降级（原 LLM 输出未通过校验）
    degraded: bool = False
    # 降级前本应判失败的项（保留原始证据，供 UI 证据抽屉展开）
    failed_checks: list[str] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all((
            self.schema_valid, self.field_refs, self.forbidden_words,
            self.format_ok, self.consistency, self.length_ok,
        ))

    @property
    def accepted(self) -> bool:
        """真正可采信：通过校验**且**未降级。"""
        return self.passed and not self.degraded


class LLMCallRecord(BaseModel):
    """单次 LLM 调用的完整白盒记录。"""

    call_id: str = Field(..., description="如 LLM-20261125-1602-001")
    agent_id: str
    prompt_id: str = Field(..., description="如 P_REVIEW_01")
    prompt_version: str = Field(..., description="如 v1.2")
    model: str = Field(..., description="如 deepseek-chat")
    temperature: float
    input_refs: list[str] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    raw_response: str
    parsed_output: dict
    # §16.6 放宽：plan 的 validation 为字符串校验结果字典（schema/field_refs/...）；
    # 旧字段仍为 LLMValidation（bool）。加法式放宽为联合类型，兼容生产方。
    validation: LLMValidation | dict
    fallback_used: bool = False
    cached: bool = False
    timestamp: datetime = Field(default_factory=datetime.now)

    def to_summary(self) -> dict:
        """供 UI 展示：推理链 + 每步可点击定位 + model/prompt_version/tokens/latency。"""
        return {
            "call_id": self.call_id,
            "agent_id": self.agent_id,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": self.latency_ms,
            "fallback_used": self.fallback_used,
            "cached": self.cached,
            "validation": self.validation.model_dump(),
        }
