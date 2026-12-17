"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations


# ----------------------------------------------------------------- A5 反向卡

# 每个主题与其对立的措辞（成立面 ↔ 反方面）
# 注意 J2 的特殊性：它是「情绪位置」卡，过热与退潮是同一根轴的两端，
# 两者的立场都是 DEFEND（都要防守），所以对立面不能机械地取「相反立场」，
# 而应取「同一轴上的另一端」——见 _attach_counterparts 的 axis 处理。
_COUNTERPART_TITLES = {
    1: ("主线抱团", "主线转弱：{x} 高标分化", "主线方向不明：{x} 震荡"),
    2: ("情绪已到高潮区，次日易见分歧", "情绪退潮中，反弹易夭折", "情绪不温不火，方向待量能选择"),
    3: ("两市放量，增量资金确认", "流动性收缩，降低进攻预期", "量能持平，存量博弈"),
    4: ("小盘/科技弹性 > 权重，风格偏向题材", "权重抗跌 > 小盘，资金转向确定性",
        "大小盘风格均衡，无明确偏向"),
    5: ("板块轮动成立：资金切换", "轮动证伪：仅一日高低切换", "板块分化，方向未定"),
}

# 两向同立场的主题（轴上两端都取同一 stance）
_TWO_SIDED_SEQS = {2}
# 反向关系：seq → (若当前是 A 端则对立面是 B 端, 若当前是 B 端则对立面是 A 端)
def _counterpart_title(seq: int, title: str, concepts: list[str]) -> tuple[str, str]:
    """给出对立面的 (stance, title)。"""
    titles = _COUNTERPART_TITLES[seq]
    x = (concepts or ["科技"])[0]

    def fmt(t: str) -> str:
        return t.format(x=x) if "{x}" in t else t

    if seq in _TWO_SIDED_SEQS:
        # 情绪位置：过热 ↔ 退潮（两端都防守），中性 ↔ 任一端
        if "退潮" in title:
            return "DEFEND", fmt(titles[0])
        if "高潮" in title:
            return "DEFEND", fmt(titles[1])
        return "DEFEND", fmt(titles[0])

    if seq == 5:
        # 轮动：成立（「… ← 资金」/「轮动成立」）↔ 证伪 ↔ 仅分化
        if "证伪" in title:
            return "OBSERVE", fmt(titles[0])
        if "分化" in title:
            return "OBSERVE", fmt(titles[0])
        return "OBSERVE", fmt(titles[1])   # 轮动成立 → 对立面是「证伪」

    # 通用：按当前措辞落在哪一端，取**另一端**（绝不自指）
    if "抱团" in title or "小盘/科技弹性 >" in title or "放量" in title:
        return "DEFEND", fmt(titles[1])
    if "转弱" in title or "权重抗跌" in title or "收缩" in title or "退潮" in title:
        return "ATTACK", fmt(titles[0])
    if "高潮" in title:
        return "DEFEND", fmt(titles[1])
    # 中性档：对立面取**两个极端中更强的一端**，避免自指（主卡就是中性措辞）
    return "ATTACK", fmt(titles[0])


# ----------------------------------------------------------------- 盘中可验证表达式

def _build_checks(card: dict, snap: dict) -> list[dict]:
    """把一张卡的证伪/确认点转成**盘中可计算**的表达式（问题 1，D7-27）。

    设计原则：
    - 只选**当前快照里真实存在字段**的条件，能算的才算；
    - 算不了的（如「竞价高开家数」需要竞价明细）**不生成**，不假装能验证；
    - 每条 check 都带人类可读的 ``text``，与原来的 falsify/confirm 文案对应。

    返回 ``[{key, kind, text, expr}]``，``kind`` ∈ {falsify, confirm}。
    """
    seq = int(card.get("seq") or 0)
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    rot = snap.get("rotation") or {}
    lu = int(b.get("limit_up") or 0)
    ld = int(b.get("limit_down") or 0)
    ratio = float(liq.get("ratio") or 1.0)
    checks: list[dict] = []

    def add(kind: str, key: str, text: str, expr: dict) -> None:
        checks.append({"kind": kind, "key": key, "text": text, "expr": expr})

    if seq == 1:
        # J1 主线方向：盘中看科技强度与涨停家数。
        # 阈值必须"显著"才作数：+0.5% 的微涨不能推翻「转弱」，否则每小时都会被
        # 噪声证伪一次（实测出现过 +0.51% 就判证伪）。
        add("falsify", "j1_tech_recover",
            "科创50 涨幅回到 1.5% 以上，主线转弱判断被证伪",
            {"op": "gte", "path": "indexes[000688].chg", "value": 1.5})
        add("falsify", "j1_breadth_recover",
            "涨停家数回升到今日开盘水平以上，转弱证伪",
            {"op": "gte", "path": "breadth.limit_up", "value": max(60, lu)})
        add("confirm", "j1_kc_weak",
            "科创50 跌幅 ≥1%，主线转弱得到盘中确认",
            {"op": "lte", "path": "indexes[000688].chg", "value": -1.0})
        # D12-02（2026-12-07 实测）：旧确认点是「涨停家数比当前再收缩 30%」，
        # 等于要求盘面**比现在已经崩了的还要更崩**才算确认——盘中永远不会亮。
        # 改成锚定结论本身：多数个股在跌（上涨占比 <35%）。
        add("confirm", "j1_breadth_weak",
            "上涨占比 <35%（多数个股在跌），主线转弱的宽度证据",
            {"op": "lt", "path": "breadth.up_ratio", "value": 0.35})

    elif seq == 2:
        # J2 情绪位置：退潮看跌停抬头 + 量能萎缩
        # D12-02（2026-12-07 实测）：旧确认点只认「跌停家数 ≥ 当前+3」，
        # 跌停 50 家的时候要求涨到 67 家才算确认——门槛挂得太高，盘面已经崩了
        # 卡还挂着。确认点必须锚定**结论本身**（跌停显著 + 中位数为负），
        # 而不是「比刚才更糟」。
        add("falsify", "j2_limit_down_calm",
            f"跌停家数回落到 {max(1, ld // 2)} 家以下，退潮判断证伪",
            {"op": "lte", "path": "breadth.limit_down", "value": max(1, ld // 2)})
        add("falsify", "j2_volume_back",
            "量能回到 1.0x 五日均值以上",
            {"op": "gte", "path": "liquidity.ratio", "value": 1.0})
        add("confirm", "j2_limit_down_heavy",
            f"跌停家数 ≥{max(20, min(40, ld))} 家（惨烈程度已够）",
            {"op": "gte", "path": "breadth.limit_down", "value": max(20, min(40, ld))})
        add("confirm", "j2_limit_down_up",
            f"跌停家数扩大到 {ld + 3} 家以上，退潮延续",
            {"op": "gte", "path": "breadth.limit_down", "value": ld + 3})
        add("confirm", "j2_mid_negative",
            "个股涨跌幅中位数为负",
            {"op": "lt", "path": "breadth.median", "value": 0.0})

    elif seq == 3:
        # J3 流动性：量能倍数是唯一方向信号。
        # ⚠ 验证点必须与卡片标题同向：标题按 收缩/持平/扩张 分支生成，
        #   这里也要按同一分支生成，否则「持平」的卡配上「收缩才确认」→ 结论必然错。
        if ratio <= 0.85:                                   # 收缩
            add("falsify", "j3_expand",
                "量能放大到 1.15x 以上，收缩判断证伪",
                {"op": "gte", "path": "liquidity.ratio", "value": 1.15})
            add("confirm", "j3_contract",
                "量能维持 0.85x 以下，收缩得到确认",
                {"op": "lte", "path": "liquidity.ratio", "value": 0.85})
        elif ratio >= 1.15:                                 # 扩张
            add("falsify", "j3_contract",
                "量能回落到 0.85x 以下，扩张判断证伪",
                {"op": "lte", "path": "liquidity.ratio", "value": 0.85})
            add("confirm", "j3_expand",
                "量能维持 1.15x 以上，扩张得到确认",
                {"op": "gte", "path": "liquidity.ratio", "value": 1.15})
        else:                                               # 持平
            add("falsify", "j3_breakout",
                "量能跳出 0.85–1.15x 区间，持平判断证伪",
                {"op": "any", "subs": [
                    {"op": "lte", "path": "liquidity.ratio", "value": 0.85},
                    {"op": "gte", "path": "liquidity.ratio", "value": 1.15},
                ]})
            add("confirm", "j3_stay",
                "量能维持在 0.85–1.15x 区间内，持平得到确认",
                {"op": "range", "path": "liquidity.ratio", "min": 0.85, "max": 1.15})

    elif seq == 4:
        # J4 大小盘风格：价差。
        # ⚠ 同上：标题在「分化 / 均衡」两支之间切换，验证点也必须同向。
        sb = snap.get("size_bias") or {}
        try:
            spread = abs(float(sb.get("spread") or 0.0))
        except (TypeError, ValueError):
            spread = 0.0
        if spread >= 1.0:                                   # 分化
            add("falsify", "j4_converge",
                "中证1000 − 上证50 价差收敛到 ±0.5pct 内，分化判断证伪",
                {"op": "abs_diff_lt", "a": "indexes[000852].chg",
                 "b": "indexes[000016].chg", "value": 0.5})
            add("confirm", "j4_diverged",
                "价差维持 1pct 以上，分化得到确认",
                {"op": "abs_gte", "path": "size_bias.spread", "value": 1.0})
        else:                                               # 均衡
            add("falsify", "j4_diverged",
                "价差扩大到 1pct 以上，均衡判断证伪",
                {"op": "abs_gte", "path": "size_bias.spread", "value": 1.0})
            add("confirm", "j4_converge",
                "价差收敛在 ±0.5pct 内，均衡得到确认",
                {"op": "abs_diff_lt", "a": "indexes[000852].chg",
                 "b": "indexes[000016].chg", "value": 0.5})

    elif seq == 5 and rot.get("available"):
        # J5 板块轮动：两极的涨停/资金方向
        strong0 = (rot.get("strong") or [{}])[0]
        weak0 = (rot.get("weak") or [{}])[0]
        add("falsify", "j5_strong_flow_flip",
            f"{strong0.get('name', '强势板块')} 板块主力转为净流出",
            {"op": "lt", "path": "rotation.strong[0].main_net_yi", "value": 0.0})
        add("falsify", "j5_weak_revive",
            f"{weak0.get('name', '弱势板块')} 跌停家数回落至 0",
            {"op": "lte", "path": "rotation.weak[0].limit_down", "value": 0})
        add("confirm", "j5_strong_still",
            f"{strong0.get('name', '强势板块')} 涨停数仍占优",
            {"op": "gt", "path": "rotation.strong[0].net_limit", "value": 0})
        add("confirm", "j5_weak_still",
            f"{weak0.get('name', '弱势板块')} 仍无涨停且跌停 ≥1",
            {"op": "gte", "path": "rotation.weak[0].limit_down", "value": 1})

    return checks


def _attach_counterparts(cards: list[dict]) -> list[dict]:
    """A5（D7-25）：为每张判断卡挂上「反方面」，由数据而非人择决定哪面成立。

    旧设计的根因是「一张卡钉死一个结论」：J1 永远叫「抱团」、永远 ATTACK，
    暴跌日只能把置信度压到下限，却说不出相反的结论。

    实现取舍：**不额外插入卡片**，只在主卡上加 ``counterpart`` 字段。
    早期版本把反向卡作为独立卡片塞进列表，结果污染了所有依赖「4 张卡」的
    下游（API 契约、LLM 叙述骨架、测试），代价远大于收益；
    这里改为「主卡 + 并列反方面」的轻量结构。

    ``counterpart``：``{stance, title, display_complement, display_only, rule}``。
    W4 起不再叫 ``confidence``：``display_complement = 1 − evidence_strength``
    只是一个**展示用互补序码**，不代表「对立判断有 X 概率成立」，也不进入门控。
    """
    for c in cards:
        seq = int(c.get("seq") or 0)
        if seq not in _COUNTERPART_TITLES:
            c["counterpart"] = None
            continue

        # 对立面的立场与措辞由主题决定（不是机械取反）：
        # 情绪位置这类两向同立场（都是 DEFEND）的主题，对立面仍是「轴上另一端」。
        opp_stance, opp_title = _counterpart_title(seq, c["title"], c.get("concepts") or [])

        c["counterpart"] = {
            "stance": opp_stance,
            "title": opp_title,
            # W4：只作展示，不冒充概率；命名为 display_complement，不再叫 confidence。
            "display_complement": round(
                1.0 - float(c.get("evidence_strength", c.get("confidence", 0.0))), 3
            ),
            "display_only": True,
            "rule": ("display_complement = 1 − primary.evidence_strength（仅供展示，"
                     "不是另一面胜率，不参与门控）"),
        }
    return cards


def _apply_narrative(cards: list[dict], narrator, snap: dict) -> None:
    """调用叙述器；只覆盖五个文本字段，失败保留模板并记录原因（白盒）。"""
    try:
        res = narrator.enrich(snap, cards)
    except Exception as exc:  # noqa: BLE001 - 叙述失败绝不影响判断卡
        for c in cards:
            c["llm"] = {**c.get("llm", {}), "reason": f"narrator_error: {type(exc).__name__}"}
        return

    meta = res.get("meta", {})
    if not res.get("ok"):
        for c in cards:
            c["llm"] = meta
            c["fallback_used"] = True
            c["narrative_source"] = "template"
        return

    fields = res.get("cards", {})
    apply_narrative_fields(cards, fields, meta)


def apply_narrative_fields(cards: list[dict], fields: dict, meta: dict) -> None:
    """把叙述字段合并进卡（供 API 从缓存复用，不重复调用模型）。"""
    for c in cards:
        f = fields.get(c["id"])
        if not f:
            continue
        c["title"] = f["title"]
        c["claim"] = f["claim"]
        c["when"]["trigger"] = f["when_trigger"]
        c["why"]["text"] = f["why"]
        c["how"]["verify"] = f["how"]
        c["narrative_source"] = "llm"
        c["fallback_used"] = False
        c["llm"] = meta
