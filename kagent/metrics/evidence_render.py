"""Area 7 §7.3.2：证据自然语言渲染器。

将技术字段名列表翻译为交易员可读的自然语言。

铁律：本模块纯规则模板，不调用 LLM。
"""

from __future__ import annotations

import re
from typing import Any


# ───────────── 模板注册表 ─────────────

# 每种告警类型的字段→自然语言模板
# {field_name: template}，template 中 {value} 会被替换
_TEMPLATES: dict[str, dict[str, str]] = {
    "bull_trap": {
        "price": "价格{value}",
        "ref": "关键位{value}",
        "upper_shadow": "上影线{value}",
        "vol_ratio": "量比{value}",
        "sector_limit_up_delta": "板块涨停增量{value}",
        "fail_rate": "炸板率{value}",
    },
    "bear_trap": {
        "low": "最低价{value}",
        "ref": "关键位{value}",
        "recovered price": "收回至{value}",
        "vol_ratio": "量比{value}",
    },
    "style_shift": {
        "structure_count": "结构维度异动{value}只",
        "flow_minutes": "资金背离持续{value}分钟",
    },
    "structure_alert": {
        "sector": "板块{value}",
        "count": "异动{value}只",
    },
    "flow_alert": {
        "minutes": "背离持续{value}分钟",
    },
    "accelerate": {
        "seal_time": "封板时间{value}",
        "limit_up_delta": "涨停增量{value}",
        "vol_vs_yesterday": "量能较昨日{value}",
    },
    "retreat": {
        "limit_up_delta": "涨停环比{value}",
        "fail_rate": "炸板率{value}",
        "high_limit_down": "高位跌停{value}只",
    },
}

# 通用字段模板（当 kind 不在 _TEMPLATES 中时回退）
_GENERIC_TEMPLATES: dict[str, str] = {
    "price": "价格{value}",
    "ref": "参考位{value}",
    "vol_ratio": "量比{value}",
    "upper_shadow": "上影线{value}",
    "lower_shadow": "下影线{value}",
    "volume": "成交量{value}",
    "change_pct": "涨跌幅{value}",
}


def render_evidence(evidence: list[str], kind: str = "") -> str:
    """将技术字段名列表翻译为自然语言。

    Args:
        evidence: 原始证据列表，如 ["price=12.5>ref=12.30", "upper_shadow=1.5%"]。
        kind: 告警类型（bull_trap/bear_trap/style_shift/...），用于选择模板。

    Returns:
        自然语言字符串；空列表返回空字符串。

    Examples:
        >>> render_evidence(["price=12.5>ref=12.30", "upper_shadow=1.5%", "vol_ratio=0.72"], "bull_trap")
        '突破12.30关键位后冲高至12.50，上影线1.5%，量能萎缩(量比0.72)'
    """
    if not evidence:
        return ""

    templates = _TEMPLATES.get(kind, _GENERIC_TEMPLATES)
    parts: list[str] = []

    for item in evidence:
        rendered = _render_single(item, templates, kind)
        if rendered:
            parts.append(rendered)

    return "，".join(parts)


def _render_single(item: str, templates: dict[str, str], kind: str) -> str:
    """渲染单条证据。"""
    # 解析 key=value 或 key=value>ref=xxx 格式
    parsed = _parse_evidence_item(item)
    if parsed is None:
        # 无法解析 → 原样返回
        return item

    key, value, extra = parsed

    # 查找模板
    template = templates.get(key)
    if template is None:
        # 无模板 → 格式化 key=value
        return f"{key}={value}"

    result = template.replace("{value}", value)

    # 特殊处理：bull_trap 的 price>ref 模式
    if kind == "bull_trap" and key == "price" and extra:
        ref_val = extra.get("ref", "")
        if ref_val:
            result = f"突破{ref_val}关键位后冲高至{value}"

    # 特殊处理：bear_trap 的 low<ref + recovered 模式
    if kind == "bear_trap" and key == "low" and extra:
        ref_val = extra.get("ref", "")
        if ref_val:
            result = f"跌破{ref_val}关键位至{value}"

    # 特殊处理：vol_ratio < 1 → "量能萎缩"
    if key == "vol_ratio":
        try:
            vr = float(value)
            if vr < 0.8:
                result = f"量能萎缩(量比{value})"
            elif vr > 1.5:
                result = f"量能放大(量比{value})"
        except (ValueError, TypeError):
            pass

    return result


def _parse_evidence_item(item: str) -> tuple[str, str, dict[str, str] | None] | None:
    """解析 "key=value" 或 "key=value>ref=xxx" 格式。

    Returns:
        (key, value, extra_dict) 或 None。
    """
    # 尝试匹配 key=value>key2=value2 或 key=value<key2=value2 模式
    m = re.match(r"^(\w[\w\s]*)=(.+?)[><](\w+)=(.+)$", item)
    if m:
        return (m.group(1).strip(), m.group(2).strip(), {m.group(3).strip(): m.group(4).strip()})

    # 简单 key=value
    m = re.match(r"^(\w[\w\s]*)=(.+)$", item)
    if m:
        return (m.group(1).strip(), m.group(2).strip(), None)

    return None
