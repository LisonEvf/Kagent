"""LEGACY 情景模板（不再进入 bootstrap 主接口）：仅保留给迁移/旧测试。

主右栏已改为 :mod:`kagent.live.decision_audit` 的真实事件审计流；本模块
的消息是 ``simulated=True`` 的模板推演，不能作为 Agent 发言或学习依据。

旧说明：讨论流生成：把真实数据与挂起判断组织成「专业团队在讨论」的消息流。

每条消息带 event_id / agent / rule_version / refs（可点开的证据字段）/ @ 责任链，
数值全部来自 snapshot，不硬编码。分歧线程（PlanAgent vs RiskAgent）按真实阈值触发，
体现「团队会吵，但吵的是同一组证据」。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from kagent.live.service import next_phase_check, next_trading_day

ROLE_KEY = {
    "ReviewAgent": "review",
    "PlanAgent": "plan",
    "FlowAgent": "flow",
    "RiskAgent": "risk",
    "AuctionAgent": "auction",
    "Open30Agent": "open30",
    "IntradaySentinel": "sentinel",
    "JournalAgent": "journal",
    "TTradingAgent": "ttrade",
    "你": "human",
}


def _m(seq: int, date: str, agent: str, role: str, time: str, text: str, **kw) -> dict:
    return {
        "id": f"M-{seq:02d}",
        "event_id": f"EVT-{date.replace('-', '')}-{time.replace(':', '')}-{seq:03d}",
        "date": date,
        "agent": agent,
        "agent_role": role,
        "role_key": ROLE_KEY.get(agent, "flow"),
        "time": time,
        "text": text,
        "refs": kw.get("refs", []),
        "at": kw.get("at", []),
        "rule_version": kw.get("rule_version", "R_STRUCT:1.0"),
        "tone": kw.get("tone", "normal"),
        "card_id": kw.get("card_id"),
        "tag": kw.get("tag", ""),
        # 这是规则模板生成的情景推演，不是历史落库的真实发言，也不是实时 LLM 讨论。
        "simulated": True,
    }


def _times(now: datetime | None = None) -> list[str]:
    """讨论时间：盘中用「现在往前推」，收盘后用 15:05–15:40 的复盘节奏。"""
    now = now or datetime.now()
    if now.hour >= 15 or now.hour < 9:
        base = now.replace(hour=15, minute=40, second=0, microsecond=0)
        step = 5
    else:
        base = now
        step = 6
    return [(base - timedelta(minutes=step * (7 - i))).strftime("%H:%M") for i in range(8)]


def build_discussion(snap: dict, cards: list[dict], now: datetime | None = None) -> list[dict]:
    date = snap.get("as_of", "")
    b = snap["breadth"]
    liq = snap["liquidity"]
    idx = {x["code"]: x for x in snap["indexes"]}
    kc = idx.get("000688", {"chg": 0.0, "close": 0.0, "dev_ma20": 0.0})
    cyb = idx.get("399006", {"chg": 0.0, "close": 0.0, "dev_ma20": 0.0})
    zz = idx.get("000852", {"chg": 0.0})
    s50 = idx.get("000016", {"chg": 0.0})
    hot = snap.get("hot_concepts") or []
    from kagent.live import roles as role_rules

    leaders = role_rules.resolve_market_leaders(snap)
    lead = leaders[0] if leaders else {"name": "情绪龙头（未确认）", "code": "", "chg": 0.0,
                                       "main_net_yi": 0.0, "turnover": 0.0, "concepts": []}
    concept = hot[0]["name"] if hot else "科技"
    concept2 = hot[1]["name"] if len(hot) > 1 else concept
    spread = snap["size_bias"]["spread"]
    _kc_txt = (f"{kc['chg']:+.2f}%" if kc.get("chg") is not None else "待开盘")
    ratio = liq["ratio"]
    nxt = next_trading_day()
    next_check = next_phase_check(now)
    j1, j2 = (cards[0] if cards else {}), (cards[1] if len(cards) > 1 else {})
    j3 = cards[2] if len(cards) > 2 else {}
    j4 = cards[3] if len(cards) > 3 else {}

    t = _times(now)
    msgs: list[dict] = [
        _m(1, date, "ReviewAgent", "复盘", t[0],
           f"四维复盘完成。全A 上涨 {b['up']} / 下跌 {b['down']}，涨停 {b['limit_up']} 家"
           f"（占 {b['limit_up_ratio']:.1%}），中位数 {b['median']:+.2f}%。"
           f"规则引擎判定：{snap['structure']['type']}，理由是 {'；'.join(snap['structure']['reasons'])}。"
           f"我先挂一条判断：{j1.get('title', '')}，置信度 {j1.get('confidence', 0):.2f}。挂起不等于成立，"
           "等下一步盘中验证点逐项确认。",
           refs=[{"label": "涨停家数", "value": f"{b['limit_up']} 家", "field": "breadth.limit_up"},
                 {"label": "上涨占比", "value": f"{b['up_ratio']:.1%}", "field": "breadth.up_ratio"},
            {"label": "科创50", "value": (f"{kc['chg']:+.2f}%" if kc.get("chg") is not None else "待开盘"), "field": "indexes.科创50.chg"}],
           card_id=j1.get("id"), tag="结构参考"),
        _m(2, date, "FlowAgent", "资金", t[1],
           f"资金口径交叉：两市成交 {liq['amount_yi']:,.0f} 亿（{ratio:.2f}x 五日均），"
           f"主力净流入合计 {liq['main_net_yi']:+.1f} 亿。"
           f"所以我把「流动性」判断挂起为 {j3.get('title', '')}，置信度 {j3.get('confidence', 0):.2f}。"
           f"提醒：资金只做交叉验证，不进任何触发条件。",
           refs=[{"label": "两市成交", "value": f"{liq['amount_yi']:,.0f} 亿", "field": "liquidity.amount_yi"},
                 {"label": "量能倍数", "value": f"{ratio:.2f}x", "field": "liquidity.ratio"}],
           card_id=j3.get("id"), tag="仅标注"),
        _m(3, date, "IntradaySentinel", "监控", t[2],
           f"风格维度：中证1000 {zz['chg']:+.2f}% vs 上证50 {s50['chg']:+.2f}%，价差 {spread:+.2f}pct；"
           f"科创50 {_kc_txt}。资金买弹性不买确定性。按 §6.2，风格判断要双维度 + 持续 30 分钟，"
           f"现在只有结构维度，我先给「{j4.get('title', '')}」挂起，置信度 {j4.get('confidence', 0):.2f}。",
           refs=[{"label": "价差", "value": f"{spread:+.2f}pct", "field": "size_bias.spread"}],
           card_id=j4.get("id"), tag="双维度待满足"),
        _m(4, date, "RiskAgent", "风控", t[3],
           f"风控提醒：涨停 {b['limit_up']} 家 + 上涨占比 {b['up_ratio']:.0%} + 量能 {ratio:.2f}x，"
           f"当前结构「{snap['structure']['type']}」。我把「{j2.get('title', '')}」挂起，置信度 "
           f"{j2.get('confidence', 0):.2f}。仓位上限以当日 playbook / 风控规则为准。",
           refs=[{"label": "中位涨幅", "value": f"{b['median']:+.2f}%", "field": "breadth.median"},
                 {"label": "规则", "value": "R_RISK_03 仓位上限", "field": "rules.R_RISK_03"}],
           card_id=j2.get("id"), tone="warn", tag="仓位上限"),
        _m(5, date, "PlanAgent", "预案", t[4],
           f"@ReviewAgent 采纳你的抱团假设，但不完全采纳风控的降档。预案分三档："
           f"竞价 {concept} 高开 ≥50% 且 {lead['name']} 溢价 ≥2% → 不抢跑、只按已确认的计划执行；"
           f"高开 40–50% → 严格按池子执行、不扩池；<40% → 放弃开仓。"
           f"我把分歧写进预案：只要竞价量 ≥1.2x，就不提前降档。",
           refs=[{"label": "预案", "value": "三档 · 观察池", "field": "plan.scenarios"},
                  {"label": "情绪龙头", "value": f"{lead['name']} {lead['chg']:+.2f}%",
                   "field": "market_emotion_leaders[0]"}],
           at=["ReviewAgent", "RiskAgent"], card_id=j1.get("id"), tag="预案待确认"),
        _m(6, date, "RiskAgent", "风控", t[5],
           f"@PlanAgent 可以，但降档条件不是观点是规则：{nxt} 10:00 炸板率 >25% 就触发 R8，"
           f"届时不管竞价多好都必须降档。你现在的预案里没有写这条，补上。",
           refs=[{"label": "规则", "value": "R8 假设证伪禁止新开仓", "field": "rules.R8"}],
           at=["PlanAgent"], tone="block", tag="责任链"),
        _m(7, date, "PlanAgent", "预案", t[6],
           f"@RiskAgent 已补：三档都加了「炸板率 >25% → 仓位降至 40%」。"
           f"另外 {concept2} 有 {hot[1]['count'] if len(hot) > 1 else 0} 只强势股共现，"
           f"作为备选主线进观察池，但只观察不开仓。",
           refs=[{"label": "备选", "value": concept2, "field": "hot_concepts[1]"}],
           at=["RiskAgent"], tag="已修订"),
        _m(8, date, "JournalAgent", "日志", t[7],
           f"今日挂起 {len(cards)} 条判断，全部带 when/why/how 证据与证伪条件；"
           f"下一验证节点 {next_check}。偏差库今日 0 条（无持仓、无执行）。",
           refs=[{"label": "挂起", "value": f"{len(cards)} 条", "field": "judgements"},
                 {"label": "下一节点", "value": next_check, "field": "verification.next_check"}],
           tag="留痕"),
    ]
    return msgs
