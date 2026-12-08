"""单票分析的「结论交付」函数定义（function calling）。

## 为什么要走 function calling

旧做法是让模型直接吐一个 19 字段的大 JSON 文本，再从文本里抽取。这条路上每多一个
字段就多一次"少个逗号/多个引号/写到一半被截断"的机会，任何一处出错整份作废，
最终只报一句「输出不是 JSON」，无从下手。

改成 function calling 后：

- 参数由**服务端做 JSON 解析**（OpenAI 兼容接口会把 arguments 当成 JSON 字符串
  传给我们再自己 loads），语法错误在协议层就能暴露，不会混进内容错误；
- schema 里的 ``enum`` / ``minimum`` / ``maxItems`` 把一部分值域约束前移到模型侧，
  模型会照着约束生成，而不是事后被打回；
- "被截断"变成可观测的 ``finish_reason == "length"`` + 没有 ``submit_analysis``
  调用，能和"给了坏 JSON"**彻底区分开**。

## 边界（必须诚实标注）

function calling **保证不了内容合格**：``action="buy_now"`` 这类语义错误、
「必涨」这类禁止词、编造的数字，仍然要靠 ``validate_payload`` 兜住。
所以这里只把"格式类失败"清零，内容校验一行不动 —— 两件事不能混为一谈。

## 与数据工具共存

``get_kline_detail`` 等数据工具和 ``submit_analysis`` 走同一套 tools 机制，
模型可以"先查数据、再交结论"，不会再出现"最后一轮忘记输出 JSON"。
最后一轮会把数据工具撤掉、只留 ``submit_analysis`` 并 ``tool_choice`` 强制指定，
逼它必须交卷。
"""

from __future__ import annotations

from typing import Any

from kagent.prompts.stock_analysis import (
    FIELD_LIMITS,
    MAX_DONT_DO,
    MAX_FACTORS,
    MAX_FALSIFY,
    VALID_ACTIONS,
)

# 结论交付函数名（前端/轨迹里用这个名字区分"交卷"与"查数据"）
SUBMIT_TOOL = "submit_analysis"


def _text_field(name: str, desc: str) -> dict[str, Any]:
    limit = FIELD_LIMITS.get(name, 400)
    return {"type": "string", "maxLength": limit, "description": desc}


def submit_schema() -> dict[str, Any]:
    """``submit_analysis`` 的 JSON Schema。

    字段与 ``validate_payload`` 读取的键一一对应；值域约束尽量前移到这里，
    但**不追求完备**——真正说了算的仍是服务端校验（模型不可信）。
    """
    return {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(VALID_ACTIONS),
                "description": "操作建议：buy=建仓 / watch=观察 / avoid=回避 / sell=卖出",
            },
            "confidence": {
                "type": "number", "minimum": 0, "maximum": 1,
                "description": "结论置信度 0~1（数据缺口大时应 ≤ 0.4）",
            },
            "p_bull": {
                "type": "number", "minimum": 0, "maximum": 1,
                "description": "后续看涨概率 0~1，需与 action 自洽",
            },
            "verdict": _text_field("verdict", "结论先行：一句判断 + 动作"),
            "structure": _text_field("structure", "大级别结构（缠论走势/中枢/均线/突破类型）"),
            "divergence": _text_field("divergence", "背驰分析（有无、力度、量能）"),
            "buy_sell_point": _text_field("buy_sell_point", "买卖点定位（第几类或'无明确买卖点'）"),
            "sentiment": _text_field("sentiment", "情绪周期（转述事实表给定的市场情绪，不可自行判定）"),
            "money": _text_field("money", "资金意图（大单模式/买卖力量/对倒）"),
            "pattern": _text_field("pattern", "识别到的形态及其强弱"),
            "bull_factors": {
                "type": "array", "maxItems": MAX_FACTORS,
                "items": {"type": "string", "maxLength": 160},
                "description": "多头因素（标注权重，如『主力净流入 +30%』）",
            },
            "bear_factors": {
                "type": "array", "maxItems": MAX_FACTORS,
                "items": {"type": "string", "maxLength": 160},
                "description": "空头因素（标注权重，如『位置过高 -20%』）",
            },
            "judgement": _text_field("judgement", "多空权衡：为什么这样权衡，与历史判断的异同"),
            "plan": {
                "type": "object",
                "properties": {
                    "entry": {"type": "string", "maxLength": 200,
                              "description": "入场条件（价位 + 量能 + 结构）"},
                    "target_price": {"type": "number", "description": "目标价"},
                    "stop_loss": {"type": "number", "description": "止损价"},
                    "rrr": {"type": "number", "description": "盈亏比（可留空，服务端会按价位反算）"},
                    "kelly_pct": {"type": "number", "description": "建议仓位（%，0~100）"},
                    "size_reason": {"type": "string", "maxLength": 200, "description": "仓位理由"},
                },
                "required": ["entry"],
            },
            "dont_do": {
                "type": "array", "maxItems": MAX_DONT_DO,
                "items": {"type": "string", "maxLength": 160},
                "description": "现在不该做的事",
            },
            "reason": _text_field("reason", "一句话总结"),
            "falsify": {
                "type": "array", "minItems": 2, "maxItems": MAX_FALSIFY,
                "items": {"type": "string", "maxLength": 160},
                "description": "可数值验证的证伪条件，至少 2 条",
            },
        },
        # 必填项刻意不含 plan 的价位：模型可能确实给不出目标价，
        # 硬要求在 schema 层会让它编一个来满足格式——那比留空更糟。
        "required": [
            "action", "confidence", "verdict", "structure",
            "judgement", "reason", "falsify",
        ],
    }


def submit_tool() -> dict[str, Any]:
    """包装成 OpenAI function-calling 的 tools 项。"""
    return {
        "type": "function",
        "function": {
            "name": SUBMIT_TOOL,
            "description": (
                "提交本次单票分析的最终结论。这是唯一的交付方式："
                "完成分析后必须调用它，而不是用文字回复。"
                "所有字段都必须基于给定的事实表，不可编造数字。"
            ),
            "parameters": submit_schema(),
        },
    }


def submit_tool_choice() -> dict[str, Any]:
    """强制模型调用 ``submit_analysis``（最后一轮收口用）。"""
    return {"type": "function", "function": {"name": SUBMIT_TOOL}}


def parse_submit_args(arguments: Any) -> dict[str, Any] | None:
    """从工具调用参数里取出结论 dict；拿不到返回 None。

    兼容三种形态：已解析的 dict、JSON 字符串、以及被塞在 ``analysis`` 键里的包装体
    （部分模型习惯多包一层）。
    """
    import json

    data: Any = arguments
    if isinstance(arguments, str):
        try:
            data = json.loads(arguments) if arguments.strip() else None
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict):
        return None
    # 多包一层的情况：{"analysis": {...}} / {"result": {...}}
    for key in ("analysis", "result", "payload", "data"):
        inner = data.get(key)
        if isinstance(inner, dict) and ("action" in inner or "verdict" in inner):
            return inner
    return data


def submit_rejected(call_id: str, verdict: str, errs: list[str],
                    arguments: dict | None = None) -> list[dict]:
    """校验不通过时，把"这次提交被驳回"按 **tool 协议**回灌给模型。

    ## 为什么必须回灌成工具结果

    OpenAI 的 tool 协议要求：assistant 发出 ``tool_calls`` 之后，**必须**紧跟着
    每个 call 一条 ``role="tool"`` 消息，否则下一轮请求是非法的（端点直接 400），
    或者模型会以为自己"还没提交"，再调一次同名的工具。

    实测（600519）：模型第一次 submit 被判"数字编造"，但那次调用没被回灌，
    第二轮它又在全新上下文里重新分析、重新编数字 —— 等于校验白做、重试也是碰运气。

    这里把驳回理由当作**工具执行结果**返回，模型看到的因果链就完整了：
    "我提交了 → 服务端说这条不合格 → 那我改这一条"。

    返回的列表**总是两条**：先复述模型自己的那次 assistant 调用（协议要求），
    紧跟一条 tool 结果。调用方直接 ``msgs.extend(...)`` 即可。
    """
    import json

    body = {
        "ok": False,
        "status": "rejected",
        "reason": verdict,
        "errors": list(errs or [])[:5],
        "instruction": (
            "上面这次 submit_analysis 没有被接受。请根据 errors 逐条修正后**重新调用 "
            "submit_analysis**。特别注意：正文里引用的数字只能来自事实表；"
            "falsify 至少两条且能用数值验证；不要使用「必涨」「稳赚」这类表述。"
        ),
    }
    return [
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": call_id, "type": "function",
                         "function": {"name": SUBMIT_TOOL,
                                      "arguments": json.dumps(arguments or {},
                                                              ensure_ascii=False)}}]},
        {"role": "tool", "tool_call_id": call_id,
         "content": json.dumps(body, ensure_ascii=False)},
    ]


__all__ = [
    "SUBMIT_TOOL",
    "parse_submit_args",
    "submit_rejected",
    "submit_schema",
    "submit_tool",
    "submit_tool_choice",
]