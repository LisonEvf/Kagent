"""LLM 输出 token 预算的统一解析入口。

单一事实来源是运行时配置 ``settings_store.effective().llm_max_output_tokens``
（环境变量/默认值 + UI 覆盖）。各调用点只保留自己的**保底值**，不再各自
写死一个封顶值——否则 UI 调大输出预算后，部分调用仍会静默截断并退回模板。

推理模型的思考 token 也计入 ``max_tokens``（见 ``kagent/config.py`` 与
D11-28）：``llm_reasoning_mode=on`` 或 auto 识别出推理模型时，预算至少抬到
``REASONING_MIN_OUTPUT_TOKENS``，避免 content 为空。
"""

from __future__ import annotations

from typing import Any

REASONING_MIN_OUTPUT_TOKENS = 8000


def _as_int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def resolve_output_budget(
    cfg: Any | None = None,
    *,
    model: str = "",
    minimum: int = 1,
    reasoning_minimum: int | None = REASONING_MIN_OUTPUT_TOKENS,
    override: int | None = None,
) -> int:
    """解析一次 LLM 调用的输出预算。

    :param cfg: 运行时配置（``settings_store.effective()``）；省略时现读。
    :param model: 实际调用的模型名，用于 auto 推断是否为推理模型。
    :param minimum: 该调用点的最低保障（旧写死值可降级为保底）。
    :param reasoning_minimum: 推理模型保底；``None`` 表示不做推理抬升。
    :param override: 显式覆盖（如 ``stock_analysis.max_tokens`` 阈值），最优先。
    """
    if override is not None:
        return max(1, _as_int(override, 1))
    if cfg is None:
        from kagent.llm import settings_store

        cfg = settings_store.effective()
    configured = _as_int(getattr(cfg, "llm_max_output_tokens", None), 0)
    if configured <= 0:
        from kagent.config import settings

        configured = _as_int(getattr(settings, "llm_max_output_tokens", None), 16000)
    budget = max(max(1, _as_int(minimum, 1)), configured)
    if reasoning_minimum is None:
        return budget
    mode = str(getattr(cfg, "llm_reasoning_mode", "auto") or "auto").lower()
    if mode == "on":
        reasoning = True
    elif mode == "auto":
        from kagent.llm.providers import _is_reasoning_model

        reasoning = _is_reasoning_model(model)
    else:
        reasoning = False
    return max(budget, _as_int(reasoning_minimum, budget)) if reasoning else budget
