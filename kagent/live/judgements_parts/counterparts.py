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
    """把一张卡的证伪/确认点转成**到期可计算**的表达式。

    设计原则：
    - 只选**当前快照里真实存在字段**的条件，能算的才算；
    - 算不了的（如「竞价高开家数」需要竞价明细）**不生成**，不假装能验证；
    - 每条 check 都带人类可读的 ``text``，与原来的 falsify/confirm 文案对应。
    - **方向必须跟 card.stance 同向**。旧实现对 J1/J2 无条件生成“转弱/退潮”
      检查：一张“主线抱团”的 ATTACK 卡会被「科创50 跌幅≥1%」确认，这是
      把结论当输入的方向型 bug。
    - 每条文案带 ``next_check`` 的日期时间，``verify.is_due`` 由此阻止
      “今天就说次日预测已确认”。日终预测账本会冻结这份表达式并等到期再验。

    返回 ``[{key, kind, text, expr}]``，``kind`` ∈ {falsify, confirm}。
    """
    seq = int(card.get("seq") or 0)
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    rot = snap.get("rotation") or {}
    lu = int(b.get("limit_up") or 0)
    ld = int(b.get("limit_down") or 0)
    ratio = float(liq.get("ratio") or 1.0)
    same_ratio_raw = liq.get("ratio_same_time", liq.get("same_time_ratio"))
    try:
        same_ratio = float(same_ratio_raw) if same_ratio_raw is not None else None
    except (TypeError, ValueError):
        same_ratio = None
    checks: list[dict] = []
    title = str(card.get("title") or "")
    stance = str(card.get("stance") or "")
    due = str(card.get("next_check") or "").strip()

    def add(kind: str, key: str, text: str, expr: dict) -> None:
        # 到期日写进人类可读合同；is_due 必须只按这句话判定，不能按运行时的
        # “现在是晚上 11 点”把“次日”误当成今天。
        if due and due not in text:
            text = f"{due} {text}"
        checks.append({"kind": kind, "key": key, "text": text, "expr": expr})

    if seq == 1:
        # J1 主线方向：先判定卡片站的是哪一端，再生成同向的验证表达式。
        # 阈值必须“显著”才作数；否则 +0.5% 的微涨也会被当成证伪。
        bull = ("抱团" in title) or (stance == "ATTACK" and "方向不明" not in title)
        bear = ("转弱" in title) or (stance == "DEFEND" and "方向不明" not in title)
        if bull:
            add("confirm", "j1_tech_hold",
                "科创50 涨幅 ≥1.0%，主线强度仍在",
                {"op": "gte", "path": "indexes[000688].chg", "value": 1.0})
            add("confirm", "j1_breadth_hold",
                f"涨停家数维持 ≥{max(60, int(lu * 0.8))} 家、上涨占比 ≥55%",
                {"op": "all", "subs": [
                    {"op": "gte", "path": "breadth.limit_up",
                     "value": max(60, int(lu * 0.8))},
                    {"op": "gte", "path": "breadth.up_ratio", "value": 0.55},
                ]})
            add("falsify", "j1_tech_break",
                "科创50 跌幅 ≥1%，或上涨占比 <35%，或涨停家数腰斩，抱团判断证伪",
                {"op": "any", "subs": [
                    {"op": "lte", "path": "indexes[000688].chg", "value": -1.0},
                    {"op": "lt", "path": "breadth.up_ratio", "value": 0.35},
                    {"op": "lt", "path": "breadth.limit_up",
                     "value": max(40, int(lu * 0.5))},
                ]})
        elif bear:
            add("falsify", "j1_tech_recover",
                "科创50 涨幅回到 1.5% 以上，或涨停家数回升到今日水平以上、"
                "上涨占比回到 50% 以上，转弱判断被证伪",
                {"op": "any", "subs": [
                    {"op": "gte", "path": "indexes[000688].chg", "value": 1.5},
                    {"op": "gte", "path": "breadth.limit_up", "value": max(60, lu)},
                    {"op": "gte", "path": "breadth.up_ratio", "value": 0.50},
                ]})
            add("confirm", "j1_kc_weak",
                "科创50 跌幅 ≥1%，主线转弱得到确认",
                {"op": "lte", "path": "indexes[000688].chg", "value": -1.0})
            add("confirm", "j1_breadth_weak",
                "上涨占比 <35%（多数个股在跌），主线转弱的宽度证据",
                {"op": "lt", "path": "breadth.up_ratio", "value": 0.35})
        else:
            # 方向不明：验证“仍在区间内”，一旦走向任一极端就说明不是“不明”。
            add("confirm", "j1_tech_range",
                "科创50 涨跌幅维持在 -1.0%~+1.0%，方向仍不明",
                {"op": "range", "path": "indexes[000688].chg", "min": -1.0, "max": 1.0})
            add("confirm", "j1_breadth_range",
                "上涨占比维持在 35%~65%，宽度没有方向",
                {"op": "range", "path": "breadth.up_ratio", "min": 0.35, "max": 0.65})
            add("falsify", "j1_range_break",
                "科创50 涨幅/跌幅到达 1.5%，或上涨占比跌出 25%~70%，方向不明被证伪",
                {"op": "any", "subs": [
                    {"op": "gte", "path": "indexes[000688].chg", "value": 1.5},
                    {"op": "lte", "path": "indexes[000688].chg", "value": -1.5},
                    {"op": "gte", "path": "breadth.up_ratio", "value": 0.70},
                    {"op": "lte", "path": "breadth.up_ratio", "value": 0.25},
                ]})

    elif seq == 2:
        # J2 情绪位置：过热 / 退潮 / 中性三支必须用各自的验证语义。
        if ("高潮" in title) or ("过热" in title):
            floor = max(3, int(lu * 0.6))
            add("confirm", "j2_overheat_confirm",
                f"炸板率 ≥25% 或涨停家数跌破 {floor} 家，过热判断确认",
                {"op": "any", "subs": [
                    {"op": "gte", "path": "breadth.fail_rate", "value": 0.25},
                    {"op": "lt", "path": "breadth.limit_up", "value": floor},
                ]})
            add("falsify", "j2_overheat_falsify",
                f"炸板率 <25% 且涨停家数维持 ≥{floor} 家，过热判断证伪",
                {"op": "all", "subs": [
                    {"op": "lt", "path": "breadth.fail_rate", "value": 0.25},
                    {"op": "gte", "path": "breadth.limit_up", "value": floor},
                ]})
        elif "退潮" in title:
            # 证伪 / 确认各只留**一个**复合检查：verdict_of 的口径是
            # “证伪点要过半、确认点要全部命中”。若把多条独立证据都铺成
            # confirm 点，等于要求跌停同时 ≥40 与 ≥97、且中位数为负，只有
            # 极端行情才能算“确认”，其余全部过期——这是 P-20261225-02 的实测。
            # 这里把同一方向的证据收进一个 any/all 表达式，保持
            # “任一缓解事实→证伪；跌停仍重且中位数仍负→确认”的可判读语义。
            add("falsify", "j2_limit_down_calm",
                f"跌停家数回落到 {max(1, ld // 2)} 家以下，或量能回到 1.0x 五日均值以上",
                {"op": "any", "subs": [
                    {"op": "lte", "path": "breadth.limit_down", "value": max(1, ld // 2)},
                    {"op": "gte", "path": "liquidity.ratio", "value": 1.0},
                ]})
            floor = max(20, min(40, ld))
            add("confirm", "j2_limit_down_heavy",
                f"跌停家数仍 ≥{floor} 家且个股涨跌幅中位数为负",
                {"op": "all", "subs": [
                    {"op": "gte", "path": "breadth.limit_down", "value": floor},
                    {"op": "lt", "path": "breadth.median", "value": 0.0},
                ]})
        else:
            add("confirm", "j2_neutral_stay",
                "上涨占比 35%~65% 且炸板率 <25%，情绪仍在中性区间",
                {"op": "all", "subs": [
                    {"op": "range", "path": "breadth.up_ratio", "min": 0.35, "max": 0.65},
                    {"op": "lt", "path": "breadth.fail_rate", "value": 0.25},
                ]})
            add("falsify", "j2_neutral_break",
                "上涨占比跌出 25%~70% 或炸板率 ≥25%，中性判断证伪",
                {"op": "any", "subs": [
                    {"op": "lte", "path": "breadth.up_ratio", "value": 0.25},
                    {"op": "gte", "path": "breadth.up_ratio", "value": 0.70},
                    {"op": "gte", "path": "breadth.fail_rate", "value": 0.25},
                ]})

    elif seq == 3:
        # J3 流动性：量能倍数是唯一方向信号。
        # ⚠ 验证点必须与卡片标题同向：标题按 收缩/持平/扩张 分支生成，
        #   这里也要按同一分支生成，否则「持平」的卡配上「收缩才确认」→ 结论必然错。
        # 盘中“累计/全天均”没有可比性时，卡片明确说“暂不作方向”——
        # 此时不生成方向检查，绝不能用不可比 ratio 偷偷生成“收缩确认”。
        if "待归一" in title or "暂不作方向" in title:
            ratio_path = None
        elif same_ratio is not None:
            ratio = same_ratio
            ratio_path = "liquidity.ratio_same_time"
        else:
            ratio_path = "liquidity.ratio"
        if ratio_path is None:
            pass
        elif ratio <= 0.85:                                   # 收缩
            add("falsify", "j3_expand",
                "量能放大到 1.15x 以上，收缩判断证伪",
                {"op": "gte", "path": ratio_path, "value": 1.15})
            add("confirm", "j3_contract",
                "量能维持 0.85x 以下，收缩得到确认",
                {"op": "lte", "path": ratio_path, "value": 0.85})
        elif ratio >= 1.15:                                 # 扩张
            add("falsify", "j3_contract",
                "量能回落到 0.85x 以下，扩张判断证伪",
                {"op": "lte", "path": ratio_path, "value": 0.85})
            add("confirm", "j3_expand",
                "量能维持 1.15x 以上，扩张得到确认",
                {"op": "gte", "path": ratio_path, "value": 1.15})
        else:                                               # 持平
            add("falsify", "j3_breakout",
                "量能跳出 0.85–1.15x 区间，持平判断证伪",
                {"op": "any", "subs": [
                    {"op": "lte", "path": ratio_path, "value": 0.85},
                    {"op": "gte", "path": ratio_path, "value": 1.15},
                ]})
            add("confirm", "j3_stay",
                "量能维持在 0.85–1.15x 区间内，持平得到确认",
                {"op": "range", "path": ratio_path, "min": 0.85, "max": 1.15})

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
            f"{strong0.get('name', '强势板块')} 板块主力转为净流出，"
            f"或 {weak0.get('name', '弱势板块')} 跌停家数回落至 0",
            {"op": "any", "subs": [
                {"op": "lt", "path": "rotation.strong[0].main_net_yi", "value": 0.0},
                {"op": "lte", "path": "rotation.weak[0].limit_down", "value": 0},
            ]})
        add("confirm", "j5_strong_still",
            f"{strong0.get('name', '强势板块')} 涨停数仍占优，"
            f"且 {weak0.get('name', '弱势板块')} 跌停 ≥1",
            {"op": "all", "subs": [
                {"op": "gt", "path": "rotation.strong[0].net_limit", "value": 0},
                {"op": "gte", "path": "rotation.weak[0].limit_down", "value": 1},
            ]})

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
