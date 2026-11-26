"""LLM 输出六道校验（plan §16.5 / §16.12）。

每次 LLM 返回后依次校验，任一失败则重试一次，再失败走 fallback：
1. schema_valid    — 输出符合 JSON Schema
2. field_refs      — reasoning_chain.input_field 均在输入白名单
3. forbidden_words  — 无“买入/卖出/加仓/减仓/满仓/清仓/建议仓位”
4. format_ok       — guess 匹配 ^若.+则.+否则.+$ 等格式
5. consistency     — 与规则引擎结论一致
6. length_ok       — 输出长度在预算内

校验失败记录到 ``LLMValidation.errors``，``passed`` 为全真。
"""

from __future__ import annotations

import re

from kagent.contracts.llm import LLMValidation

# 禁止词：LLM 不得输出交易指令（plan §16.1 硬边界）
FORBIDDEN_WORDS = (
    "买入", "卖出", "加仓", "减仓", "满仓", "清仓",
    "建议仓位", "建议买入", "建议卖出", "追高", "抄底",
)

# guess 格式：若{条件}则{结构}延续，否则{备选}
GUESS_PATTERN = re.compile(r"^若.+（则|就）.+（延续|成立|正确|成立|正确|有效）.+（否|否则）.+$")


def check_forbidden_words(text: str) -> tuple[bool, str]:
    for word in FORBIDDEN_WORDS:
        if word in text:
            return False, f"含禁止词：{word}"
    return True, ""


def check_format_guess(guess: str) -> tuple[bool, str]:
    """guess 必须是可证伪陈述：若{条件}则{结构}延续，否则{备选}。"""
    if GUESS_PATTERN.match(guess.strip()):
        return True, ""
    # 宽松：至少含“若…则…否则…”三段
    if "若" in guess and "否则" in guess and "则" in guess:
        return True, ""
    return False, "guess 格式不符：需为『若{条件}则{结构}延续，否则{备选}』"


def check_field_refs(input_fields: list[str], allowed_inputs: list[str]) -> tuple[bool, str]:
    """reasoning_chain 引用的输入字段均在白名单内。"""
    allowed = set(allowed_inputs)
    missing = [f for f in input_fields if f not in allowed]
    if missing:
        return False, f"引用未白名单字段：{missing}"
    return True, ""


def validate(
    raw_response: str,
    parsed_output: dict,
    schema_valid: bool,
    input_fields: list[str],
    allowed_inputs: list[str],
    guess: str | None = None,
    consistency: bool = True,
    max_output_tokens: int = 800,
) -> LLMValidation:
    """执行六道校验，返回 LLMValidation。

    参数由 LLMClient 在调用后注入（allowed_inputs 来自 prompt 白名单，
    consistency 来自规则引擎结论比对）。
    """
    errors: list[str] = []

    # 1. schema
    if not schema_valid:
        errors.append("schema_valid: 输出不符合 JSON Schema")

    # 2. field refs
    ok, msg = check_field_refs(input_fields, allowed_inputs)
    if not ok:
        errors.append(msg)

    # 3. forbidden words
    ok, msg = check_forbidden_words(raw_response)
    if not ok:
        errors.append(msg)

    # 4. format
    if guess is not None:
        ok, msg = check_format_guess(guess)
        if not ok:
            errors.append(msg)

    # 5. consistency
    if not consistency:
        errors.append("consistency: LLM 输出与规则引擎结论不一致（以规则为准）")

    # 6. length（按字符粗估 token）
    if len(raw_response) > max_output_tokens * 4:
        errors.append(f"length_ok: 输出过长（~{len(raw_response)//4} tokens > {max_output_tokens}）")

    return LLMValidation(
        schema_valid=schema_valid,
        field_refs=not any("field_refs" in e for e in errors),
        forbidden_words=not any("禁止词" in e for e in errors),
        format_ok=not any("格式" in e or "格式不符" in e for e in errors) if guess is not None else True,
        consistency=consistency,
        length_ok=not any("length" in e for e in errors),
        errors=errors,
    )
