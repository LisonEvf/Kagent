"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations


from kagent.live.judgements_parts.counterparts import (
    _apply_narrative, _attach_counterparts, _build_checks,
)
from kagent.live.judgements_parts.scoring import (
    STATUS_LABEL, SUSPENDED, _blend, _card_confidence, _history, _pct,
    _calibrated_confidence, _fmt_signed, _num, _signed, _stance_of, _tone, _yi,
)
from kagent.live.judgements_parts.rotation_card import build_rotation_card
from kagent.live.service import next_trading_day

# ----------------------------------------------------------------- 判断卡

def build_judgements(snap: dict, narrator=None) -> list[dict]:
    """构建 4 张挂起判断卡。

    ``narrator``（可选）：``JudgementNarrator``。只覆盖五个**文本**字段
    （title / claim / when.trigger / why.text / how.verify），
    数值、置信度、规则与证伪条件不经过 LLM；失败自动保留规则模板。
    """
    # 顶层块一律 ``.get()``：取数失败/降级时这些键可能根本不存在。
    # 硬取 ``snap["breadth"]`` 会让**整批卡**一个都出不来 ——
    # 下面各处已经写了「缺一项按数据不足处理」，入口却先崩了，那套防护等于没有。
    # 顶层块一律 ``.get()``：取数失败/降级时这些键可能根本不存在。
    # 硬取 ``snap["breadth"]`` 会让**整批卡**一个都出不来 ——
    # 下面各处已经写了「缺一项按数据不足处理」，入口却先崩了，那套防护等于没有。
    #
    # 另外把 breadth 的常用字段补齐默认值：下游有 5 处 ``b["limit_up"]`` 这类裸取，
    # 逐个加 ``.get`` 既啰嗦又容易漏，在入口补齐一次更不容易出错。
    # 默认值全部取「不会触发告警的安静值」（0 家涨停 / 50% 上涨），
    # 而不是 0.0 那种会让 `>= 0.7` 意外成立的值。
    b = {
        "limit_up": 0, "limit_down": 0, "up_ratio": 0.5, "median": 0.0,
        "up": 0, "down": 0, "touched_limit": 0, "fail_limit": 0, "fail_rate": 0.0,
        "amount_yi": 0.0, "limit_up_ratio": 0.0, "limit_down_ratio": 0.0,
        "up_lt5": 0, "down_lt5": 0, "fail_limit_ratio": 0.0, "flat": 0, "n": 0,
        **(snap.get("breadth") or {}),
    }
    liq = snap.get("liquidity") or {}
    daily = snap.get("daily") or []
    date = snap.get("as_of", "")
    nxt = next_trading_day()
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    # 指数的 ``chg`` 盘前/取数失败时会是 None，甚至整条不存在。
    # 这里统一保证「键一定在」（值可以是 None），下游就能放心用 ``kc['chg']``，
    # 而 ``_pct(None)`` 已按「待开盘」处理。真正要防的是 ``float(None)``
    # 与 ``None > 0`` 这两类**运算**，已在各自位置单独处理。
    def _idx(code: str, **dflt) -> dict:
        got = dict(idx.get(code) or {})
        got.setdefault("chg", None)
        got.setdefault("close", 0.0)
        got.setdefault("dev_ma20", None)
        for k, v in dflt.items():
            got.setdefault(k, v)
        return got

    kc = _idx("000688")
    cyb = _idx("399006")
    zz = _idx("000852")
    s50 = _idx("000016")
    hot = snap.get("hot_concepts") or []
    from kagent.live import roles as role_rules

    amount_leaders = (snap.get("active_amount_leaders")
                      or snap.get("leaders") or [])
    market_leaders = role_rules.resolve_market_leaders(snap)
    ratio = float(liq.get("ratio") or 1.0)
    spread = float((snap.get("size_bias") or {}).get("spread") or 0.0)
    # 盘前部分指数还没有报价（chg=None）：不要 float(None) 炸掉整张卡。
    # 缺一项用另一项，两项都缺记 None（下游按「数据不足」处理）。
    _kc_c, _cyb_c = kc.get("chg"), cyb.get("chg")
    if _kc_c is None and _cyb_c is None:
        tech = None
    elif _kc_c is None:
        tech = round(float(_cyb_c), 2)
    elif _cyb_c is None:
        tech = round(float(_kc_c), 2)
    else:
        tech = round(0.6 * float(_kc_c) + 0.4 * float(_cyb_c), 2)

    # 补齐键：真实数据里 lead 的 ``chg`` 可能是 None，下游有 ``lead['chg']:+.2f``
    # 这类格式化，None 会抛 TypeError。（缺 key 与 key=None 都要挡住。）
    lead = {"name": "—", "code": "", "chg": 0.0, "main_net_yi": 0.0, "concepts": []}
    if market_leaders:
        lead.update(market_leaders[0] or {})
    if lead.get("chg") is None:
        lead["chg"] = 0.0
    if lead.get("main_net_yi") is None:
        lead["main_net_yi"] = 0.0
    hot_names = "、".join(x["name"] for x in hot[:3]) if hot else "科技"
    concept_text = "、".join(f"{x['name']}（{x['count']} 只强势股/涨停 {x['limit_ups']} 家）"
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
        j1_takeaway = "可关注主线；等买点，不追高。"
        j1_claim = (
            f"结论：市场把 {hot_names} 当成主线在抱团——涨停 {b['limit_up']} 家集中在同一批"
            f"芯片/算力概念里（{hot[0]['name'] if hot else '科技'}板块涨停 {sector_lu_today} 家），"
            f"科创50 {_pct(kc['chg'])}、创业板 {_pct(cyb['chg'])}，量能 {ratio:.2f}x。"
            f"这里可能不是普涨，而是「单一主线加速」，一旦情绪龙头分歧，回撤会同步放大。"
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
            f"{hot_names} 09:45 前涨停 ≥{verify_lu} 家，情绪龙头封板不晚于昨日",
        ]
    elif j1_dir <= -0.15:
        j1_title = f"主线转弱：{hot_names} 高标分化"
        j1_takeaway = "不买；高标反弹不追。"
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
            f"{nxt} 竞价 {hot_names} 高开家数 ≥60% 且情绪龙头高开 ≥2%",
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
        j1_takeaway = "方向不明；不追涨杀跌。"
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
        "takeaway": j1_takeaway,
        "stance": _stance_of(j1_dir, j1_conf),
        "status": SUSPENDED,
        "status_label": f"挂起 · 待 {nxt} 竞价",
        "confidence": round(j1_conf, 3),
        "confidence_prev": round(j1_fn(daily[-2]), 3) if len(daily) >= 2 else None,
        "horizon": "T+1 ~ T+3",
        "when": {
            "at": f"{date} 09:45",
            "trigger": (
            f"科创50 半小时内拉升 "
            f"{_pct(kc['chg'] * 0.35) if kc.get('chg') is not None else '待开盘'}，"
            f"进一步走强且量能同步放大"
                if j1_dir >= 0.15 else
                f"科创50 半小时内跌破昨日收盘并放量，涨停 {b['limit_up']} 家继续收缩"
                if j1_dir <= -0.15 else
                "科创50 与量能在 09:45 前给出方向"
            ),
            "detail": (
                f"全A 涨停 {b['limit_up']} 家，集中度向 {hot_names} 收敛"
                if j1_dir >= 0.15 else
                f"今日涨停 {b['limit_up']} 家、跌停 {b['limit_down']} 家，量能 {ratio:.2f}x，观察是否延续收缩"
            ),
        },
        "why": {
            "text": (
                f"① 涨停 {b['limit_up']} 家（占全A {b['limit_up_ratio']:.1%}），其中 "
                f"{concept_text}；② 科创50 {_pct(kc['chg'])}、创业板 {_pct(cyb['chg'])}，"
                f"科技强度 {_fmt_signed(tech)}pct；③ 情绪龙头 {lead['name']} {_fmt_signed(lead['chg'])}%、"
                f"主力净流入 {lead.get('main_net_yi', 0):+.2f} 亿；④ 量能 {ratio:.2f}x 五日均。"
            ),
            "refs": ["breadth.limit_up", "hot_concepts", "indexes.科创50.chg", "market_emotion_leaders[0]",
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
            # ``chg`` 可能是 None（指数取数失败/测试夹具缺字段）。
            # 直接 ``None > 0`` 会抛 TypeError，把整张卡的生成打挂 ——
            # 实测踩到：test_strategy.py 里一个缺 chg 的夹具就让 /action 500。
            # 取不到就说"flat"，而不是崩。
            {"label": "科创50", "value": _pct(kc.get("chg")),
             "tone": _tone(kc.get("chg"))},
            {"label": "量能倍数", "value": f"{ratio:.2f}x", "tone": "up" if ratio >= 1 else "down"},
        ],
        "evidence": [
            {"field": "breadth.limit_up", "label": "涨停家数", "value": f"{b['limit_up']} 家",
             "when": f"{date} 15:00:00", "source": "opentdx:stock_board_members(A)",
             "quality": "ok", "derived": False,
             "why": (f"占全A {b['limit_up_ratio']:.1%}，达到「情绪高潮」阈值（≥80 家）"
                     if b["limit_up"] >= 80 else
                     f"占全A {b['limit_up_ratio']:.1%}，未达到「情绪高潮」阈值（80 家）")},
            {"field": "hot_concepts", "label": "抱团概念", "value": concept_text,
             "when": f"{date} 15:00:02", "source": "opentdx:stock_belong_board",
             "quality": "ok", "derived": False,
            "why": "概念共现计数来自强势股真实板块归属，非人工选板块"},
            {"field": "indexes.科创50.chg", "label": "科创50 涨幅", "value": _pct(kc["chg"]),
             "when": f"{date} 15:00:00", "source": "opentdx:stock_symbol_info",
             "quality": "ok", "derived": False,
             "why": f"收盘 {_num(kc.get('close'))}，偏离 MA20 {_fmt_signed(kc.get('dev_ma20'))}%"},
            {"field": "market_emotion_leaders[0]", "label": "市场情绪龙头",
             "value": f"{lead['name']} {_fmt_signed(lead.get('chg'))}% / 主力 {_fmt_signed(lead.get('main_net_yi'))} 亿",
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
             "detail": f"R_STRUCT_02（抱团方向分）：科创50/创业板/量能加权方向分 "
                       f"{j1_dir:+.2f}，阈值 ≥0.15 → "
                       f"{'命中' if j1_dir >= 0.15 else '未命中'}"
                       f"（焦点 {hot[0]['name'] if hot else '—'}）"},
            {"id": "R_STRUCT_05", "ok": b["limit_up"] >= 80 and b["up_ratio"] >= 0.7,
             "detail": f"情绪高潮：涨停 ≥80 且上涨占比 ≥70% → "
                       f"{'命中' if (b['limit_up'] >= 80 and b['up_ratio'] >= 0.7) else '未命中'}"
                       f"（涨停 {b['limit_up']} 家 / 上涨 {b['up_ratio']:.1%}）"},
            {"id": "R_DIR_01", "ok": j1_dir >= 0.15,
             "detail": f"方向分 {j1_dir:+.2f}（科技强度 {_fmt_signed(tech)}pct、量能 {ratio:.2f}x，阈 ±0.15）"},
            {"id": "R_FLOW_01", "ok": None,
             "detail": "资金流仅标注，不参与触发条件判定"},
        ],
        "breakdown": [
            {"label": "科技强度", "score": round(_signed(tech, 0.0, 12.0), 2), "weight": 0.55,
             "note": f"{_fmt_signed(tech)}pct（有符号，下跌为负）"},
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
        "codes": [x["code"] for x in amount_leaders[:5]],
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
        j2_takeaway = "反弹不追；等 10:00 验证。"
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
        j2_takeaway = "不追高；等 10:00 分歧释放。"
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
        j2_takeaway = "不追高，也不恐慌；等量能。"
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
        "takeaway": j2_takeaway,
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
                f"② 量能 {ratio:.2f}x 五日均、成交 {_yi(liq.get('amount_yi') or 0.0)}；"
                f"③ 创业板偏离 MA20 {_fmt_signed(cyb.get('dev_ma20') or 0.0)}%，"
                f"科创50 {_pct(kc['chg'])}；"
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
             "note": f"{_fmt_signed(tech)}pct（有符号）"},
            {"label": "量能倍数", "score": round(_signed(ratio, 1.0, 0.5), 2), "weight": 0.30,
             "note": f"{ratio:.2f}x（有符号）"},
            # 科创50 涨幅可能缺失（取数失败/测试夹具缺字段）。
            # ``float(None)`` 会抛 TypeError 把整张卡打挂 —— 实测踩到。
            # 取不到 → 该项记 0 分，并在 note 里写清「缺数据」，
            # 不能让它悄悄消失（那样权重和就不对了），也不能假装是 0%。
            {"label": "科创50",
             "score": (round(_signed(float(kc["chg"]), 0.0, 9.0), 2)
                       if kc.get("chg") is not None else 0.0),
             "weight": 0.25,
             "note": (f"{kc['chg']:+.2f}pct（有符号）" if kc.get("chg") is not None
                      else "缺数据（不参与打分）")},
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
        "codes": [x["code"] for x in amount_leaders[:3]],
        "concepts": [x["name"] for x in hot[:3]],
        "next_check": f"{nxt} 10:00",
        "narrative_source": "template",
        "fallback_used": True,
    }

    # ---------- J3 流动性 ----------
    expanding = liq.get("state") == "EXPANDING"
    contracting = liq.get("state") == "CONTRACTING"

    def j3_fn(row: dict) -> float:
        # 量能比是**唯一的流动方向信号**，占绝对权重；
        # 绝对成交额只作「市场体量」背景，低权且中性点定在长期中枢——
        # 它单独说明不了"放量"，它大只代表市场大（实测 19,175 亿曾被误判成 +0.77 高位）。
        return _card_confidence([
            (0.85, _signed(row.get("amt_ratio", 1.0), 1.0, 0.5)),
            (0.15, _signed(row.get("amt_total_yi", 0.0), 15000, 8000)),
        ])

    j3_conf = j3_fn(daily[-1]) if daily else 0.5
    prev_amt = daily[-2]["amt_total_yi"] if len(daily) >= 2 else liq["amount_yi"]
    j3_takeaway = ("放量可关注；不追高。" if expanding
                   else ("缩量；别把突破当真。" if contracting
                         else "量能没方向；别把突破当真。"))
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
        "takeaway": j3_takeaway,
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
            {"label": "量能倍数", "score": round(_signed(ratio, 1.0, 0.5), 2), "weight": 0.85,
             "note": f"{ratio:.2f}x（流动方向主信号）"},
            {"label": "绝对成交", "score": round(_signed(liq["amount_yi"], 15000, 8000), 2),
             "weight": 0.15, "note": f"{_yi(liq['amount_yi'])}（体量背景，不作方向）"},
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

    # 盘中累计/全天均量能比不可比：不能拿 0.17x 给 J3 判“收缩 → DEFEND 高分”，
    # 否则它会在 09:41 直接成为 gate.veto_card，把全天锁成不开新仓。
    _same_time = liq.get("ratio_same_time", liq.get("same_time_ratio"))
    _intraday_static = bool(snap.get("_intraday_partial")) and _same_time is None
    if _intraday_static:
        j3["title"] = f"盘中量能口径待归一（累计/全天均 {ratio:.2f}x），暂不作方向"
        j3["claim"] = (
            f"结论：盘中累计成交 {_yi(liq['amount_yi'])}，是前5日全天均值的 {ratio:.2f} 倍；"
            "该口径没有做同时点归一，不能据此判放量/缩量或减量博弈，等收盘或同时点数据复核。"
        )
        j3["stance"] = "OBSERVE"
        j3["confidence"] = round(min(max(j3_conf, 0.30), 0.55), 3)
        j3["confidence_prev"] = None
        j3["confidence_delta"] = None
        j3["status_label"] = f"挂起 · 量能待归一（{j3['next_check']} 复核）"
        j3["why"]["text"] = (
            f"① 两市累计成交 {_yi(liq['amount_yi'])}，前5日全天均倍数 {ratio:.2f}x"
            "（累计/全天均，非同时点，方向不可判）；"
            f"② 前一交易日 {_yi(prev_amt)}，单日放大 "
            f"{((liq['amount_yi'] / prev_amt - 1) * 100 if prev_amt else 0):+.1f}%；"
            f"③ 全A 主力净流入合计 {liq['main_net_yi']:+.1f} 亿（派生口径）。"
        )
        j3["how"]["verify"] = (
            "盘中累计/全天均口径不做放量/缩量确认；等 ratio_same_time（同时点量能比）"
            "或收盘后按全天成交额复核。"
        )
        j3["rules"] = [
            {"id": "R_LIQ_01", "ok": None,
             "detail": f"累计/全天均 {ratio:.2f}x：非同时点，量能方向未判定"},
            {"id": "R_FLOW_01", "ok": None, "detail": "资金流标注项，不参与触发"},
        ]
        j3["metrics"][1]["tone"] = "flat"
        j3["falsify"] = [f"{nxt} 收盘后按全天成交额与5日均值复核（盘中不做缩量证伪）"]
        j3["confirm"] = [f"{nxt} 收盘后全天成交额与5日均值复核"]
    elif _same_time is not None:
        # 有真正的同时点量能比（data/intraday 前5日同一 HH:MM 累计均额）。
        # 不能再套“五日均值倍数 / 较前一交易日放大 x%”的旧文案：那是全天口径，
        # 与盘中累计成交额直接相比会再次制造“-53% 只是早盘”的假判断。
        _sr = float(_same_time)
        _meta = liq.get("ratio_same_time_meta") or {}
        _avg_st = float(_meta.get("avg_same_time_yi") or 0.0)
        _mins = str(_meta.get("minute") or "")
        _pdays = int(_meta.get("prior_days") or 0)
        _s_exp = _sr >= 1.15
        _s_con = _sr <= 0.85
        _live_conf = _card_confidence([
            (0.85, _signed(_sr, 1.0, 0.5)),
            (0.15, _signed(liq["amount_yi"], 15000, 8000)),
        ])
        j3["title"] = (f"两市同时点放量 {_sr:.2f}x，增量资金确认" if _s_exp
                       else (f"两市同时点收缩 {_sr:.2f}x，降低进攻预期" if _s_con
                             else f"同时点量能持平（{_sr:.2f}x），存量博弈"))
        j3["claim"] = (
            f"结论：盘中累计成交 {_yi(liq['amount_yi'])}，是前{_pdays or 'N'}日同一时刻"
            f"（{_mins or '—'}）累计均额 {_yi(_avg_st)}的 {_sr:.2f} 倍。"
            + ("这是同时点放量，不是拿早盘累计去比全天均额。" if _s_exp
               else "同时点量能收缩，任何突破都要打折扣。" if _s_con
               else "同时点量能没有方向，突破容易假。")
        )
        # 0.85–1.15 是中性带：文案写“量能没有方向”，stance 也不能给 DEFEND。
        j3["stance"] = (_stance_of(_signed(_sr, 1.0, 0.5), _live_conf, strong_at=0.60)
                        if (_s_exp or _s_con) else "OBSERVE")
        j3["confidence"] = round(_live_conf, 3)
        j3["confidence_prev"] = None
        j3["confidence_delta"] = None
        j3["when"]["trigger"] = (
            f"{_mins or '当前'} 同时点量能 {_sr:.2f}x（前{_pdays or 'N'}日同刻均额 "
            f"{_yi(_avg_st)}）；10:30 / 14:00 再看同刻能否站稳 0.9x / 1.0x"
        )
        j3["why"]["text"] = (
            f"① 盘中累计成交 {_yi(liq['amount_yi'])}；前{_pdays or 'N'}日同一时刻（{_mins or '—'}）"
            f"累计均额 {_yi(_avg_st)}，同时点量能 {_sr:.2f}x；"
            f"② 前一日全天 {_yi(prev_amt)}（仅背景，不与盘中累计直接比）；"
            f"③ 全A 主力净流入合计 {liq['main_net_yi']:+.1f} 亿（成分股求和，派生口径）。"
        )
        j3["how"]["verify"] = (
            "10:30 与 14:00 各取一次同一时刻的历史均值重算同时点量能："
            "≥0.9x / ≥1.0x 才算扩张；<0.75x 才证伪。全天同比不看盘中累计。"
        )
        j3["how"]["method"] = (
            f"口径：当前累计成交额 / 前{_pdays or 'N'}日 data/intraday 同一 HH:MM 累计成交额均值"
            "（price×vol×100 全A汇总）；不是全天同比。"
        )
        j3["metrics"][1] = {"label": "同时点量能比", "value": f"{_sr:.2f}x",
                            "tone": "up" if _s_exp else "flat"}
        j3["evidence"][0]["why"] = f"前一日全天 {_yi(prev_amt)}（背景；盘中累计不可直接比）"
        j3["evidence"][1].update({
            "label": "同时点量能比", "value": f"{_sr:.2f}x",
            "when": f"{date} {_mins or '—'}", "source": "data/intraday 前N日同刻累计",
            "why": "同时点口径；≥1.15x 扩张 / ≤0.85x 收缩；非全天同比",
        })
        j3["rules"][0] = {"id": "R_LIQ_01", "ok": _s_exp,
                          "detail": f"同时点量能 {_sr:.2f}x → "
                                    f"{'扩张' if _s_exp else '收缩' if _s_con else '中性'}"}
        j3["breakdown"][0].update({"label": "同时点量能比",
                                   "score": round(_signed(_sr, 1.0, 0.5), 2),
                                   "note": f"{_sr:.2f}x（同时点，流动方向主信号）"})
        _full_day_ratio = liq.get("ratio_full_day")
        _full_avg = (float(liq["amount_yi"]) / float(_full_day_ratio)
                     if isinstance(_full_day_ratio, (int, float)) and _full_day_ratio > 0 else None)
        j3["falsify"] = [
            f"{nxt} 10:30 同时点量能 <0.75x（前{_pdays or 'N'}日同刻均额约 {_yi(_avg_st)}）",
        ]
        if _full_avg:
            j3["falsify"].append(
                f"{nxt} 全天成交跌破 {_full_avg * 0.8:,.0f} 亿（前5日全天均额×0.8）")
        j3["confirm"] = [
            f"{nxt} 10:30 同时点量能 ≥0.9x 且 14:00 同刻 ≥1.0x",
        ]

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
        j4_takeaway = "风格偏题材；不追权重，盯小盘主线。"
        j4_claim = (
            f"结论：中证1000 {_pct(zz['chg'])} vs 上证50 {_pct(s50['chg'])}，价差 {spread:+.2f}pct；"
            f"科创50 {_pct(kc['chg'])}。资金在买「弹性」不买「确定性」——这种风格下"
            "追权重蓝筹是逆风，盯小盘主线的分歧点更有效。"
        )
        j4_trigger = (f"10:00–11:00 中证1000 持续强于上证50，"
                      f"价差扩至 {spread:+.2f}pct 并维持 30 分钟")
    elif spread <= -1.0:
        j4_title = "权重抗跌 > 小盘，资金转向确定性"
        j4_takeaway = "风格偏防守；不追小盘题材。"
        j4_claim = (
            f"结论：中证1000 {_pct(zz['chg'])} vs 上证50 {_pct(s50['chg'])}，价差 {spread:+.2f}pct；"
            f"科创50 {_pct(kc['chg'])}。资金在撤出弹性、转向确定性——"
            "这种风格下追小盘题材是逆风，仓位应偏向低估值权重。"
        )
        j4_trigger = (f"10:00–11:00 中证1000 持续弱于上证50，"
                      f"价差扩至 {spread:+.2f}pct 并维持 30 分钟")
    else:
        j4_title = "大小盘风格均衡，无明确偏向"
        j4_takeaway = "风格无偏向；不是开仓理由。"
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
        "takeaway": j4_takeaway,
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
            f"{'科技弹性占优' if (kc.get('chg') or 0) > 0 else '科技弹性转弱'}；"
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
             "tone": _tone(zz.get("chg"))},
            {"label": "上证50", "value": _pct(s50["chg"]),
             "tone": _tone(s50.get("chg"))},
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
            {"label": "科技弹性",
             "score": (round(_signed(float(kc["chg"]), 0.0, 12.0), 2)
                       if kc.get("chg") is not None else 0.0),
             "weight": 0.35,
             "note": (f"{kc['chg']:+.2f}pct" if kc.get("chg") is not None
                      else "缺数据（不参与打分）")},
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

    # ---------- A3：板块轮动卡（资金在板块间怎么流动） ----------
    rot_card = build_rotation_card(snap, date, nxt, b, liq)
    if rot_card is not None:
        cards.append(rot_card)

    # ---------- 问题1：把证伪/确认点变成**盘中可计算**的表达式 ----------
    # 旧实现全部是「2026-12-03 看什么」的静态文本，只能用次日开盘验证；
    # 现在每张卡都挂 checks，盘中按脉冲求值（kagent.live.verify）。
    for c in cards:
        # 证据时间/质量不再写死“15:00:00 + ok”：用这份快照真实抓取时刻与
        # 质量；旧值在 10:19 也会写成 15:00，让模板自带幻觉。
        _when = str(snap.get("collected_at") or snap.get("generated_at") or date or "")
        _quality = "ok" if snap.get("quality") == "ok" else "degraded"
        for ev in (c.get("evidence") or []):
            if isinstance(ev, dict):
                ev["when"] = _when
                ev["quality"] = _quality
        c["checks"] = _build_checks(c, snap)

    for c in cards:
        prev = c.get("confidence_prev")
        c["confidence_delta"] = round(c["confidence"] - prev, 3) if prev is not None else None
        # W4：confidence 的语义是证据强度（公式分），不是正确概率/胜率。
        # 新代码读 evidence_strength；confidence* 留兼容别名并标 deprecated。
        c["evidence_strength"] = c.get("confidence")
        c["evidence_strength_prev"] = c.get("confidence_prev")
        c["evidence_strength_delta"] = c.get("confidence_delta")
        c["confidence_deprecated"] = True
        # P3-1：同时给出「公式分」与「校准后概率」及差值。
        # 样本不足（当前 n=5 < 30）时 calibrated 为 None 并在 note 里写明，
        # 绝不拿未校准的值冒充校准值（计划要求界面上必须显示 n=xx）。
        c["confidence_calibration"] = _calibrated_confidence(
            float(c.get("confidence") or 0.0), "structure")
        c["status_label"] = STATUS_LABEL[c["status"]].replace("待验证", f"待 {c['next_check']} 验证")
        c["narrative_source"] = "template"
        c["fallback_used"] = True
        c["llm"] = {"provider": "offline", "model": "", "prompt_id": "P_JUDGE_02",
                    "prompt_version": "v1.0", "cached": False, "reason": "offline"}

    # ---------- A5：反向卡配对（每个主题给出可对立验证的另一面） ----------
    cards = _attach_counterparts(cards)

    if narrator is not None:
        _apply_narrative(cards, narrator, snap)
    return cards
