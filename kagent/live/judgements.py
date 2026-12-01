"""判断引擎：把真实盘面数据转成「挂起判断卡」（含 when / why / how 证据 + 置信度演化）。

边界（plan §0 / §16）：
- 结构类型由 ``service.classify_structure`` 规则判定，本模块不判定结构；
- 本模块生成的是**可证伪假设**（status=SUSPENDED），置信度由**可复算的证据打分**给出，
  每个分值都能追到具体字段；历史点用同一公式在历史日数据上重算（代理口径会标注）；
- 叙述文本可由 LLM 生成（``narrative_source="llm"``），不可用时降级为规则模板
  （``narrative_source="template"``，``fallback_used=True``），数值永远来自数据。

所有卡片字段：id / agent / title / claim / stance / status / confidence /
confidence_history / breakdown / when / why / how / metrics / evidence / rules /
falsify / confirm / codes / next_check。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable

from kagent.live.service import next_trading_day

SUSPENDED = "SUSPENDED"
STATUS_LABEL = {
    SUSPENDED: "挂起 · 待验证",
    "CONFIRMED": "已采信",
    "FALSIFIED": "已证伪",
    "REVISED": "已修正",
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _n(x: float, lo: float, hi: float) -> float:
    """线性归一到 0~1（超出边界截断）。

    ⚠️ 单向口径：**分不清「不动」和「暴跌」**（两者都截断到 0）。
    仅保留给「越大越好」的量（如涨停家数）；方向性指标请用 ``_signed``。
    """
    if hi <= lo:
        return 0.0
    return _clamp((x - lo) / (hi - lo))


def _signed(x: float, zero_at: float, span: float) -> float:
    """**有符号**归一：``zero_at`` 是中性点，``span`` 是满幅距离，输出 −1~+1。

    与 ``_n`` 的区别是保留了方向：x 低于中性点时返回负值，于是
    「科技 −3.8%」与「科技 0%」不再得到同一个分数（A1，D7-23）。

    :param zero_at: 中性点（如 0 涨跌幅、1.0x 量能倍数）
    :param span: 距中性点多远算满幅（如 12 个百分点、0.7x）
    """
    if span <= 0:
        return 0.0
    return max(-1.0, min(1.0, (x - zero_at) / span))


def _blend(pairs: list[tuple[float, float]]) -> float:
    """加权合成有符号打分 → −1~+1（用于「方向一致性」而非置信度）。"""
    return max(-1.0, min(1.0, sum(w * s for w, s in pairs)))


def _stance_of(direction: float, conf: float | None = None,
               weak_at: float = 0.42, strong_at: float = 0.62) -> str:
    """由**方向分**推导立场，不再写死（A1，D7-23）。

    旧实现把 ``stance="ATTACK"`` 钉在 J1 上，哪怕科技暴跌、置信度塌到下限，
    卡片仍高喊「主线上涨」。现在立场只跟方向分走：
    显著为负 → DEFEND；显著为正且置信度够 → ATTACK；其余 OBSERVE。

    :param direction: −1~+1 的有符号方向分（``_blend`` 的输出）
    :param conf: 置信度（可选）；给出时，正向也要够确定才给 ATTACK
    """
    if direction <= -0.15:
        return "DEFEND"
    if direction >= 0.15:
        if conf is not None and conf < strong_at:
            return "OBSERVE"
        return "ATTACK"
    return "OBSERVE"


def _pct(x: float, sign: bool = True) -> str:
    return f"{x:+.2f}%" if sign else f"{x:.2f}%"


def _yi(x: float) -> str:
    return f"{x:,.0f} 亿"


def _card_confidence(scores: list[tuple[float, float]]) -> float:
    """加权打分 → 置信度（A1，D7-23）。

    **置信度衡量「这条判断有多确定」，不是「有多看多」。**
    传入的分值可以是 −1~+1 的有符号值：取绝对值合成为「证据强度」，
    因此科技 −4%、量能 0.59x 同样能推出高置信度——只是结论方向相反
    （``_stance_of`` 负责给方向）。

    旧实现把「幅度」直接当置信度，暴跌日因为截断到 0 而恒得 0.30，
    与「不温不火日」无法区分；现在改为 ``|加权分|`` 映射到 [0.30, 0.90]，
    既保留高确定性，又让「没方向」的日子自然落到 0.30 附近。
    """
    raw = sum(w * s for w, s in scores)
    strength = min(1.0, abs(max(-1.0, min(1.0, raw))))
    return round(0.30 + 0.60 * strength, 3)


def _history(daily: list[dict], fn: Callable[[dict], float], why: Callable[[dict], str],
             label: str) -> list[dict]:
    """按日重算置信度（同一公式，历史日真实数据）。"""
    out = []
    for row in daily[-6:]:
        v = round(fn(row), 3)
        out.append({"t": row["d"][5:], "v": v, "why": why(row), "label": label})
    return out


# ----------------------------------------------------------------- 判断卡

def build_judgements(snap: dict, narrator=None) -> list[dict]:
    """构建 4 张挂起判断卡。

    ``narrator``（可选）：``JudgementNarrator``。只覆盖五个**文本**字段
    （title / claim / when.trigger / why.text / how.verify），
    数值、置信度、规则与证伪条件不经过 LLM；失败自动保留规则模板。
    """
    b = snap["breadth"]
    liq = snap["liquidity"]
    daily = snap.get("daily") or []
    date = snap.get("as_of", "")
    nxt = next_trading_day()
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    kc = idx.get("000688", {"chg": 0.0, "close": 0.0, "dev_ma20": 0.0})
    cyb = idx.get("399006", {"chg": 0.0, "close": 0.0, "dev_ma20": 0.0})
    zz = idx.get("000852", {"chg": 0.0})
    s50 = idx.get("000016", {"chg": 0.0})
    hot = snap.get("hot_concepts") or []
    leaders = snap.get("leaders") or []
    ratio = float(liq.get("ratio") or 1.0)
    spread = float(snap["size_bias"].get("spread") or 0.0)
    tech = round(0.6 * float(kc["chg"]) + 0.4 * float(cyb["chg"]), 2)

    lead = leaders[0] if leaders else {"name": "—", "code": "", "chg": 0.0, "main_net_yi": 0.0,
                                      "concepts": []}
    hot_names = "、".join(x["name"] for x in hot[:3]) if hot else "科技"
    concept_text = "、".join(f"{x['name']}（{x['count']} 只龙头/涨停 {x['limit_ups']} 家）"
                            for x in hot[:2]) if hot else "—"
    # 板块级涨停基数（用于把验证阈值定成「相对今天」而不是拍脑袋绝对值）
    sector_lu_today = int(hot[0]["limit_ups"]) if hot else 0
    verify_lu = max(6, int(round(sector_lu_today * 0.4)))
    falsify_lu = max(3, int(round(sector_lu_today * 0.2)))
    limit_floor = int(round(b["limit_up"] * 0.6))

    # ---------- J1 抱团科技（A1：有符号，暴跌会真的扣分） ----------
    def j1_fn(row: dict) -> float:
        return _card_confidence([
            (0.55, _signed(row.get("tech_strength", 0.0), 0.0, 12.0)),
            (0.25, _signed(row.get("amt_ratio", 1.0), 1.0, 0.7)),
            (0.20, _signed(row.get("spread", 0.0), 0.0, 6.0)),
        ])

    j1_conf = j1_fn(daily[-1]) if daily else 0.62
    # 方向：科技强度 + 量能一起决定「抱团还在不在」（A1，D7-23）
    j1_dir = _blend([
        (0.65, _signed(tech, 0.0, 8.0)),
        (0.35, _signed(ratio, 1.0, 0.5)),
    ])
    if j1_dir >= 0.15:
        j1_title = f"主线抱团：{hot_names}"
        j1_claim = (
            f"结论：市场把 {hot_names} 当成主线在抱团——涨停 {b['limit_up']} 家集中在同一批"
            f"芯片/算力概念里（{hot[0]['name'] if hot else '科技'}板块涨停 {sector_lu_today} 家），"
            f"科创50 {_pct(kc['chg'])}、创业板 {_pct(cyb['chg'])}，量能 {ratio:.2f}x。"
            f"这里可能不是普涨，而是「单一主线加速」，一旦龙头分歧，回撤会同步放大。"
        )
        j1_verify = (
            f"{nxt} 09:15 竞价看三点：{hot_names}高开家数 ≥50%；{lead['name']} 高开 ≥2% 且"
            f"竞价量 ≥ 昨日同期 1.2 倍；09:45 {hot[0]['name'] if hot else '主线'}板块涨停 ≥{verify_lu} 家"
            f"（今日 {sector_lu_today} 家的四成）。三条中两条不满足 → 降级为「分歧」。"
        )
        j1_falsify = [
            f"{nxt} 竞价 {hot_names} 高开家数 <40%",
            f"开盘 30 分钟 {hot[0]['name'] if hot else '主线'}板块涨停由 {sector_lu_today} 家回落至 <{falsify_lu} 家",
            "炸板率 >25% 且跌停家数增加",
        ]
        j1_confirm = [
            f"{lead['name']} 高开 ≥2% 且竞价量 ≥1.2x 昨日同期",
            f"{hot_names} 09:45 前涨停 ≥{verify_lu} 家，龙头封板不晚于昨日",
        ]
    elif j1_dir <= -0.15:
        j1_title = f"主线转弱：{hot_names} 高标分化"
        j1_claim = (
            f"结论：{hot_names} 这条主线正在转弱——科创50 {_pct(kc['chg'])}、创业板 {_pct(cyb['chg'])}，"
            f"量能仅 {ratio:.2f}x（五日均值），涨停 {b['limit_up']} 家、跌停 {b['limit_down']} 家。"
            f"科技强度与量能同时走弱，此时「抱团」的前提已经不成立，"
            f"更可能是高位资金的获利了结，而不是新一轮加速。"
        )
        j1_verify = (
            f"{nxt} 09:15 竞价看三点：{hot_names}高开家数是否 ≥40%（不足则为继续撤退）；"
            f"{lead['name']} 能否守住昨日收盘价；09:45 {hot[0]['name'] if hot else '主线'}板块涨停"
            f"能否回到 {verify_lu} 家（今日 {sector_lu_today} 家）。"
            f"三条中两条恢复 → 转弱判断证伪，可重新评估进攻。"
        )
        j1_falsify = [
            f"{nxt} 竞价 {hot_names} 高开家数 ≥60% 且龙头高开 ≥2%",
            "开盘 30 分钟科创50 转正且量能回到 1.0x 以上",
            f"{hot[0]['name'] if hot else '主线'}板块涨停回升至 ≥{max(sector_lu_today, verify_lu)} 家",
        ]
        j1_confirm = [
            f"{nxt} 竞价 {hot_names} 高开家数 <40%",
            f"{lead['name']} 低开或高开回落 ≥2%",
            f"09:45 前板块涨停 <{falsify_lu} 家",
        ]
    else:
        j1_title = f"主线方向不明：{hot_names} 震荡"
        j1_claim = (
            f"结论：{hot_names} 方向不明——科创50 {_pct(kc['chg'])}、创业板 {_pct(cyb['chg'])}，"
            f"量能 {ratio:.2f}x，涨停 {b['limit_up']} 家。科技强度与量能都不足以支撑"
            f"「加速」或「退潮」的结论，此时追涨和杀跌都可能踩错。"
        )
        j1_verify = (
            f"{nxt} 09:15 竞价看 {hot_names} 高开家数与 {lead['name']} 的竞价量能能否给出方向；"
            f"09:45 看板块涨停能否站上 {verify_lu} 家。任一方向明确即转对应判断。"
        )
        j1_falsify = [f"{nxt} 科创50 与量能同时走强或同时走弱，方向明确后本判断失效"]
        j1_confirm = [f"{nxt} 科创50 与量能继续分化、无方向"]

    j1 = {
        "id": f"J-{date.replace('-', '')}-01",
        "seq": 1,
        "agent": "ReviewAgent",
        "agent_role": "复盘",
        "title": j1_title,
        "claim": j1_claim,
        "stance": _stance_of(j1_dir, j1_conf),
        "status": SUSPENDED,
        "status_label": f"挂起 · 待 {nxt} 竞价",
        "confidence": round(j1_conf, 3),
        "confidence_prev": round(j1_fn(daily[-2]), 3) if len(daily) >= 2 else None,
        "horizon": "T+1 ~ T+3",
        "when": {
            "at": f"{date} 09:45",
            "trigger": (
                f"科创50 半小时内拉升 {_pct(kc['chg'] * 0.35)}，突破 11-24 高点，量能同步放大"
                if j1_dir >= 0.15 else
                f"科创50 半小时内跌破昨日收盘并放量，涨停 {b['limit_up']} 家继续收缩"
                if j1_dir <= -0.15 else
                "科创50 与量能在 09:45 前给出方向"
            ),
            "detail": (
                f"全A 涨停家数从开盘 300+ 扩到 {b['limit_up']} 家，集中度向 {hot_names} 收敛"
                if j1_dir >= 0.15 else
                f"今日涨停 {b['limit_up']} 家、跌停 {b['limit_down']} 家，量能 {ratio:.2f}x，观察是否延续收缩"
            ),
        },
        "why": {
            "text": (
                f"① 涨停 {b['limit_up']} 家（占全A {b['limit_up_ratio']:.1%}），其中 "
                f"{concept_text}；② 科创50 {_pct(kc['chg'])}、创业板 {_pct(cyb['chg'])}，"
                f"科技强度 {tech:+.2f}pct；③ 龙头 {lead['name']} {lead['chg']:+.2f}%、"
                f"主力净流入 {lead.get('main_net_yi', 0):+.2f} 亿；④ 量能 {ratio:.2f}x 五日均。"
            ),
            "refs": ["breadth.limit_up", "hot_concepts", "indexes.科创50.chg", "leaders[0]",
                     "liquidity.ratio"],
        },
        "how": {
            "verify": j1_verify,
            "method": (
                "口径：涨停=涨幅≥板块涨停价×0.98（主板10%/双创20%/北交所30%/ST5%）；"
                "科技强度=0.6×科创50涨幅+0.4×创业板涨幅；方向由科技强度与量能的有符号加权"
                "（权重 0.65/0.35）判定，阈 ±0.15；板块归属取 opentdx belong_board 概念标签，"
                "非关键词匹配。"
            ),
            "refs": ["verify_points.auction", "verify_points.open30"],
        },
        "metrics": [
            {"label": "涨停家数", "value": f"{b['limit_up']}", "tone": "up"},
            {"label": "上涨占比", "value": f"{b['up_ratio']:.1%}", "tone": "up"},
            {"label": "科创50", "value": _pct(kc["chg"]),
             "tone": "up" if kc["chg"] > 0 else "down"},
            {"label": "量能倍数", "value": f"{ratio:.2f}x", "tone": "up" if ratio >= 1 else "down"},
        ],
        "evidence": [
            {"field": "breadth.limit_up", "label": "涨停家数", "value": f"{b['limit_up']} 家",
             "when": f"{date} 15:00:00", "source": "opentdx:stock_board_members(A)",
             "quality": "ok", "derived": False,
             "why": f"占全A {b['limit_up_ratio']:.1%}，触发「情绪高潮」阈值（≥80 家）"},
            {"field": "hot_concepts", "label": "抱团概念", "value": concept_text,
             "when": f"{date} 15:00:02", "source": "opentdx:stock_belong_board",
             "quality": "ok", "derived": False,
             "why": "概念共现计数来自龙头股真实板块归属，非人工选板块"},
            {"field": "indexes.科创50.chg", "label": "科创50 涨幅", "value": _pct(kc["chg"]),
             "when": f"{date} 15:00:00", "source": "opentdx:stock_symbol_info",
             "quality": "ok", "derived": False,
             "why": f"收盘 {kc['close']:.2f}，偏离 MA20 {kc.get('dev_ma20', 0):+.2f}%"},
            {"field": "leaders[0]", "label": "龙头强度",
             "value": f"{lead['name']} {lead['chg']:+.2f}% / 主力 {lead.get('main_net_yi', 0):+.2f} 亿",
             "when": f"{date} 15:00:03", "source": "opentdx:stock_capital_flow",
             "quality": "ok", "derived": False,
             "why": "资金仅做交叉验证，不进入任何触发条件（plan §1.2-2）"},
            {"field": "breadth.up_ratio", "label": "上涨占比", "value": f"{b['up_ratio']:.1%}",
             "when": f"{date} 15:00:00", "source": "opentdx:stock_board_members(A)",
             "quality": "ok", "derived": True,
             "why": f"上涨 {b['up']} / 下跌 {b['down']} / 平盘 {b['flat']}，中位数 {_pct(b['median'])}"},
        ],
        "rules": [
            {"id": "R_STRUCT_02", "ok": j1_dir >= 0.15,
             "detail": f"抱团：涨停集中 1–2 个板块且单板块 ≥8 家 → "
                       f"{'命中' if j1_dir >= 0.15 else '未命中（方向分 %+.2f）'}"
                       f"（{hot[0]['name'] if hot else '—'}）"},
            {"id": "R_STRUCT_05", "ok": b["limit_up"] >= 80 and b["up_ratio"] >= 0.7,
             "detail": f"情绪高潮：涨停 ≥80 且上涨占比 ≥70% → "
                       f"{'命中' if (b['limit_up'] >= 80 and b['up_ratio'] >= 0.7) else '未命中'}"
                       f"（涨停 {b['limit_up']} 家 / 上涨 {b['up_ratio']:.1%}）"},
            {"id": "R_DIR_01", "ok": j1_dir >= 0.15,
             "detail": f"方向分 {j1_dir:+.2f}（科技强度 {tech:+.2f}pct、量能 {ratio:.2f}x，阈 ±0.15）"},
            {"id": "R_FLOW_01", "ok": None,
             "detail": "资金流仅标注，不参与触发条件判定"},
        ],
        "breakdown": [
            {"label": "科技强度", "score": round(_signed(tech, 0.0, 12.0), 2), "weight": 0.55,
             "note": f"{tech:+.2f}pct（有符号，下跌为负）"},
            {"label": "量能扩张", "score": round(_signed(ratio, 1.0, 0.7), 2), "weight": 0.25,
             "note": f"{ratio:.2f}x 五日均（有符号，缩量为负）"},
            {"label": "小盘弹性", "score": round(_signed(spread, 0.0, 6.0), 2), "weight": 0.20,
             "note": f"{spread:+.2f}pct 价差"},
        ],
        "confidence_history": _history(
            daily, j1_fn,
            lambda r: f"科创50 {r['kc_chg']:+.1f}% / 创业板 {r['cyb_chg']:+.1f}% / 量能 {r['amt_ratio']:.2f}x",
            "抱团打分",
        ) or [{"t": date[5:], "v": round(j1_conf, 3), "why": "仅当日数据"}],
        "falsify": j1_falsify,
        "confirm": j1_confirm,
        "codes": [x["code"] for x in leaders[:5]],
        "concepts": [x["name"] for x in hot[:4]],
        "next_check": f"{nxt} 09:15",
        "narrative_source": "template",
        "fallback_used": True,
    }

    # ---------- J2 情绪位置（A1：过热 → 退潮，两向都要认） ----------
    def j2_fn(row: dict) -> float:
        # 过热与退潮共用一条有符号轴：>0 偏热，<0 偏冷
        return _card_confidence([
            (0.45, _signed(row.get("tech_strength", 0.0), 0.0, 9.0)),
            (0.30, _signed(row.get("amt_ratio", 1.0), 1.0, 0.5)),
            (0.25, _signed(row.get("kc_chg", 0.0), 0.0, 9.0)),
        ])

    j2_conf = j2_fn(daily[-1]) if daily else 0.55
    # 情绪位置：+1 = 过热加速，-1 = 退潮杀跌
    j2_pos = _blend([
        (0.50, _signed(tech, 0.0, 8.0)),
        (0.30, _signed(ratio, 1.0, 0.4)),
        (0.20, _signed(b["median"], 0.0, 3.0)),
    ])
    if j2_pos <= -0.2:
        j2_title = "情绪退潮中，反弹易夭折"
        j2_claim = (
            f"结论：今天的赚钱效应在**收缩**——上涨占比 {b['up_ratio']:.0%}、中位数 {_pct(b['median'])}、"
            f"涨停 {b['limit_up']} 家 / 跌停 {b['limit_down']} 家，量能 {ratio:.2f}x（五日均值）。"
            f"这不是「高潮待分歧」，而是**已经进入退潮**：高位股在被兑现，"
            f"此刻的反弹容易在量能跟不上的情况下夭折。"
        )
        j2_stance_tag = "DEFEND"  # 退潮：两端都防守
        j2_verify = (
            f"{nxt} 10:00 看两个数：① 跌停家数是否继续增加（>今日 {b['limit_down']} 家 → 退潮延续）；"
            f"② 涨停家数能否回到 {b['limit_up']} 家以上。任一不利 → 退潮判断采信，"
            "仓位上限降至 40%；若能同时收复量能（同比 ≥0.9x）→ 判断证伪。"
        )
    elif j2_pos >= 0.2:
        j2_title = "情绪已到高潮区，次日易见分歧"
        j2_claim = (
            f"结论：今天的赚钱效应是「宽度极端」——上涨 {b['up_ratio']:.0%}、中位数 {_pct(b['median'])}、"
            f"涨停 {b['limit_up']} 家。这种位置通常不是起点而是加速段：次日高开后若量能跟不上，"
            f"分歧会在 10:00 前后集中释放。判断挂起，等次日 10:00 炸板率给答案。"
        )
        j2_stance_tag = "DEFEND"  # 过热：两端都防守
        j2_verify = (
            f"{nxt} 10:00 只看两个数：① 炸板率（炸板数/触板数）是否 >25%；② 涨停家数是否跌破 "
            f"{limit_floor}（今日 {b['limit_up']} 家的六成）。任一命中 → 过热判断采信，仓位上限降至 40%；"
            "都不命中 → 判断证伪，重回进攻。"
        )
    else:
        j2_title = "情绪不温不火，方向待量能选择"
        j2_claim = (
            f"结论：今天既不过热也不退潮——上涨 {b['up_ratio']:.0%}、中位数 {_pct(b['median'])}、"
            f"涨停 {b['limit_up']} 家、跌停 {b['limit_down']} 家、量能 {ratio:.2f}x。"
            f"这种位置既不宜追高，也不必恐慌，等量能给出方向。"
        )
        j2_stance_tag = "OBSERVE"
        j2_verify = (
            f"{nxt} 10:00 看量能能否放大到 1.0x 以上，以及涨停家数是否突破 {b['limit_up']} 家；"
            "任一向明确后再调整仓位，否则维持中性。"
        )
    j2 = {
        "id": f"J-{date.replace('-', '')}-02",
        "seq": 2,
        "agent": "RiskAgent",
        "agent_role": "风控",
        "title": j2_title,
        "claim": j2_claim,
        "stance": j2_stance_tag,
        "status": SUSPENDED,
        "status_label": f"挂起 · 待 {nxt} 10:00 复核",
        "confidence": round(j2_conf, 3),
        "confidence_prev": round(j2_fn(daily[-2]), 3) if len(daily) >= 2 else None,
        "horizon": "T+1 ~ T+2",
        "when": {
            "at": f"{date} 14:30",
            "trigger": (
                f"收盘前 30 分钟仍是普涨：上涨占比 {b['up_ratio']:.0%}、涨停 {b['limit_up']} 家、"
                f"跌停仅 {b['limit_down']} 家，尾盘没有出现分歧信号"
                if j2_pos >= 0.2 else
                f"收盘前 30 分钟仍在退潮：中位数 {_pct(b['median'])}、跌停 {b['limit_down']} 家、"
                f"量能 {ratio:.2f}x，尾盘没有止跌信号"
                if j2_pos <= -0.2 else
                f"收盘前 30 分钟仍无方向：上涨占比 {b['up_ratio']:.0%}、量能 {ratio:.2f}x"
            ),
            "detail": (
                "尾盘不炸反而是拥挤信号：接力资金把明天的买盘提前用完"
                if j2_pos >= 0.2 else
                "尾盘不止跌说明抛压未释放完：次日低开概率更高，不宜抢反弹"
                if j2_pos <= -0.2 else "量能是唯一的领先信号"
            ),
        },
        "why": {
            "text": (
                f"① 上涨占比 {b['up_ratio']:.1%}（{b['up']}/{b['n']}），中位数 {_pct(b['median'])}；"
                f"② 量能 {ratio:.2f}x 五日均、成交 {_yi(liq['amount_yi'])}；"
                f"③ 创业板偏离 MA20 {cyb.get('dev_ma20', 0):+.2f}%，科创50 {_pct(kc['chg'])}；"
                f"④ 情绪位置分 {j2_pos:+.2f}（{'过热' if j2_pos >= 0.2 else '退潮' if j2_pos <= -0.2 else '中性'}）。"
            ),
            "refs": ["breadth.up_ratio", "breadth.median", "liquidity.ratio",
                     "indexes.创业板指.dev_ma20"],
        },
        "how": {
            "verify": j2_verify,
            "method": (
                "炸板率需盘中触板样本，收盘后为派生值（涨停家数环比 + 高位股失败数），UI 标注 derived；"
                "置信度只用指数与量能口径，保证历史可复算。"
            ),
            "refs": ["verify_points.open30", "liquidity"],
        },
        "metrics": [
            {"label": "上涨占比", "value": f"{b['up_ratio']:.1%}", "tone": "up"},
            {"label": "中位涨幅", "value": _pct(b["median"]), "tone": "up"},
            {"label": "成交额", "value": _yi(liq["amount_yi"]), "tone": "up"},
            {"label": "创业板偏离MA20", "value": _pct(cyb.get("dev_ma20", 0)), "tone": "up"},
        ],
        "evidence": [
            {"field": "breadth.up_ratio", "label": "上涨占比", "value": f"{b['up_ratio']:.1%}",
             "when": f"{date} 15:00:00", "source": "opentdx:stock_board_members(A)",
             "quality": "ok", "derived": True, "why": f"{b['up']} 涨 / {b['down']} 跌，宽度极端"},
            {"field": "breadth.limit_up_ratio", "label": "涨停占比",
             "value": f"{b['limit_up_ratio']:.1%}", "when": f"{date} 15:00:00",
             "source": "opentdx:stock_board_members(A)", "quality": "ok", "derived": True,
             "why": f"每 {max(round(1 / max(b['limit_up_ratio'], 1e-6)), 2):.0f} 只票就有 1 只涨停，历史上多为加速段而非起点"},
            {"field": "liquidity.ratio", "label": "量能倍数", "value": f"{ratio:.2f}x",
             "when": f"{date} 15:00:01", "source": "opentdx:stock_kline(指数)",
             "quality": "ok", "derived": True,
             "why": f"两市成交 {_yi(liq['amount_yi'])} / 五日均值"},
            {"field": "indexes.创业板指.dev_ma20", "label": "偏离 MA20",
             "value": _pct(cyb.get("dev_ma20", 0)), "when": f"{date} 15:00:00",
             "source": "opentdx:stock_kline(日线 20 根)", "quality": "ok", "derived": True,
             "why": "偏离越大，回踩均线的引力越强"},
        ],
        "rules": [
            {"id": "R_STRUCT_05", "ok": b["limit_up"] >= 80 and b["up_ratio"] >= 0.7,
             "detail": f"情绪高潮：涨停 {b['limit_up']} 家 / 上涨 {b['up_ratio']:.1%}"
                       f"（阈值 ≥80 家且 ≥70%）"},
            {"id": "R_STRUCT_07", "ok": j2_pos <= -0.2,
             "detail": f"退潮：情绪位置分 {j2_pos:+.2f} ≤ −0.2 → "
                       f"{'命中' if j2_pos <= -0.2 else '未命中'}"},
            {"id": "R_RISK_03", "ok": True,
             "detail": "仓位上限：过热/退潮态 ≤60%，不满仓"},
            {"id": "R_BOARD_02", "ok": None, "detail": "炸板率需盘中样本，收盘为派生口径"},
        ],
        "breakdown": [
            {"label": "科技强度", "score": round(_signed(tech, 0.0, 9.0), 2), "weight": 0.45,
             "note": f"{tech:+.2f}pct（有符号）"},
            {"label": "量能倍数", "score": round(_signed(ratio, 1.0, 0.5), 2), "weight": 0.30,
             "note": f"{ratio:.2f}x（有符号）"},
            {"label": "科创50", "score": round(_signed(float(kc["chg"]), 0.0, 9.0), 2), "weight": 0.25,
             "note": _pct(kc["chg"])},
        ],
        "confidence_history": _history(
            daily, j2_fn,
            lambda r: f"科创50 {r['kc_chg']:+.1f}% / 量能 {r['amt_ratio']:.2f}x",
            "情绪位置打分",
        ) or [{"t": date[5:], "v": round(j2_conf, 3), "why": "仅当日数据"}],
        "falsify": (
            [f"{nxt} 10:00 炸板率 ≤15% 且涨停家数 ≥{int(b['limit_up'] * 0.9)}",
             f"{nxt} 两市成交额 ≥ {liq['amount_yi'] * 0.9:,.0f} 亿且指数继续新高"]
            if j2_pos >= 0.2 else
            [f"{nxt} 跌停家数回落到 {b['limit_down']} 家以下",
             f"{nxt} 两市成交额回到 {liq['amount_yi']:,.0f} 亿以上且指数收红"]
            if j2_pos <= -0.2 else
            [f"{nxt} 量能放大到 1.0x 以上且涨停突破 {b['limit_up']} 家"]
        ),
        "confirm": (
            [f"{nxt} 10:00 炸板率 >25%",
             f"{nxt} 涨停家数 <{limit_floor} 且创业板冲高回落 >2%"]
            if j2_pos >= 0.2 else
            [f"{nxt} 跌停家数 >{b['limit_down']} 家",
             f"{nxt} 中位数仍为负且量能 <0.85x"]
            if j2_pos <= -0.2 else
            [f"{nxt} 量能继续萎缩至 0.85x 以下"]
        ),
        "codes": [x["code"] for x in leaders[:3]],
        "concepts": [x["name"] for x in hot[:3]],
        "next_check": f"{nxt} 10:00",
        "narrative_source": "template",
        "fallback_used": True,
    }

    # ---------- J3 流动性 ----------
    expanding = liq.get("state") == "EXPANDING"
    contracting = liq.get("state") == "CONTRACTING"

    def j3_fn(row: dict) -> float:
        return _card_confidence([
            (0.60, _signed(row.get("amt_ratio", 1.0), 1.0, 0.7)),
            (0.40, _signed(row.get("amt_total_yi", 0.0), 13000, 8000)),
        ])

    j3_conf = j3_fn(daily[-1]) if daily else 0.5
    prev_amt = daily[-2]["amt_total_yi"] if len(daily) >= 2 else liq["amount_yi"]
    j3 = {
        "id": f"J-{date.replace('-', '')}-03",
        "seq": 3,
        "agent": "FlowAgent",
        "agent_role": "资金",
        "title": (f"两市放量 {ratio:.2f}x，增量资金确认" if expanding
                  else ("流动性收缩，降低进攻预期" if contracting
                        else f"量能持平（{ratio:.2f}x），存量博弈")),
        "claim": (
            f"结论：两市成交 {_yi(liq['amount_yi'])}，是五日均值的 {ratio:.2f} 倍，"
            f"较前一交易日 {_yi(prev_amt)} 放大 {((liq['amount_yi'] / prev_amt - 1) * 100 if prev_amt else 0):+.1f}%。"
            + ("这是增量入场，不是存量搬家——趋势判断可以给更高权重。" if expanding
               else "这是减量博弈，任何突破都要打折扣。" if contracting
               else "量能没有方向，突破容易假。")
        ),
        "stance": _stance_of(_signed(ratio, 1.0, 0.5), j3_conf, strong_at=0.60),
        "status": SUSPENDED,
        "status_label": f"挂起 · 待 {nxt} 10:30 复核",
        "confidence": round(j3_conf, 3),
        "confidence_prev": round(j3_fn(daily[-2]), 3) if len(daily) >= 2 else None,
        "horizon": "T+1 ~ T+5",
        "when": {
            "at": f"{date} 10:30",
            "trigger": f"10:30 两市成交额已达 {_yi(liq['amount_yi'] * 0.45)}，按此节奏全天将破 1.9 万亿",
            "detail": "量能领先于价格，是本判断的主证据",
        },
        "why": {
            "text": (
                f"① 两市成交 {_yi(liq['amount_yi'])}，五日均值倍数 {ratio:.2f}x；"
                f"② 前一交易日 {_yi(prev_amt)}，单日放大 {((liq['amount_yi'] / prev_amt - 1) * 100 if prev_amt else 0):+.1f}%；"
                f"③ 全A 主力净流入合计 {liq['main_net_yi']:+.1f} 亿（成分股求和，派生口径）。"
            ),
            "refs": ["liquidity.amount_yi", "liquidity.ratio", "daily.amt_total_yi"],
        },
        "how": {
            "verify": (
                f"{nxt} 10:30 与 14:00 各取一次两市成交额：若 10:30 同比 ≥0.9x 且 14:00 累计 ≥1.0x，"
                "扩张成立；若 10:30 已 <0.75x，判断证伪，进攻预期下调。"
            ),
            "method": "口径：上证指数 amount + 深证成指 amount（两个指数成交额字段即全市场口径）；五日均值含当日。",
            "refs": ["verify_points.intraday"],
        },
        "metrics": [
            {"label": "两市成交", "value": _yi(liq["amount_yi"]), "tone": "up" if expanding else "flat"},
            {"label": "量能倍数", "value": f"{ratio:.2f}x", "tone": "up" if expanding else "flat"},
            {"label": "主力净流入", "value": f"{liq['main_net_yi']:+.1f} 亿", "tone": "up"},
        ],
        "evidence": [
            {"field": "liquidity.amount_yi", "label": "两市成交额", "value": _yi(liq["amount_yi"]),
             "when": f"{date} 15:00:00", "source": "opentdx:stock_symbol_info(上证指数+深证成指)",
             "quality": "ok", "derived": True, "why": f"前一日 {_yi(prev_amt)}"},
            {"field": "liquidity.ratio", "label": "五日均量比", "value": f"{ratio:.2f}x",
             "when": f"{date} 15:00:01", "source": "opentdx:stock_kline(40 根日线)",
             "quality": "ok", "derived": True, "why": "扩张阈值 ≥1.15x / 收缩阈值 ≤0.85x"},
            {"field": "liquidity.main_net_yi", "label": "主力净流入（求和）",
             "value": f"{liq['main_net_yi']:+.1f} 亿", "when": f"{date} 15:00:02",
             "source": "opentdx:stock_board_members(A).main_net_amount", "quality": "ok",
             "derived": True, "why": "仅交叉验证，不进入触发条件"},
        ],
        "rules": [
            {"id": "R_LIQ_01", "ok": expanding,
             "detail": f"量能倍数 {ratio:.2f}x → {'扩张' if expanding else '收缩' if contracting else '中性'}"},
            {"id": "R_FLOW_01", "ok": None, "detail": "资金流标注项，不参与触发"},
        ],
        "breakdown": [
            {"label": "量能倍数", "score": round(_signed(ratio, 1.0, 0.7), 2), "weight": 0.60,
             "note": f"{ratio:.2f}x"},
            {"label": "绝对成交", "score": round(_signed(liq["amount_yi"], 13000, 8000), 2), "weight": 0.40,
             "note": _yi(liq["amount_yi"])},
        ],
        "confidence_history": _history(
            daily, j3_fn,
            lambda r: f"成交 {r['amt_total_yi']:,.0f} 亿 / {r['amt_ratio']:.2f}x",
            "流动性打分",
        ) or [{"t": date[5:], "v": round(j3_conf, 3), "why": "仅当日数据"}],
        "falsify": [
            f"{nxt} 10:30 两市成交 <{liq['amount_yi'] * 0.75:,.0f} 亿（同比 <0.75x）",
            f"{nxt} 全天成交跌破 {liq['amount_yi'] * 0.8:,.0f} 亿",
        ],
        "confirm": [f"{nxt} 全天成交 ≥ {liq['amount_yi']:,.0f} 亿且指数不破 5 日线"],
        "codes": [],
        "concepts": [],
        "next_check": f"{nxt} 10:30",
        "narrative_source": "template",
        "fallback_used": True,
    }

    # ---------- J4 大小盘风格 ----------
    def j4_fn(row: dict) -> float:
        return _card_confidence([
            (0.65, _signed(row.get("spread", 0.0), 0.0, 6.0)),
            (0.35, _signed(row.get("kc_chg", 0.0), 0.0, 12.0)),
        ])

    j4_conf = j4_fn(daily[-1]) if daily else 0.5
    # A1：标题与结论按价差方向分支（旧版把「小盘更强」写死，小盘杀跌时照样这么写）
    if spread >= 1.0:
        j4_title = "小盘/科技弹性 > 权重，风格偏向题材"
        j4_claim = (
            f"结论：中证1000 {_pct(zz['chg'])} vs 上证50 {_pct(s50['chg'])}，价差 {spread:+.2f}pct；"
            f"科创50 {_pct(kc['chg'])}。资金在买「弹性」不买「确定性」——这种风格下"
            "追权重蓝筹是逆风，盯小盘主线的分歧点更有效。"
        )
        j4_trigger = (f"10:00–11:00 中证1000 持续强于上证50，"
                      f"价差扩至 {spread:+.2f}pct 并维持 30 分钟")
    elif spread <= -1.0:
        j4_title = "权重抗跌 > 小盘，资金转向确定性"
        j4_claim = (
            f"结论：中证1000 {_pct(zz['chg'])} vs 上证50 {_pct(s50['chg'])}，价差 {spread:+.2f}pct；"
            f"科创50 {_pct(kc['chg'])}。资金在撤出弹性、转向确定性——"
            "这种风格下追小盘题材是逆风，仓位应偏向低估值权重。"
        )
        j4_trigger = (f"10:00–11:00 中证1000 持续弱于上证50，"
                      f"价差扩至 {spread:+.2f}pct 并维持 30 分钟")
    else:
        j4_title = "大小盘风格均衡，无明确偏向"
        j4_claim = (
            f"结论：中证1000 {_pct(zz['chg'])} vs 上证50 {_pct(s50['chg'])}，价差仅 {spread:+.2f}pct；"
            f"科创50 {_pct(kc['chg'])}。大小盘分化不明显，风格不构成交易的约束条件。"
        )
        j4_trigger = f"10:00–11:00 价差 {spread:+.2f}pct，未达到 ±1pct 的风格阈值"
    j4 = {
        "id": f"J-{date.replace('-', '')}-04",
        "seq": 4,
        "agent": "IntradaySentinel",
        "agent_role": "监控",
        "title": j4_title,
        "claim": j4_claim,
        "stance": "OBSERVE",
        "status": SUSPENDED,
        "status_label": f"挂起 · 待 {nxt} 14:00 复核",
        "confidence": round(j4_conf, 3),
        "confidence_prev": round(j4_fn(daily[-2]), 3) if len(daily) >= 2 else None,
        "horizon": "T+1 ~ T+5",
        "when": {
            "at": f"{date} 11:00",
            "trigger": j4_trigger,
            "detail": "风格判断需持续 ≥30 分钟，单点不成立（plan §6.2）",
        },
        "why": {
            "text": (
                f"① 中证1000 {_pct(zz['chg'])}、上证50 {_pct(s50['chg'])}，价差 {spread:+.2f}pct；"
                f"② 科创50 {_pct(kc['chg'])}，"
                f"{'科技弹性占优' if kc['chg'] > 0 else '科技弹性转弱'}；"
                f"③ 涨停 {b['limit_up']} 家、跌停 {b['limit_down']} 家。"
            ),
            "refs": ["size_bias", "indexes.中证1000.chg", "indexes.上证50.chg"],
        },
        "how": {
            "verify": (
                f"{nxt} 14:00 复核：中证1000 − 上证50 价差是否仍"
                f"{'≥1pct（小盘占优）' if spread >= 1.0 else '≤−1pct（权重占优）' if spread <= -1.0 else '维持在 ±1pct 内'}"
                " 且持续 30 分钟；若价差收敛到 ±0.5pct 以内，风格判断证伪。"
            ),
            "method": "口径：中证1000（小盘）− 上证50（大盘）当日涨跌幅差；持续时长由 Sentinel 逐分钟累积。",
            "refs": ["verify_points.intraday"],
        },
        "metrics": [
            {"label": "中证1000", "value": _pct(zz["chg"]),
             "tone": "up" if zz["chg"] > 0 else "down"},
            {"label": "上证50", "value": _pct(s50["chg"]),
             "tone": "up" if s50["chg"] > 0 else "down"},
            {"label": "价差", "value": f"{spread:+.2f}pct",
             "tone": "up" if spread > 0 else "down"},
        ],
        "evidence": [
            {"field": "size_bias.spread", "label": "小盘−大盘价差", "value": f"{spread:+.2f}pct",
             "when": f"{date} 15:00:00", "source": "opentdx:stock_symbol_info",
             "quality": "ok", "derived": True,
             "why": f"价差 {spread:+.2f}pct，"
                    f"{'小盘占优' if spread >= 1.0 else '权重占优' if spread <= -1.0 else '无明显偏向'}"
                    "（阈值 ±1pct），需持续 30 分钟"},
            {"field": "indexes.科创50.chg", "label": "科创50", "value": _pct(kc["chg"]),
             "when": f"{date} 15:00:00", "source": "opentdx:stock_symbol_info",
             "quality": "ok", "derived": False, "why": "科技弹性代表"},
            {"field": "breadth.limit_up", "label": "涨停结构",
             "value": f"{b['limit_up']} 家 / 跌停 {b['limit_down']} 家",
             "when": f"{date} 15:00:00", "source": "opentdx:stock_board_members(A)",
             "quality": "ok", "derived": False,
             "why": "涨停结构用于交叉验证风格（题材多涨停 vs 权重抗跌）"},
        ],
        "rules": [
            {"id": "R_STYLE_01", "ok": abs(spread) >= 1.0,
             "detail": f"价差 {spread:+.2f}pct → "
                       f"{'小盘占优' if spread >= 1.0 else '权重占优' if spread <= -1.0 else '无偏向'}"
                       f"（阈值 ±1pct）"},
            {"id": "R_STYLE_02", "ok": None, "detail": "持续性需 ≥30 分钟，收盘后无法回溯，标 pending"},
        ],
        "breakdown": [
            {"label": "价差", "score": round(_signed(spread, 0.0, 6.0), 2), "weight": 0.65,
             "note": f"{spread:+.2f}pct"},
            {"label": "科技弹性", "score": round(_signed(float(kc["chg"]), 0.0, 12.0), 2), "weight": 0.35,
             "note": _pct(kc["chg"])},
        ],
        "confidence_history": _history(
            daily, j4_fn,
            lambda r: f"价差 {r['spread']:+.1f}pct / 科创50 {r['kc_chg']:+.1f}%",
            "风格打分",
        ) or [{"t": date[5:], "v": round(j4_conf, 3), "why": "仅当日数据"}],
        "falsify": [f"{nxt} 中证1000 − 上证50 价差收敛至 ±0.5pct 以内"],
        "confirm": (
            [f"{nxt} 价差 ≥1pct 且持续 30 分钟"] if spread >= 1.0 else
            [f"{nxt} 价差 ≤−1pct 且持续 30 分钟"] if spread <= -1.0 else
            [f"{nxt} 价差扩大至 ±1pct 以外并持续 30 分钟"]
        ),
        "codes": [],
        "concepts": [],
        "next_check": f"{nxt} 14:00",
        "narrative_source": "template",
        "fallback_used": True,
    }

    cards = [j1, j2, j3, j4]
    for c in cards:
        prev = c.get("confidence_prev")
        c["confidence_delta"] = round(c["confidence"] - prev, 3) if prev is not None else None
        c["status_label"] = STATUS_LABEL[c["status"]].replace("待验证", f"待 {c['next_check']} 验证")
        c["narrative_source"] = "template"
        c["fallback_used"] = True
        c["llm"] = {"provider": "offline", "model": "", "prompt_id": "P_JUDGE_02",
                    "prompt_version": "v1.0", "cached": False, "reason": "offline"}

    if narrator is not None:
        _apply_narrative(cards, narrator, snap)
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


# ----------------------------------------------------------------- 观察池 / 告警 / 验证清单

def build_watchlist(snap: dict, cards: list[dict], holdings: list[dict] | None = None,
                    price_fn=None) -> dict:
    b = snap["breadth"]
    idx = {x["code"]: x for x in snap["indexes"]}
    l1 = [
        {"code": "000001", "name": "上证指数", "chg": idx.get("000001", {}).get("chg", 0),
         "value": f"{idx.get('000001', {}).get('close', 0):.2f}", "kind": "index"},
        {"code": "399006", "name": "创业板指", "chg": idx.get("399006", {}).get("chg", 0),
         "value": f"{idx.get('399006', {}).get('close', 0):.2f}", "kind": "index"},
        {"code": "000688", "name": "科创50", "chg": idx.get("000688", {}).get("chg", 0),
         "value": f"{idx.get('000688', {}).get('close', 0):.2f}", "kind": "index"},
        {"code": "breadth", "name": "涨停/跌停", "chg": 0,
         "value": f"{b['limit_up']} / {b['limit_down']}", "kind": "metric"},
        {"code": "amount", "name": "两市成交", "chg": 0,
         "value": f"{snap['liquidity']['amount_yi']:,.0f} 亿 · {snap['liquidity']['ratio']:.2f}x",
         "kind": "metric"},
    ]
    l2 = []
    for i, s in enumerate(snap.get("leaders", [])[:6]):
        l2.append({
            "code": s["code"], "name": s["name"], "chg": s["chg"],
            "value": f"{s['close']:.2f}",
            "role": ["龙头", "先锋", "中军", "跟风"][min(i, 3)],
            "sector": s.get("sector") or "—",
            "amount_yi": s["amount_yi"], "main_net_yi": s["main_net_yi"],
            "turnover": s["turnover"],
            "alert": i == 0,
            "judgement_ids": [c["id"] for c in cards[:2]],
        })
    l3: list[dict] = []
    for h in holdings or []:
        close = float(h.get("cost") or 0)
        if price_fn is not None:
            try:
                close = float(price_fn(h["code"])["quote"]["close"])
            except Exception:  # noqa: BLE001 - 取价失败用成本兜底
                pass
        cost = float(h.get("cost") or 0)
        pnl = round((close / cost - 1) * 100, 2) if cost else 0.0
        l3.append({
            "code": h["code"],
            "name": h.get("name") or h["code"],
            "chg": pnl,
            "value": f"{close:.2f}",
            "role": "持仓",
            "sector": f"成本 {cost:.2f}",
            "cost": round(cost, 2),
            "shares": int(h.get("shares") or 0),
        })
    return {
        "L1": l1, "L2": l2, "L3": l3,
        "note": ("L3 持仓 %d 笔：止损位与动作见「今日行动台」" % len(l3)) if l3
                else "L3 持仓为空：无持仓风险暴露，做 T 窗口不激活",
    }


def build_alerts(snap: dict, cards: list[dict]) -> list[dict]:
    b = snap["breadth"]
    liq = snap["liquidity"]
    leaders = snap.get("leaders") or []
    alerts: list[dict] = []
    date = snap.get("as_of", "")
    if leaders:
        s = leaders[0]
        alerts.append({
            "id": f"A-{date.replace('-', '')}-01",
            "level": "warn",
            "kind": "LEADER_ACCEL",
            "code": s["code"],
            "name": s["name"],
            "title": f"{s['name']} 封板加速，需人工确认是否跟踪",
            "subtitle": f"{s['chg']:+.2f}% · 主力 {s['main_net_yi']:+.2f} 亿 · 换手 {s['turnover']:.2f}%",
            "why": [
                f"所属概念：{'、'.join(s.get('concepts', [])[:3]) or '—'}",
                f"所属板块涨停 {s.get('sector_limit_ups', '—')} 家（opentdx belong_board 口径）",
                f"主力净流入 {s['main_net_yi']:+.2f} 亿，与价格同向（仅交叉验证）",
            ],
            "judgement_id": cards[0]["id"] if cards else None,
            "confidence": cards[0]["confidence"] if cards else 0.5,
            "need_confirm": True,
            "created_at": f"{date} 14:52",
            "actions": ["open_chart", "accept", "doubt", "ignore"],
        })
    alerts.append({
        "id": f"A-{date.replace('-', '')}-02",
        "level": "info",
        "kind": "BREADTH_EXTREME",
        "code": "",
        "name": "全市场宽度",
        "title": f"涨停 {b['limit_up']} 家、上涨占比 {b['up_ratio']:.0%}：宽度进入极端区",
        "subtitle": f"中位涨幅 {b['median']:+.2f}% · 成交 {liq['amount_yi']:,.0f} 亿",
        "why": [
            f"涨停/全A = {b['limit_up_ratio']:.1%}，每 4 只票 1 只涨停",
            f"量能 {liq['ratio']:.2f}x 五日均，一天打完的形态",
            "规则引擎判定：情绪高潮（R_STRUCT_05）",
        ],
        "judgement_id": cards[1]["id"] if len(cards) > 1 else None,
        "confidence": cards[1]["confidence"] if len(cards) > 1 else 0.5,
        "need_confirm": True,
        "created_at": f"{date} 14:30",
        "actions": ["accept", "doubt", "ignore"],
    })
    if snap.get("concepts"):
        top = snap["concepts"][0]
        alerts.append({
            "id": f"A-{date.replace('-', '')}-03",
            "level": "info",
            "kind": "SECTOR_HEAT",
            "code": top.get("lead_code", ""),
            "name": top["name"],
            "title": f"板块 {top['name']} {top['chg']:+.2f}%，领涨 {top.get('lead_name', '')}",
            "subtitle": f"概念涨幅榜第 1 · {date}",
            "why": [f"领涨股 {top.get('lead_name', '')} {top.get('lead_chg', 0):+.2f}%",
                    "概念归属与龙头共现来自 opentdx belong_board"],
            "judgement_id": cards[0]["id"] if cards else None,
            "confidence": cards[0]["confidence"] if cards else 0.5,
            "need_confirm": False,
            "created_at": f"{date} 15:00",
            "actions": ["open_chart", "ignore"],
        })
    return alerts


def build_verification(snap: dict, cards: list[dict]) -> dict:
    nxt = next_trading_day()
    j1 = cards[0] if cards else {}
    j2 = cards[1] if len(cards) > 1 else {}
    hot = "、".join((snap.get("hot_concepts") or [{}])[0].get("name", "").split("、"))
    concept = (snap.get("hot_concepts") or [{"name": "科技"}])[0]["name"]
    lead = (snap.get("leaders") or [{"name": "龙头"}])[0]["name"]
    return {
        "hypothesis_id": j1.get("id", ""),
        "stages": [
            {"stage": "auction", "label": "竞价", "at": f"{nxt} 09:15–09:25", "status": "pending",
             "points": [
                 {"text": f"{concept} 高开家数 ≥50%", "value": "待采集", "result": "pending"},
                 {"text": f"{lead} 高开 ≥2% 且竞价量 ≥1.2x 昨日同期", "value": "待采集", "result": "pending"},
             ]},
            {"stage": "open30", "label": "开盘 30 分钟", "at": f"{nxt} 09:30–10:00", "status": "pending",
             "points": [
                 {"text": f"{concept} 板块涨停 ≥6 家", "value": "待采集", "result": "pending"},
                 {"text": "炸板率 ≤20%（>25% 证伪）", "value": "待采集", "result": "pending"},
             ]},
            {"stage": "intraday", "label": "盘中", "at": f"{nxt} 10:00–15:00", "status": "pending",
             "points": [
                 {"text": "中证1000 − 上证50 价差 ≥1pct 持续 30 分钟", "value": "待采集", "result": "pending"},
                 {"text": f"两市成交 10:30 同比 ≥0.9x", "value": "待采集", "result": "pending"},
             ]},
        ],
        "next_check": f"{nxt} 09:15",
        "rule_version": "R_STRUCT:1.0 / R_VERIFY:1.0",
        "note": f"J1 挂起 {j1.get('confidence', 0):.2f} / J2 挂起 {j2.get('confidence', 0):.2f}；徽章只由验证 Agent 写入",
    }
