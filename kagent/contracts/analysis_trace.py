"""分析轨迹契约：把「模型看到了什么、回了什么、走了哪些弯路」完整留痕。

## 为什么需要它

用户反馈：「点了一键分析，没看到分析文本」——排查时发现两个问题其实是同一个根因：

1. 校验失败（例如"数字疑似编造"）时，**模型输出的原文被丢弃**，
   记录里只剩一句 `failed_checks`，永远查不到它到底写了什么、为什么被判错；
2. 分析过程对其他一切（提示词、工具调用、重试）完全不可见，
   想确认"是不是提示词没发对""是不是重试了"只能去看日志。

## 设计原则

- **失败也要有轨迹**：这是排查问题唯一的抓手，绝不能"因为失败所以什么都不存"；
- **大字段截断而非丢弃**：提示词和响应都保存，但设上限（提示词 16KB、响应 8KB），
  保证一条记录不会把 JSONL 撑爆；被截断时明确标注；
- **敏感信息**：提示词里可能含持仓/账户信息，轨迹只作为本机排查用途保存。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# 截断上限（字符）
MAX_PROMPT_CHARS = 16000
MAX_RESPONSE_CHARS = 8000
MAX_FACTS_CHARS = 12000


def _clip(text: str, limit: int) -> tuple[str, int, bool]:
    """返回 (裁剪后文本, 原始长度, 是否被截断)。"""
    raw = text or ""
    if len(raw) <= limit:
        return raw, len(raw), False
    return raw[:limit] + f"\n…(已截断，原始 {len(raw)} 字符)", len(raw), True


class ToolCallRecord(BaseModel):
    """一次工具调用的记录。

    单票分析目前**不启用 LLM 主动调工具**（本地小模型会陷入工具循环，
    见 v1 时期的教训），数据由事实表预取直接喂入。所以这里记录的是
    "程序替模型做了哪些取数动作"——这恰恰是用户最想看的"调用了什么"。
    """

    name: str = Field(..., description="工具/数据源名，如 opentdx.stock / openkph.dadan_trend")
    args: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    latency_ms: int = 0
    bytes: int = 0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()


class AnalysisTrace(BaseModel):
    """一次分析的完整轨迹。"""

    id: str = Field(..., description="与 StockAnalysis.id 一一对应")
    code: str
    at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    # ---- 提示词（模型真正收到的东西）----
    system_prompt: str = ""
    user_prompt: str = ""
    facts_text: str = ""
    prompt_chars: int = 0
    prompt_truncated: bool = False

    # ---- 模型响应 ----
    raw_response: str = ""
    response_chars: int = 0
    response_truncated: bool = False
    parsed_ok: bool = False
    finish_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_chars: int = 0

    # ---- 工具/取数 ----
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)

    # ---- 校验与重试 ----
    attempts: list[dict[str, Any]] = Field(
        default_factory=list, description="每次尝试的结果（一次失败重试过一次就有两条）")
    final_source: Literal["llm", "rules"] = "rules"
    failure_kind: str = Field(default="", description="失败分类：numeric/forbidden/json/...")

    model: str = ""
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()

    @classmethod
    def build(
        cls,
        *,
        trace_id: str,
        code: str,
        system_prompt: str,
        user_prompt: str,
        facts_text: str = "",
        raw_response: str = "",
        parsed_ok: bool = False,
        finish_reason: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        reasoning_chars: int = 0,
        tool_calls: list[ToolCallRecord] | None = None,
        attempts: list[dict[str, Any]] | None = None,
        final_source: str = "rules",
        failure_kind: str = "",
        model: str = "",
        latency_ms: int = 0,
    ) -> "AnalysisTrace":
        """构造轨迹，自动做长度裁剪与统计。"""
        sp, sp_len, _ = _clip(system_prompt, MAX_PROMPT_CHARS)
        up, up_len, up_trunc = _clip(user_prompt, MAX_PROMPT_CHARS)
        fx, _, fx_trunc = _clip(facts_text, MAX_FACTS_CHARS)
        rs, rs_len, rs_trunc = _clip(raw_response, MAX_RESPONSE_CHARS)
        return cls(
            id=trace_id, code=code,
            system_prompt=sp, user_prompt=up, facts_text=fx,
            prompt_chars=sp_len + up_len,
            prompt_truncated=up_trunc or fx_trunc,
            raw_response=rs, response_chars=rs_len, response_truncated=rs_trunc,
            parsed_ok=parsed_ok, finish_reason=finish_reason,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            reasoning_chars=reasoning_chars,
            tool_calls=list(tool_calls or []),
            attempts=list(attempts or []),
            final_source=final_source,  # type: ignore[arg-type]
            failure_kind=failure_kind,
            model=model, latency_ms=latency_ms,
        )


__all__ = [
    "AnalysisTrace",
    "MAX_PROMPT_CHARS",
    "MAX_RESPONSE_CHARS",
    "ToolCallRecord",
]