"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations

from kagent.live.judgements_parts.scoring import (
    SUSPENDED, _blend, _card_confidence, _signed, _stance_of,
)

# ----------------------------------------------------------------- A3 轮动卡


def _chg_text(s: dict) -> str:
    """板块涨跌幅的**带口径**表述（D12-01）。

    严禁把探针均值写成「板块均涨」：探针池含涨幅榜前 6 与跌幅榜前 6，
    均值必然被两端极值拉偏。官方板块指数缺失时必须显式标注口径不完整。
    """
    if s.get("chg_source") == "tdx" or s.get("chg_basis") == "tdx_board_index":
        return f"板块指数 {s['chg']:+.2f}%"
    return (f"探针均涨 {s['chg']:+.2f}%（仅 {s.get('probe_n', 0)} 只探针，"
            f"未取到板块指数，口径不完整）")


def _probe_note(s: dict) -> str:
    """探针参考信息：覆盖面是否足以代表板块。"""
    n = int(s.get("probe_n") or 0)
    lo, hi = s.get("chg_min"), s.get("chg_max")
    span = (f"，探针区间 {lo:+.2f}%~{hi:+.2f}%" if lo is not None and hi is not None else "")
    if n < 5:
        return f"探针仅 {n} 只，置信度低{span}"
    return f"探针 {n} 只{span}"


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
    # 口径是否完整：出现非官方口径的板块时，必须把不确定性写进卡片（不藏）
    partial = any(s.get("chg_source") not in (None, "tdx")
                  and s.get("chg_basis") != "tdx_board_index"
                  for s in (strong, weak))
    s_chg, w_chg = _chg_text(strong), _chg_text(weak)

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
        takeaway = "轮动有方向；等确认，不追价。"
        claim = (
            f"结论：资金正在板块间切换——{strong['name']} {s_chg}"
            f"（涨停 {strong['limit_up']}/跌停 {strong['limit_down']}，板块主力 {flow_hi:+.2f} 亿），"
            f"而 {weak['name']} {w_chg}"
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
        takeaway = "只是板块分化；不追轮动。"
        claim = (
            f"结论：板块分化但未构成明确轮动——最强 {strong['name']} {s_chg}，"
            f"最弱 {weak['name']} {w_chg}，价差 {spread:+.2f}pct；"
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
            "value": (f"{_chg_text(s)} · 涨停 {s['limit_up']}/跌停 {s['limit_down']} · "
                      f"主力 {s.get('main_net_yi', 0):+.2f} 亿"),
            "when": f"{date} 15:00:00",
            "source": ("opentdx:stock_belong_board（板块指数 close/pre_close）"
                       if s.get("chg_source") == "tdx" or s.get("chg_basis") == "tdx_board_index"
                       else "opentdx:stock_belong_board（探针成分股均值）"),
            "quality": "ok", "derived": True,
            "why": (f"{_probe_note(s)}；"
                    f"涨跌停数为板块自带计数，资金为板块内成分股求和"),
        }

    return {
        "id": f"J-{date.replace('-', '')}-05",
        "seq": 5,
        "agent": "FlowAgent",
        "agent_role": "资金",
        "title": title,
        "claim": claim,
        "takeaway": takeaway,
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
                f"① 最强 {strong['name']} {s_chg}（涨停 {strong['limit_up']} 家）"
                f"vs 最弱 {weak['name']} {w_chg}（跌停 {weak['limit_down']} 家），"
                f"价差 {spread:+.2f}pct；"
                + (f"⚠ 口径不完整：{_probe_note(weak if weak.get('chg_source') != 'tdx' else strong)}；"
                   if partial else "")
                + f"② 两极板块主力净流入 {flow_hi:+.2f} / {flow_lo:+.2f} 亿（板块级求和）；"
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
                "**板块涨跌幅取板块指数 close/pre_close（tdx 官方口径）**，取不到时才退回"
                "探针成分股均值并显式标注「口径不完整」；探针均值（probe_mean）只作参考，"
                "不参与强弱排行与价差计算（探针池含涨跌幅两端极值，均值必被拉偏）；"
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
            {"id": "R_ROT_03", "ok": not partial,
             "detail": ("涨跌幅口径：两极板块均取自板块指数（tdx 官方口径）"
                        if not partial else
                        "涨跌幅口径：存在未取到板块指数的板块，已退回探针均值并标注「口径不完整」")},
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
