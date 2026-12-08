"""把"单票分析降级"的失败原因拆成互斥的几类。

## 为什么需要这一层

之前所有失败都只落成一句话（比如「输出不是 JSON」），不同类型被**折叠**成一个标签：

| 真实原因 | 正确处置 | 当时的标签 |
|---|---|---|
| 输出被 max_tokens 截断 | 调大预算 / 换快模型 | 「输出不是 JSON」 ❌ |
| 模型拒答（"抱歉，我无法分析"） | 换模型 / 改提示词 | 「输出不是 JSON」 ❌ |
| 工具轮次用尽仍未交卷 | 强制最后一轮只给结论工具 | 「输出不是 JSON」 ❌ |
| 正文里夹自然语言再跟 JSON | 提示词强化格式约束 | 「输出不是 JSON」 ✅ |
| 字段值不合法（action/confidence/编造） | 反馈具体错误重试 | 「校验失败」 |

**前三种和第四种的修法完全相反**：截断要加预算、拒答要换模型、格式问题才改提示词。
折叠成一个标签等于把排查方向堵死，用户照着"改提示词"白折腾。

## 判定口径

:func:`classify_failure` 只看**失败文本 + 模型原始输出 + finish_reason**，
返回一个稳定枚举（前端按它显示不同颜色/文案）。口径写成纯函数，方便单测钉死。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kagent.live.narrator import looks_truncated

# 失败类别（与前端 failure_kind 取值保持一致）
KIND_TRUNCATED = "truncated"     # 被 max_tokens 截断
KIND_EMPTY = "empty"             # content 为空（推理模型把预算花在思考上）
KIND_REFUSAL = "refusal"         # 模型拒答 / 只给自然语言
KIND_TOOL_LOOP = "tool_loop"     # 工具轮次用尽仍没交结论
KIND_FORMAT = "format"           # 格式问题（围栏、前后废话、语法坏）
KIND_VALIDATE = "validate"       # 结构合法但内容不合格（见 validate_failure_kind）
KIND_PROVIDER = "provider"       # 超时 / 网络 / 鉴权
KIND_UNSUPPORTED = "unsupported"  # provider 不支持 tools（转纯文本模式）
KIND_OTHER = "other"

# 拒答的常见开头：模型直接不给结论。宁可多认几个，也别把拒答误判成"格式问题"。
# ⚠️ 用**长短语**而不是碎片：早期版本用 ("无法","抱歉") 之类短词，
#    结果 "not json" 这种乱回也被判成拒答（"cannot" 命中了 "analy"）。
_REFUSAL_PATTERNS = (
    ("抱歉",), ("对不起",),
    ("无法分析",), ("无法提供",), ("不能分析",), ("不能提供",),
    ("作为一个", "语言模型"),
    ("i'm sorry",), ("i am sorry",), ("i can't",), ("i cannot",),
    ("i'm unable",), ("as an ai",),
)


@dataclass(frozen=True)
class FailureInfo:
    """一次失败的分类结果。"""

    kind: str
    label: str          # 给人看的一句话（比枚举更具体）
    hint: str           # 该怎么修（直接显示在 UI 上）

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "label": self.label, "hint": self.hint}


_LABELS: dict[str, tuple[str, str]] = {
    KIND_TRUNCATED: ("输出被截断", "调大 llm_max_output_tokens，或换更快的非推理模型"),
    KIND_EMPTY: ("模型返回空内容", "推理模型把预算花在思考上：调大输出预算或换模型"),
    KIND_REFUSAL: ("模型拒答，没有给出结论", "换模型（当前模型拒绝了该任务），或检查提示词是否触发了拒答"),
    KIND_TOOL_LOOP: ("工具调用轮次用尽仍未给出结论", "已强制要求收口；若反复出现，可关闭 enable_tools"),
    KIND_FORMAT: ("输出不是合法 JSON", "已自动重试；反复出现说明模型不遵守 JSON 约束"),
    KIND_VALIDATE: ("结论字段不合格", "已把具体错误反馈给模型重试"),
    KIND_PROVIDER: ("模型调用失败", "检查网络 / API Key / 超时配置"),
    KIND_UNSUPPORTED: ("当前模型不支持函数调用", "已自动改用纯文本 JSON 模式"),
    KIND_OTHER: ("未知失败", "请查看分析轨迹里的原始输出"),
    # 校验类细分（validate_failure_kind 的取值）
    "numeric": ("引用了事实表里没有的数字",
                "模型编造/推算了不在事实表内的数值；已反馈重试。反复出现可放宽事实表覆盖"),
    "forbidden": ("含不可证伪表述", "命中禁止词（如「必涨」「稳赚」）；已反馈重试"),
    "action": ("操作建议不在允许范围内", "只允许 buy/watch/avoid/sell；已反馈重试"),
    "falsify": ("缺少证伪条件", "证伪条件必填，且要能用数值验证；已反馈重试"),
    "confidence": ("置信度越界", "置信度必须在 0~1 之间"),
    "consistency": ("结论前后不自洽", "如目标位不低于现价、盈亏比与价位矛盾"),
    "schema": ("必填字段为空", "结构/判断/理由等关键字段不能为空"),
}


def _looks_like_refusal(text: str) -> bool:
    head = (text or "").strip()[:80].lower()
    if not head:
        return False
    return any(all(p in head for p in pat) for pat in _REFUSAL_PATTERNS)


def _looks_like_jsonish(text: str) -> bool:
    """文本里有没有出现 JSON 结构（无论是否合法）。"""
    t = (text or "").strip()
    if not t:
        return False
    if t.startswith(("{", "[", "```")):
        return True
    return bool(re.search(r"[{\[]\s*\"", t))


def classify_failure(
    last_errs: list[str] | None,
    raw_text: str = "",
    finish_reason: str = "",
    *,
    tool_rounds: int = 0,
    tool_calls_made: int = 0,
) -> str:
    """返回失败类别（稳定枚举）。**只看可观测证据，不做猜测。**

    优先级刻意这样排：越"可自证"的证据越靠前。
    ``finish_reason == "length"`` 是硬证据，一定优先于对文本的猜测。
    """
    errs = " ".join(last_errs or [])
    raw = raw_text or ""

    # ① 有明确归类的错误文本（这些是调用链自己打上的标签，最可信）
    if "不支持函数调用" in errs or "unsupported_tools" in errs:
        return KIND_UNSUPPORTED
    if "截断" in errs:
        return KIND_TRUNCATED
    if "空内容" in errs:
        return KIND_EMPTY
    # 调用链已经把这次失败标成"拒答"——直接采信，别再往下猜。
    # （踩过：拒答的文案里不含 "JSON"，若只按 "不是 JSON" 分流，
    #   它会直接掉到最后的 ``validate`` 兜底，被误标成"字段不合格"。）
    if "拒答" in errs:
        return KIND_REFUSAL
    if "轮次用尽" in errs or "未交出结论" in errs or "tool_loop" in errs:
        return KIND_TOOL_LOOP
    if "调用失败" in errs or "超时" in errs or "网络" in errs or "HTTP" in errs:
        return KIND_PROVIDER

    # ② finish_reason 硬证据：length = 被预算砍断
    if str(finish_reason or "").lower() == "length":
        return KIND_TRUNCATED

    if "不是 JSON" in errs or "json" in errs.lower():
        # 模型把工具调用到底了、正文里一句结论都没有 → 工具循环
        if tool_rounds > 0 and not _looks_like_jsonish(raw):
            return KIND_TOOL_LOOP
        if _looks_like_refusal(raw):
            return KIND_REFUSAL
        if not raw.strip():
            return KIND_EMPTY
        # 模型吐了东西，但里面没有完整可用的 JSON —— 先看是不是**截断**：
        # 截断的修法是加预算，而"格式坏"的修法是改提示词，两者不能混。
        if looks_truncated(raw):
            return KIND_TRUNCATED
        return KIND_FORMAT

    if errs.strip():
        return KIND_VALIDATE
    return KIND_OTHER


def validate_failure_kind(errs: list[str]) -> str:
    """把 ``validate_payload`` 的错误列表细分（用于 UI 与重试提示）。

    保持与旧版 ``_classify_failure`` 的取值兼容（numeric/forbidden/...），
    只是把最外层的 ``json`` 交给了 :func:`classify_failure` 判断——
    因为"是不是 JSON"看的是**原始输出**，不是校验错误文本。
    """
    joined = " ".join(errs or [])
    if "编造" in joined or "数字不在事实表" in joined:
        return "numeric"
    if "禁止词" in joined:
        return "forbidden"
    if "截断" in joined:
        return KIND_TRUNCATED
    if "空内容" in joined:
        return KIND_EMPTY
    if "超时" in joined or "调用失败" in joined or "网络" in joined:
        return KIND_PROVIDER
    for key, kind in (("action", "action"), ("falsify", "falsify"),
                      ("confidence", "confidence"), ("p_bull", "consistency"),
                      ("目标位", "consistency"), ("止损位", "consistency"),
                      ("盈亏比", "consistency"), ("judgement", "schema"),
                      ("verdict", "schema")):
        if key in joined:
            return kind
    return KIND_OTHER


def describe(kind: str, errs: list[str] | None = None) -> FailureInfo:
    """类别 → 给人看的说明（含修法提示）。"""
    label, hint = _LABELS.get(kind, _LABELS[KIND_OTHER])
    detail = "；".join((errs or [])[:2])[:200]
    if detail:
        label = f"{label}（{detail}）"
    return FailureInfo(kind=kind, label=label, hint=hint)


def retry_feedback(errs: list[str] | None, raw_text: str = "",
                   finish_reason: str = "", mode: str = "tool") -> str:
    """生成"上次错在哪"的反馈文本，用于重试时回灌给模型。

    ## 为什么重试要带反馈

    旧实现重试就是把原 prompt 原样再发一遍——模型在同一个上下文里犯同一个错，
    成功率几乎不会变。把**具体错误 + 一段原始输出摘录**贴回去，模型才有机会纠偏：

    - 「action 非法：buy_now」→ 下次就知道只能从四个枚举里选；
    - 「数字 88.88 不在事实表」→ 下次会改用事实表里的数；
    - 「falsify 为空」→ 下次至少补两条。

    ## mode：别把函数调用路径又带回"输出 JSON 文本"

    ``mode="tool"``（默认）时要求模型**重新调用 submit_analysis**；
    ``mode="text"``（provider 不支持 tools 时）才要求"只输出 JSON 文本"。
    踩过的坑：统一写"只输出一个合法 JSON 对象"，在 tool 模式下和工具协议矛盾，
    模型会放弃调用工具、改回吐文本——等于把 function calling 白改了。
    """
    errs = list(errs or [])
    if not errs:
        return ""
    lines = ["【上一次输出不合格，请针对性修正后重新提交】"]
    for i, e in enumerate(errs[:5], 1):
        lines.append(f"{i}. {e}")
    kind_hint = ""
    if str(finish_reason or "").lower() == "length":
        kind_hint = "上一次输出因为长度超限被截断，这次请精简文字、优先保证结论完整。"
    elif _looks_like_refusal(raw_text):
        kind_hint = "上一次你只给了说明文字而没有给出结论；这次必须直接给出结论。"
    else:
        snippet = (raw_text or "").strip()
        if snippet:
            kind_hint = f"上一次输出片段：{snippet[:200]}"
    if kind_hint:
        lines.append(kind_hint)
    if mode == "tool":
        lines.append("要求：直接**调用 submit_analysis 工具**提交修正后的结论；"
                     "不要用文字回复，也不要调用其它工具。")
    else:
        lines.append("要求：只输出一个合法 JSON 对象，字段与约束严格按系统提示；"
                     "不要任何解释文字。")
    return "\n".join(lines)


__all__ = [
    "KIND_EMPTY",
    "KIND_FORMAT",
    "KIND_OTHER",
    "KIND_PROVIDER",
    "KIND_REFUSAL",
    "KIND_TOOL_LOOP",
    "KIND_TRUNCATED",
    "KIND_UNSUPPORTED",
    "KIND_VALIDATE",
    "FailureInfo",
    "classify_failure",
    "describe",
    "retry_feedback",
    "validate_failure_kind",
]