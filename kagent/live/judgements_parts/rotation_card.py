"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations

from kagent.live.judgements_parts.scoring import (
    SUSPENDED, _blend, _card_confidence, _clamp, _pct, _signed, _stance_of,
)

# ----------------------------------------------------------------- A3 轮动卡

def build_rotation_card(snap: dict, date: str, nxt: str, b: dict, liq: dict) -> dict | None:
    """A3（D7-24）：板块轮动判断卡。

    回答「资金今天从哪个板块流向哪个板块」——旧引擎完全看不到的维度。
    数据取自 ``snap["rotation"]``（板块级聚合，见 service._build_rotation）；
    取数不可用直接返回 ``None``（不生成卡，绝不猜）。
    """
    rot = snap.get("rotation") or {}
    if not rot.get("available") or not rot.get("strong") or not rot.get("weak"):
        return None

    strong, weak = rot["strong"][0], rot["weak"][0]
    spread = float(rot.get("spread") or 0.0)
    switching = bool(rot.get("switching"))
    flow_hi = float(strong.get("main_net_yi") or 0.0)
    flow_lo = float(weak.get("main_net_yi") or 0.0)

    # 方向分：板块价差 + 两极资金方向（板块级求和，非单票）
    _rot_scores = [
        (0.55, _signed(spread, 0.0, 4.0)),
        (0.45, _signed(flow_hi - flow_lo, 0.0, 10.0)),
    ]
    direction = _blend(_rot_scores)
    conf = _card_confidence(_rot_scores)
    # 轮动卡是「观察型」判断：只有轮动成立且方向明确时才转 ATTACK/DEFEND，
    # 否则一律 OBSERVE（单日板块分化不足以支撑进攻/防守立场）
    rot_stance = (_stance_of(direction, conf) if switching else "OBSERVE")

    if switching:
        title = f"板块轮动：{strong['name']} ← 资金，{weak['name']} → 失血"
        claim = (
            f"结论：资金正在板块间切换——{strong['name']} 均涨 {strong['chg']:+.2f}%"
            f"（涨停 {strong['limit_up']}/跌停 {strong['limit_down']}，板块主力 {flow_hi:+.2f} 亿），"
            f"而 {weak['name']} 均跌 {weak['chg']:+.2f}%"
            f"（涨停 {weak['limit_up']}/跌停 {weak['limit_down']}，板块主力 {flow_lo:+.2f} 亿），"
            f"两者价差 {spread:+.2f}pct。这不是普涨普跌，而是有方向的结构切换。"
        )
        verify = (
            f"{nxt} 看三点：① {strong['name']} 能否维持板块主力净流入与涨停家数；"
            f"② {weak['name']} 的跌停家数是否继续增加；③ 两者价差是否仍在 {spread * 0.6:+.2f}pct 以上。"
            f"三条中两条不满足 → 轮动判断证伪（可能只是一日的高低切换）。"
        )
        falsify = [
            f"{nxt} {strong['name']} 板块主力转为净流出且涨停家数归零",
            f"{nxt} {weak['name']} 资金回流、跌停家数回落至 0",
            f"{nxt} 两极价差收敛至 ±{abs(spread) * 0.4:.2f}pct 以内",
        ]
        confirm = [
            f"{nxt} {strong['name']} 仍领涨且主力净流入 ≥{max(0.0, flow_hi * 0.5):.2f} 亿",
            f"{nxt} {weak['name']} 继续走弱、跌停 ≥{weak['limit_down']} 家",
        ]
        stance = rot_stance
    else:
        title = f"板块分化：{strong['name']} 强于 {weak['name']}"
        claim = (
            f"结论：板块分化但未构成明确轮动——最强 {strong['name']} 均涨 {strong['chg']:+.2f}%，"
            f"最弱 {weak['name']} 均跌 {weak['chg']:+.2f}%，价差 {spread:+.2f}pct；"
            f"两极主力净流入差 {flow_hi - flow_lo:+.2f} 亿。"
            f"尚不足以判定为「资金切换」，先按分化跟踪。"
        )
        verify = (
            f"{nxt} 复核价差能否扩大到 2pct 以上且两极资金方向继续相反；"
            f"若价差收敛到 ±1pct 内，视为普通波动。"
        )
        falsify = [f"{nxt} 两极价差收敛至 ±1pct 以内"]
        confirm = [f"{nxt} 价差 ≥2pct 且资金方向相反"]
        stance = rot_stance

    def _sector_evidence(s: dict, field: str) -> dict:
        return {
            "field": field, "label": f"{s['name']} 板块",
            "value": (f"均涨 {s['chg']:+.2f}% · 涨停 {s['limit_up']}/跌停 {s['limit_down']} · "
                      f"主力 {s.get('main_net_yi', 0):+.2f} 亿"),
            "when": f"{date} 15:00:00", "source": "opentdx:stock_belong_board（板块级聚合）",
            "quality": "ok", "derived": True,
            "why": (f"探针成分股 {s.get('probe_n', s.get('members', 0))} 只"
                    f"（{s.get('chg_basis', 'probe_mean')} 口径，非官方板块指数）；"
                    f"涨跌停数为板块自带计数，资金为板块内成分股求和"),
        }

    return {
        "id": f"J-{date.replace('-', '')}-05",
        "seq": 5,
        "agent": "FlowAgent",
        "agent_role": "资金",
        "title": title,
        "claim": claim,
        "stance": stance,
        "status": SUSPENDED,
        "status_label": f"挂起 · 待 {nxt} 竞价",
        "confidence": round(conf, 3),
        "confidence_prev": None,
        "horizon": "T+1 ~ T+3",
        "when": {
            "at": f"{date} 14:30",
            "trigger": (f"{strong['name']} 与 {weak['name']} 价差 {spread:+.2f}pct，"
                        f"两极资金 {flow_hi - flow_lo:+.2f} 亿反向"),
            "detail": "板块轮动需连续两日验证，单日只作候选（plan §6.2 持续性要求）",
        },
        "why": {
            "text": (
                f"① 最强 {strong['name']} {strong['chg']:+.2f}%（涨停 {strong['limit_up']} 家）"
                f"vs 最弱 {weak['name']} {weak['chg']:+.2f}%（跌停 {weak['limit_down']} 家），"
                f"价差 {spread:+.2f}pct；"
                f"② 两极板块主力净流入 {flow_hi:+.2f} / {flow_lo:+.2f} 亿（板块级求和）；"
                f"③ 全市场涨停 {b['limit_up']} / 跌停 {b['limit_down']} 家，"
                f"量能 {liq.get('ratio', 1.0):.2f}x。"
            ),
            "refs": ["rotation.strong[0]", "rotation.weak[0]", "rotation.spread",
                     "breadth.limit_up"],
        },
        "how": {
            "verify": verify,
            "method": (
                "口径：板块归属取 opentdx belong_board；涨跌停数为板块自带计数与成分股计数取大；"
                "板块均涨幅=板块内探针成分股涨跌幅均值（派生，非官方板块指数）；"
                "主力净流入=成分股 main_net_amount 求和（A4：仅板块级聚合，单票不参与任何触发）。"
            ),
            "refs": ["rotation"],
        },
        "metrics": [
            {"label": "最强板块", "value": f"{strong['name']} {strong['chg']:+.2f}%",
             "tone": "up" if strong["chg"] > 0 else "down"},
            {"label": "最弱板块", "value": f"{weak['name']} {weak['chg']:+.2f}%",
             "tone": "up" if weak["chg"] > 0 else "down"},
            {"label": "两极价差", "value": f"{spread:+.2f}pct",
             "tone": "up" if spread > 0 else "down"},
            {"label": "板块资金差", "value": f"{flow_hi - flow_lo:+.2f} 亿",
             "tone": "up" if flow_hi - flow_lo > 0 else "down"},
        ],
        "evidence": [
            _sector_evidence(strong, "rotation.strong[0]"),
            _sector_evidence(weak, "rotation.weak[0]"),
            {"field": "rotation.switching", "label": "轮动判定",
             "value": "构成轮动" if switching else "仅分化未轮动",
             "when": f"{date} 15:00:01", "source": "rules:ROTATION",
             "quality": "ok", "derived": True,
             "why": f"价差 ≥2pct 且两极涨跌停方向相反才判轮动（当前 {spread:+.2f}pct）"},
        ],
        "rules": [
            {"id": "R_ROT_01", "ok": switching,
             "detail": f"轮动：价差 {spread:+.2f}pct ≥2pct 且两极涨跌停反向 → "
                       f"{'命中' if switching else '未命中'}"},
            {"id": "R_ROT_02", "ok": True,
             "detail": "资金口径：仅板块级聚合（A4），单票资金流不进触发条件（plan §1.2-2）"},
        ],
        "breakdown": [
            {"label": "两极价差", "score": round(_signed(spread, 0.0, 4.0), 2), "weight": 0.55,
             "note": f"{spread:+.2f}pct"},
            {"label": "资金反向", "score": round(_signed(flow_hi - flow_lo, 0.0, 10.0), 2),
             "weight": 0.45, "note": f"{flow_hi - flow_lo:+.2f} 亿"},
        ],
        "confidence_history": [{"t": date[5:], "v": round(conf, 3),
                                "why": f"价差 {spread:+.2f}pct / 资金差 {flow_hi - flow_lo:+.2f} 亿",
                                "label": "轮动打分"}],
        "falsify": falsify,
        "confirm": confirm,
        "codes": [x["code"] for x in (strong.get("leads") or [])[:3]
                  + (weak.get("leads") or [])[:3]],
        "concepts": [strong["name"], weak["name"]],
        "next_check": f"{nxt} 09:15",
        "narrative_source": "template",
        "fallback_used": True,
    }

