"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations


from kagent.live.service import next_trading_day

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
    # 角色按**规则**判定，不按列表下标。
    #
    # 旧实现是 ``["龙头","先锋","中军","跟风"][min(i,3)]``：第 1 名永远是龙头，
    # 而 ``snap["leaders"]`` 是按成交额降序的——盘中成交额排名一变角色就跳，
    # 这正是用户反馈的「龙头反复跳」。规则见 ``kagent.live.roles``。
    from kagent.live import roles as roles_mod

    market_leaders = roles_mod.resolve_market_leaders(snap)
    active = (snap.get("active_amount_leaders")
              or snap.get("leaders") or [])[:6]
    candidates: dict[str, dict] = {}
    for x in active:
        if x.get("code"):
            candidates[str(x["code"])] = dict(x)
    for x in market_leaders:
        if x.get("code") and str(x["code"]) not in candidates:
            candidates[str(x["code"])] = dict(x)

    # W3：其它角色只借**题材线**的规则角色，不再从观察池这 6 只里另算一套
    # 「先锋/中军」——同一票会同时叫线内龙头、局部中军，语义打架。
    line_roles: dict[str, list[dict]] = {}
    for line in (snap.get("theme_lines") or {}).get("lines") or []:
        for r in line.get("roles") or []:
            if r.get("code") and r.get("role") in roles_mod.ROLE_ORDER:
                line_roles.setdefault(str(r["code"]), []).append({
                    "role": str(r["role"]),
                    "role_reason": str(r.get("reason") or r.get("role_reason") or ""),
                    "line_id": str(line.get("line_id") or ""),
                    "line_name": str(line.get("name") or ""),
                    "line_low_confidence": bool(line.get("low_confidence")),
                    "line_chg": float(line.get("chg") or 0),
                    "line_limit_up_n": int(line.get("limit_up_n") or 0),
                })

    def _best_line_role(code: str) -> dict | None:
        got = line_roles.get(code) or []
        if not got:
            return None
        return min(got, key=lambda x: (
            roles_mod.ROLE_ORDER.get(x["role"], 9), -x["line_limit_up_n"],
            -x["line_chg"], x["line_id"],
        ))

    leader_by_code = {str(x.get("code") or ""): x for x in market_leaders}
    for code, s in sorted(candidates.items(),
                          key=lambda kv: -float(kv[1].get("amount_yi") or 0)):
        ml = leader_by_code.get(code)
        lr = _best_line_role(code)
        if ml:
            role = roles_mod.LEADER
            role_scope = roles_mod.ROLE_SCOPE_MARKET
            role_label = "市场情绪龙头"
            role_reason = str(ml.get("role_reason") or "全市场最高连板")
            line_id = ""
            line_low = None
        elif lr:
            role = lr["role"]
            role_scope = roles_mod.ROLE_SCOPE_LINE
            role_label = "线内龙头" if role == "龙头" else role
            role_reason = f"{lr['line_name']}：{lr['role_reason']}"
            line_id = lr["line_id"]
            line_low = lr["line_low_confidence"]
        else:
            role = roles_mod.WATCH
            role_scope = "active_amount"
            role_label = "成交额活跃股"
            role_reason = "成交额活跃股榜候选（非情绪龙头；未入任何题材线角色）"
            line_id = ""
            line_low = None
        boards_val = s.get("boards")
        try:
            boards = int(boards_val) if isinstance(boards_val, (int, float)) else 0
        except (TypeError, ValueError):
            boards = 0
        l2.append({
            "code": s["code"], "name": s["name"], "chg": s["chg"],
            "value": f"{s['close']:.2f}",
            "role": role,
            "role_scope": role_scope,
            "role_label": role_label,
            # 为什么是它：让用户能核对判定依据，而不是接受一个黑盒标签
            "role_reason": role_reason,
            "line_id": line_id,
            "line_low_confidence": line_low,
            "boards": boards,
            "first_seal": s.get("first_seal") or "",
            "is_limit_up": bool(s.get("is_limit_up")),
            "sector": s.get("sector") or "—",
            "amount_yi": s.get("amount_yi") or 0, "main_net_yi": s.get("main_net_yi") or 0,
            "turnover": s.get("turnover") or 0,
            # LEADER_SEALED 只跟**全市场情绪龙头**走；线内龙头留在题材线自己的
            # scope 里，不能把每条线的龙头都当同一个告警对象。
            "alert": (role == roles_mod.LEADER
                      and role_scope == roles_mod.ROLE_SCOPE_MARKET),
            "judgement_ids": [c["id"] for c in cards[:2]],
        })
    l2.sort(key=lambda x: (
        0 if x["role_scope"] == roles_mod.ROLE_SCOPE_MARKET else
        1 if x["role_scope"] == roles_mod.ROLE_SCOPE_LINE and x["role"] == roles_mod.LEADER else
        2 if x["role_scope"] == roles_mod.ROLE_SCOPE_LINE else
        3 + roles_mod.ROLE_ORDER.get(x["role"], 9),
        -float(x.get("amount_yi") or 0),
    ))
    l3: list[dict] = []
    for h in holdings or []:
        close = float(h.get("cost") or 0)
        if price_fn is not None:
            try:
                close = float(price_fn(h["code"])["quote"]["close"])
            except Exception as exc:  # noqa: BLE001 - 取价失败用成本兜底
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.judgements_parts.watchlist:58', exc, kind="degraded")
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


def _leader_of(snap: dict) -> dict:
    """取**全市场情绪龙头**（最高板可并列；展示取第一条）。没有时返回 ``{}``。

    ``leaders[0]`` 只是成交额活跃股，不再当作龙头。
    """
    from kagent.live import roles as roles_mod

    got = roles_mod.resolve_market_leaders(snap)
    return got[0] if got else {}


def build_alerts(snap: dict, cards: list[dict]) -> list[dict]:
    b = snap["breadth"]
    liq = snap["liquidity"]
    alerts: list[dict] = []
    date = snap.get("as_of", "")
    lead = _leader_of(snap)
    if lead:
        s = lead
        _basis = s.get("role_reason") or "连板最高"
        # 标题曾经是「XX 封板加速，需人工确认是否跟踪」——这句话在邀请用户追涨停，
        # 与「今日决策卡」的「封死涨停 → 凯利仓位 0、买不到」直接矛盾（实测弹窗与
        # 决策卡各说一套）。改成两件事：①它涨停了（这是主线强弱的证据）；
        # ②不看它、看它的同主线可购买候选。是否真的买不到由行动台的 actionability 判定。
        alerts.append({
            "id": f"A-{date.replace('-', '')}-01",
            "level": "warn",
            "kind": "LEADER_SEALED",
            "code": s["code"],
            "name": s["name"],
            "title": f"{s['name']} 涨停（主线强度证据），不是买入信号",
            "subtitle": f"{s['chg']:+.2f}% · 主力 {s['main_net_yi']:+.2f} 亿 · 换手 {s['turnover']:.2f}%",
            "why": [
                # 判定依据：为什么它被认作龙头（连板最高 / 首封时间）
                f"判定依据：{_basis}",
                f"所属概念：{'、'.join(s.get('concepts', [])[:3]) or '—'}",
                f"所属板块涨停 {s.get('sector_limit_ups', '—')} 家（opentdx belong_board 口径）",
                f"主力净流入 {s['main_net_yi']:+.2f} 亿（仅交叉验证，不进入触发条件）",
                "封死涨停 = 买不到；在延伸段买入的赔率最差，不挂单、不追一字",
                "要看的是「同主线可购买候选」——见今日决策卡",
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
    lead = _leader_of(snap).get("name") or "情绪龙头（未确认）"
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
