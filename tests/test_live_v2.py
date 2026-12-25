"""UI v2 测试：真实数据契约（stub）→ 判断引擎 → 挂起/证据/置信度 → API。

全部离线：行情用 2026-11-27 真实盘面快照（数值取自 opentdx 实测）构造 stub，
不触发网络。覆盖：
- 判断卡：挂起状态、置信度上限、when/why/how、证据白盒字段；
- 置信度演化：历史点同公式、数量与区间；
- 讨论流 / 观察池 / 告警 / 验证清单：结构完整、可追溯 event_id；
- 筹码分布：权重归一、获利盘、区间、空数据降级；
- 结构判定（规则引擎）与下一交易日推算；
- FastAPI /api/v2 路由（bootstrap / judgements / stock / decision）。
"""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kagent.api.app import create_app
from kagent.api.event_bus import EventBus
from kagent.live import api as live_api
from kagent.live.chips import chip_distribution
from kagent.live.discussion import build_discussion
from kagent.live.judgements import (
    build_alerts,
    build_judgements,
    build_verification,
    build_watchlist,
)
from kagent.live.service import (
    classify_structure,
    next_phase_check,
    next_trading_day,
    session_phase,
)
from kagent.memory.store import InMemoryMemoryStore


# --------------------------------------------------------------- fixtures

def make_snapshot() -> dict:
    """2026-11-27 真实盘面（数值来自 opentdx 实测）。"""
    return {
        "as_of": "2026-11-27",
        "collected_at": "2026-11-29T18:00:00",
        "source": "opentdx 0.2.4（stub）",
        "quality": "ok",
        "breadth": {
            "n": 5580, "up": 5382, "down": 181, "flat": 17,
            "limit_up": 534, "limit_down": 6, "up_gt5": 3881, "down_lt5": 12,
            "median": 6.91, "mean": 7.31, "amount_yi": 20172.8,
            "main_net_yi": 1123.9, "up_ratio": 0.9645, "limit_up_ratio": 0.0957,
        },
        "indexes": [
            {"code": "000001", "name": "上证指数", "close": 3606.49, "pre_close": 3476.88,
             "chg": 3.73, "amount_yi": 9297.8, "high": 3610.72, "low": 3467.41,
             "open": 3482.38, "spark": [3400, 3476, 3606], "ma20": 3540.0, "dev_ma20": 1.88},
            {"code": "399006", "name": "创业板指", "close": 2443.96, "pre_close": 2189.82,
             "chg": 11.61, "amount_yi": 5503.3, "high": 2444.6, "low": 2199.2,
             "open": 2202.8, "spark": [2200, 2189, 2443], "ma20": 2384.5, "dev_ma20": 2.49},
            {"code": "000688", "name": "科创50", "close": 1346.25, "pre_close": 1169.99,
             "chg": 15.07, "amount_yi": 1315.9, "high": 1346.3, "low": 1160.0,
             "open": 1170.0, "spark": [1180, 1170, 1346], "ma20": 1246.6, "dev_ma20": 8.0},
            {"code": "000852", "name": "中证1000", "close": 5982.91, "pre_close": 5531.84,
             "chg": 8.15, "amount_yi": 3655.7, "high": 5985, "low": 5530,
             "open": 5540, "spark": [5600, 5531, 5982], "ma20": 5800, "dev_ma20": 3.1},
            {"code": "000016", "name": "上证50", "close": 2834.68, "pre_close": 2753.71,
             "chg": 2.94, "amount_yi": 1816.6, "high": 2840, "low": 2750,
             "open": 2755, "spark": [2770, 2753, 2834], "ma20": 2800, "dev_ma20": 1.2},
        ],
        "daily": [
            {"d": "2026-11-20", "cyb_chg": -3.54, "sh_chg": -1.23, "kc_chg": -3.12,
             "spread": -5.34, "amt_total_yi": 14222.0, "amt_ratio": 1.06, "tech_strength": -3.29},
            {"d": "2026-11-23", "cyb_chg": 3.08, "sh_chg": 0.15, "kc_chg": -0.26,
             "spread": 3.75, "amt_total_yi": 15528.8, "amt_ratio": 1.14, "tech_strength": 1.08},
            {"d": "2026-11-24", "cyb_chg": -0.05, "sh_chg": 0.27, "kc_chg": 1.81,
             "spread": -0.68, "amt_total_yi": 16550.9, "amt_ratio": 1.17, "tech_strength": 1.07},
            {"d": "2026-11-25", "cyb_chg": -4.19, "sh_chg": -2.03, "kc_chg": -5.12,
             "spread": -3.62, "amt_total_yi": 13831.0, "amt_ratio": 0.95, "tech_strength": -4.75},
            {"d": "2026-11-26", "cyb_chg": 0.29, "sh_chg": 0.01, "kc_chg": -1.36,
             "spread": -0.24, "amt_total_yi": 13173.8, "amt_ratio": 0.90, "tech_strength": -0.70},
            {"d": "2026-11-27", "cyb_chg": 11.61, "sh_chg": 3.73, "kc_chg": 15.07,
             "spread": 5.21, "amt_total_yi": 19997.9, "amt_ratio": 1.36, "tech_strength": 13.69},
        ],
        "concepts": [
            {"code": "880672", "name": "存储芯片", "chg": 13.62,
             "lead_code": "920186", "lead_name": "中科仪", "lead_chg": 12.0},
            {"code": "880670", "name": "先进封装", "chg": 12.94,
             "lead_code": "688172", "lead_name": "燕东微", "lead_chg": 20.01},
        ],
        "industries": [],
        "hot_concepts": [
            {"name": "芯片", "count": 20, "codes": ["300308"], "limit_ups": 207, "amount_yi": 900.0},
            {"name": "数据中心", "count": 12, "codes": ["300502"], "limit_ups": 116, "amount_yi": 500.0},
            {"name": "5G概念", "count": 11, "codes": ["300394"], "limit_ups": 81, "amount_yi": 400.0},
        ],
        "leaders": [
            {"code": "300308", "name": "中际旭创", "chg": 19.98, "close": 516.15,
             "amount_yi": 333.97, "turnover": 6.38, "main_net_yi": 39.63,
             "concepts": ["5G概念", "数据中心"], "sector": "5G概念", "sector_limit_ups": 207,
             "is_limit_up": True, "boards": 3, "first_seal": "09:31"},
            {"code": "300502", "name": "新易盛", "chg": 20.0, "close": 226.84,
             "amount_yi": 269.24, "turnover": 10.39, "main_net_yi": 31.79,
             "concepts": ["5G概念", "芯片"], "sector": "5G概念", "sector_limit_ups": 207,
             "is_limit_up": True, "boards": 2, "first_seal": "09:25"},
        ],
        "top_list": [{"code": "300308", "name": "中际旭创", "chg": 19.98,
                      "close": 516.15, "amount_yi": 333.97}],
        "bottom_list": [],
        "liquidity": {"amount_yi": 20172.8, "ratio": 1.36, "state": "EXPANDING",
                      "main_net_yi": 1123.9},
        "size_bias": {"spread": 5.21, "state": "SMALL_HOT", "small": 8.15, "large": 2.94},
        "structure": {"type": "情绪高潮",
                      "reasons": ["涨停 534 家 ≥80", "上涨占比 96% ≥70%", "小盘强于大盘 +5.21pct"],
                      "decided_by": "classify_structure"},
        # A3：板块轮动（2026-11-27 实测口径的板块级聚合）
        "rotation": {
            "available": True,
            "strong": [
                {"name": "芯片", "code": "881319", "kind": "concept", "chg": 8.6,
                 "chg_basis": "probe_mean", "probe_n": 12, "members": 12,
                 "limit_up": 207, "limit_down": 0, "main_net_yi": 46.2,
                 "leads": [{"code": "300308", "name": "中际旭创", "chg": 19.98}]},
                {"name": "数据中心", "code": "880799", "kind": "concept", "chg": 7.1,
                 "chg_basis": "probe_mean", "probe_n": 9, "members": 9,
                 "limit_up": 116, "limit_down": 0, "main_net_yi": 28.4, "leads": []},
            ],
            "weak": [
                {"name": "房地产开发", "code": "881418", "kind": "industry", "chg": -2.1,
                 "chg_basis": "probe_mean", "probe_n": 8, "members": 8,
                 "limit_up": 0, "limit_down": 3, "main_net_yi": -6.8,
                 "leads": [{"code": "000002", "name": "万科A", "chg": -3.2}]},
                {"name": "银行", "code": "881155", "kind": "industry", "chg": -1.4,
                 "chg_basis": "probe_mean", "probe_n": 6, "members": 6,
                 "limit_up": 0, "limit_down": 1, "main_net_yi": -3.1, "leads": []},
            ],
            "spread": 10.7,
            "switching": True,
            "flow_basis": "sector_sum",
            "note": "最强 芯片 +8.60%（涨停 207/跌停 0）vs 最弱 房地产开发 -2.10%（涨停 0/跌停 3）",
        },
    }


STOCK = {
    "code": "300308", "market": "SZ", "name": "中际旭创", "as_of": "2026-11-27",
    "quote": {"close": 516.15, "pre_close": 430.18, "open": 434.95, "high": 516.15,
              "low": 430.69, "chg": 19.98, "amount_yi": 333.97, "turnover": 6.38,
              "vol_ratio": 1.44, "main_net_yi": 39.63, "main_net_5d_yi": 51.28},
    "kline": [{"d": "2026-11-26", "o": 429.0, "h": 440.0, "l": 428.0, "c": 430.18,
               "v": 18641820.0, "amt": 555378752.0, "turnover": 2.15},
              {"d": "2026-11-27", "o": 434.95, "h": 516.15, "l": 430.69, "c": 516.15,
               "v": 70822016.0, "amt": 33396779008.0, "turnover": 6.38}],
    "intraday": [{"t": "09:30", "p": 440.87, "avg": 440.87, "v": 19528.0},
                 {"t": "14:59", "p": 516.15, "avg": 471.91, "v": 5543.0}],
    "chip": {"bins": [{"price": 400.0, "weight": 0.5, "profit": True},
                      {"price": 500.0, "weight": 0.5, "profit": True}],
             "avg_cost": 450.0, "profit_ratio": 1.0, "range90": [400.0, 500.0],
             "peak": 420.0, "last_close": 516.15, "bars_used": 2,
             "method": "stub", "derived": True},
    "key_levels": [{"type": "prev_high", "label": "昨高", "value": 440.0, "source": "日K"}],
    "flow": {"main_in_yi": 209.42, "main_out_yi": 169.79, "main_net_yi": 39.63,
             "retail_net_yi": -39.64, "note": "仅交叉验证，不进入触发条件", "derived": True},
    "sector": {"concepts": ["5G概念"], "industry": ["山东板块"], "sector_limit_ups": 207},
    "data_quality": {"source": "opentdx", "quality": "ok", "collected_at": "2026-11-29T18:00"},
}


class StubService:
    def market_snapshot(self, force: bool = False) -> dict:
        snap = make_snapshot()
        # /api/v2/search 只读快照的 _rows（内部字段，不进响应体）
        snap["_rows"] = [
            {"code": "300308", "name": "中际旭创", "chg": 19.98, "close": 516.15,
             "amount": 33_397_000_000.0, "amount_yi": 333.97, "is_limit_up": True,
             "sector": "5G概念"},
            {"code": "300502", "name": "新易盛", "chg": 20.0, "close": 226.84,
             "amount": 26_924_000_000.0, "amount_yi": 269.24, "is_limit_up": True,
             "sector": "5G概念"},
        ]
        return snap

    def stock(self, code: str, chip_window: int | None = None) -> dict:
        """替身签名必须与真实 ``LiveMarketService.stock`` 一致。

        旧替身只收 ``code``，而路由传的是 ``stock(code, chip_window=...)``，
        于是 TypeError 被路由里的 ``except Exception`` 吞成 **503**——
        用例报的是「行情不可用」，实际是替身少了一个参数。这类失败最误导人：
        看起来像网络/数据问题，其实是桩没跟上接口。
        """
        return STOCK

    def etf_rows(self) -> list[dict]:
        return [{"code": "510300", "name": "沪深300ETF华泰柏瑞", "chg": 0.35,
                 "close": 4.12, "amount": 1_200_000_000.0, "amount_yi": 12.0,
                 "is_limit_up": False, "sector": "", "kind": "etf"}]


# --------------------------------------------------------------- 判断卡

def test_judgements_are_suspended_with_bounded_confidence():
    cards = build_judgements(make_snapshot())
    # A3（D7-24）：快照带 rotation 时额外产出轮动卡，共 5 张
    assert len(cards) == 5
    assert {c["id"] for c in cards} == {f"J-20261127-0{i}" for i in range(1, 6)}
    for c in cards:
        assert c["status"] == "SUSPENDED"
        assert 0.30 <= c["confidence"] <= 0.90
        assert c["status_label"].startswith("挂起")
        # next_check 指向真实的下一交易日（不能写死日期，否则隔天就红）
        assert c["next_check"].startswith(next_trading_day())
        assert len(c["falsify"]) >= 1
        assert len(c["confirm"]) >= 1
        assert c["narrative_source"] == "template"
        assert c["fallback_used"] is True


def test_intraday_static_liquidity_card_is_observe_not_gate_veto():
    """09:41 的 J-03 不能拿 0.17x（累计/全天均）给出 DEFEND 高分并成为 veto。"""
    from kagent.strategy import gating

    snap = make_snapshot()
    snap["_intraday_partial"] = True
    snap["liquidity"] = {"amount_yi": 2405.0, "ratio": 0.17,
                         "state": "CONTRACTING", "main_net_yi": 0.0}
    cards = build_judgements(snap)
    j3 = next(c for c in cards if c["id"].endswith("-03"))
    assert "待归一" in j3["title"]
    assert j3["stance"] == "OBSERVE"
    assert j3["confidence"] <= 0.55
    assert gating.gate(cards).veto_card != j3["id"]


def test_signed_normalisation_keeps_direction():
    """A1（D7-23）：有符号归一必须区分「不动」与「暴跌」。

    旧 ``_n(x, 0, 12)`` 对 −3.8% 与 0% 都返回 0，导致科技暴跌日毫无反应。
    """
    from kagent.live.judgements import _n, _signed

    # 旧口径：暴跌与不动无从区分
    assert _n(-3.8, 0.0, 12.0) == _n(0.0, 0.0, 12.0) == 0.0
    # 新口径：负值保留方向
    assert _signed(-3.8, 0.0, 12.0) < 0
    assert _signed(0.0, 0.0, 12.0) == 0.0
    assert _signed(12.0, 0.0, 12.0) == 1.0
    assert _signed(-24.0, 0.0, 12.0) == -1.0  # 截断到 −1
    # 量能：低于中性点 1.0x 即为负
    assert _signed(0.59, 1.0, 0.7) < 0
    assert _signed(1.7, 1.0, 0.7) > 0


def test_stance_follows_direction_not_constant():
    """A1：立场由方向分推导，不再写死 ATTACK。"""
    from kagent.live.judgements import _stance_of

    assert _stance_of(-0.5) == "DEFEND"           # 暴跌 → 防守
    assert _stance_of(-0.8, 0.55) == "DEFEND"
    assert _stance_of(0.5, 0.80) == "ATTACK"      # 强势且确定 → 进攻
    assert _stance_of(0.5, 0.50) == "OBSERVE"     # 方向对但不确定 → 观察
    assert _stance_of(0.0) == "OBSERVE"


def test_confidence_measures_certainty_not_bullishness():
    """A1：置信度衡量确定性——暴跌同样可以高置信（只是方向相反）。"""
    from kagent.live.judgements import _card_confidence

    strong_down = _card_confidence([(0.55, -0.9), (0.25, -0.8), (0.20, -0.7)])
    flat = _card_confidence([(0.55, 0.0), (0.25, 0.0), (0.20, 0.0)])
    assert 0.30 <= flat < strong_down <= 0.90
    assert strong_down > 0.80                       # 证据充分，不该被压成 0.30
    assert flat == pytest.approx(0.30, abs=1e-6)    # 无方向 → 落到下限


def test_judgement_follows_selloff_direction():
    """A1 集成：科技杀跌 + 缩量的快照，J1 必须是「转弱/防守」，不能是「抱团 ATTACK」。"""
    snap = make_snapshot()
    idx = {x["code"]: x for x in snap["indexes"]}
    idx["000688"]["chg"] = -4.17
    idx["399006"]["chg"] = -3.16
    idx["000852"]["chg"] = -2.40
    idx["000016"]["chg"] = 0.30
    snap["size_bias"].update({"spread": -2.40, "small": -2.40, "large": 0.30})
    snap["liquidity"].update({"ratio": 0.59, "state": "CONTRACTING"})
    snap["daily"][-1].update({"tech_strength": -3.77, "amt_ratio": 0.59,
                              "kc_chg": -4.17, "cyb_chg": -3.16, "spread": -2.40})

    cards = build_judgements(snap)
    j1 = cards[0]
    assert j1["stance"] == "DEFEND"
    assert "抱团" not in j1["title"]
    assert any(k in j1["title"] for k in ("转弱", "方向不明"))
    # 打分项必须带负号（有符号归一）
    assert any(x["score"] < 0 for x in j1["breakdown"])


def test_rotation_card_built_from_sector_aggregation():
    """A3（D7-24）：板块轮动卡回答「资金从哪个板块流向哪个板块」。"""
    cards = build_judgements(make_snapshot())
    rot = next(c for c in cards if c["seq"] == 5)
    assert rot["id"].endswith("-05")
    assert rot["agent"] == "FlowAgent"
    assert "芯片" in rot["title"] and "房地产" in rot["title"]
    # 板块级资金口径必须写明（A4 边界）
    assert any("板块级聚合" in r["detail"] for r in rot["rules"])
    assert rot["falsify"] and rot["confirm"]
    # 轮动成立时给 ATTACK/DEFEND，否则 OBSERVE
    assert rot["stance"] in ("ATTACK", "DEFEND", "OBSERVE")


def test_rotation_card_absent_when_unavailable():
    """A3：板块数据取数失败时不生成轮动卡，绝不猜。"""
    snap = make_snapshot()
    snap["rotation"] = {"available": False, "strong": [], "weak": [],
                        "spread": 0.0, "switching": False}
    cards = build_judgements(snap)
    assert len(cards) == 4
    assert all(c["seq"] != 5 for c in cards)


def test_counterpart_never_self_references():
    """A5 回归：中立档（OBSERVE）的对立面不得与主卡同标题。

    实测曾经出现 J3「量能持平」的对立面也叫「量能持平」——因为中性分支
    直接取了 titles[2]，而它就是中性措辞本身。对立面必须指向**另一端**。
    """
    from kagent.live.judgements import _counterpart_title

    cases = [
        (3, "量能持平（1.09x），存量博弈"),
        (3, "流动性收缩，降低进攻预期"),
        (3, "两市放量 1.4x，增量资金确认"),
        (4, "大小盘风格均衡，无明确偏向"),
        (4, "权重抗跌 > 小盘，资金转向确定性"),
        (5, "板块轮动：芯片 ← 资金，机器视觉 → 失血"),
        (5, "板块分化：昨日首板 强于 化学制品"),
    ]
    for seq, title in cases:
        _, cp_title = _counterpart_title(seq, title, ["芯片"])
        assert cp_title != title, f"J{seq} 对立面自指：{title}"


def test_every_card_has_counterpart():
    """A5（D7-25）：每张判断卡都挂对立面，系统不会只有单边观点。"""
    for c in build_judgements(make_snapshot()):
        cp = c["counterpart"]
        assert cp is not None, f"{c['id']} 缺 counterpart"
        assert cp["stance"] in ("ATTACK", "DEFEND", "OBSERVE")
        assert cp["title"]
        # W4：只保留展示互补，不再叫 confidence，也不代表概率/不参与门控。
        assert "confidence" not in cp
        assert cp["display_only"] is True
        assert abs(cp["display_complement"]
                   - (1.0 - c["evidence_strength"])) < 1e-9
        assert "不参与门控" in cp["rule"]


def test_cards_expose_evidence_strength_alias_not_probability():
    for c in build_judgements(make_snapshot()):
        assert c["evidence_strength"] == c["confidence"]
        assert c["confidence_deprecated"] is True


def test_counterpart_is_logical_opposite():
    """A5：对立面确实是对立的，不是复制。"""
    for c in build_judgements(make_snapshot()):
        cp = c["counterpart"]
        assert cp["title"] != c["title"], f"{c['id']} 对立面标题与主卡相同"


def test_emotion_axis_keeps_defend_on_both_ends():
    """A5：情绪位置卡（J2）过热与退潮两端都是防守，对立面不应翻成进攻。"""
    snap = make_snapshot()
    # 造一个退潮场景
    snap["indexes"][2]["chg"] = -4.17   # 科创50
    snap["indexes"][1]["chg"] = -3.16   # 创业板
    snap["liquidity"]["ratio"] = 0.59
    snap["daily"][-1].update({"tech_strength": -3.77, "amt_ratio": 0.59,
                              "kc_chg": -4.17, "cyb_chg": -3.16})
    j2 = next(c for c in build_judgements(snap) if c["seq"] == 2)
    assert "退潮" in j2["title"]
    assert j2["stance"] == "DEFEND"
    assert j2["counterpart"]["stance"] == "DEFEND"   # 高潮也是防守


def test_build_rotation_aggregates_sector_limits_and_flow():
    """A3/A4：板块聚合把成分股涨跌停家数与主力净流入求和，单票不单独外泄。"""
    from kagent.live.service import _build_rotation

    rows = [
        {"code": "300308", "name": "中际旭创", "chg": -7.36, "is_limit_up": False,
         "is_limit_down": False, "main_net": -24.5e8, "amount": 1e10},
        {"code": "300502", "name": "新易盛", "chg": -7.96, "is_limit_up": False,
         "is_limit_down": False, "main_net": -22.3e8, "amount": 9e9},
        {"code": "000002", "name": "万科A", "chg": 10.14, "is_limit_up": True,
         "is_limit_down": False, "main_net": 3.14e8, "amount": 8e9},
        {"code": "600048", "name": "保利发展", "chg": 2.75, "is_limit_up": False,
         "is_limit_down": False, "main_net": 0.53e8, "amount": 7e9},
    ]
    board_map = {
        "300308": [{"board_symbol_name": "CPO概念", "board_type": "4",
                    "board_symbol": "880656", "涨停数": 1, "跌停数": 2}],
        "300502": [{"board_symbol_name": "CPO概念", "board_type": "4",
                    "board_symbol": "880656", "涨停数": 1, "跌停数": 2}],
        "000002": [{"board_symbol_name": "房地产开发", "board_type": "12",
                    "board_symbol": "881418", "涨停数": 3, "跌停数": 0}],
        "600048": [{"board_symbol_name": "房地产开发", "board_type": "12",
                    "board_symbol": "881418", "涨停数": 3, "跌停数": 0}],
    }

    class FakeClient:
        def stock_belong_board(self, market, code):
            return board_map.get(code, [])

    class FakeSvc:
        _retry = staticmethod(lambda fn, tries=1, delay=0, validate=None: fn())

    rot = _build_rotation(rows, rows, FakeSvc(), FakeClient())
    assert rot["available"] is True
    names = {s["name"] for s in rot["strong"]} | {s["name"] for s in rot["weak"]}
    assert {"CPO概念", "房地产开发"} <= names

    cpo = next(s for s in rot["strong"] + rot["weak"] if s["name"] == "CPO概念")
    # 两只票的主力净流出被求和（板块级口径，不是单票）
    assert cpo["main_net_yi"] == pytest.approx(-46.8, abs=0.2)
    assert cpo["limit_down"] == 2
    # 探针口径必须白盒标注，不能冒充官方板块指数
    assert cpo["chg_basis"] == "probe_mean"
    assert cpo["probe_n"] == 2


def test_rotation_excludes_pseudo_boards():
    """A3 回归：排除 board_type=5（通达信选股条件标签），只留 4 概念 / 12 行业。"""
    from kagent.live.service import _build_rotation

    rows = [
        {"code": "002281", "name": "光迅科技", "chg": 10.0, "is_limit_up": True,
         "is_limit_down": False, "main_net": 3.9e8, "amount": 4.8e9},
        {"code": "600487", "name": "亨通光电", "chg": 5.2, "is_limit_up": False,
         "is_limit_down": False, "main_net": 1.1e8, "amount": 6.4e9},
    ]
    boards = [
        {"board_symbol_name": "5G概念", "board_type": "4", "涨停数": 5, "跌停数": 4},
        {"board_symbol_name": "昨日首板", "board_type": "5", "涨停数": 5, "跌停数": 0},
        {"board_symbol_name": "基金独门", "board_type": "5", "涨停数": 3, "跌停数": 0},
        {"board_symbol_name": "化学制品", "board_type": "12", "涨停数": 2, "跌停数": 0},
        {"board_symbol_name": "湖北板块", "board_type": "3", "涨停数": 3, "跌停数": 1},
    ]

    class FakeClient:
        def stock_belong_board(self, market, code):
            return boards

    class FakeSvc:
        _retry = staticmethod(lambda fn, tries=1, delay=0, validate=None: fn())

    rot = _build_rotation(rows, rows, FakeSvc(), FakeClient())
    names = {s["name"] for s in rot["strong"] + rot["weak"]}
    # 真实板块保留
    assert "5G概念" in names and "化学制品" in names
    # 伪板块（选股标签）与地域板块被剔除
    assert "昨日首板" not in names
    assert "基金独门" not in names
    assert "湖北板块" not in names


def test_rotation_requires_min_probe_coverage():
    """A3 回归：单探针板块（n=1）不得代表整个板块，避免一只涨停股冒充"最强板块"。"""
    from kagent.live.service import _build_rotation

    rows = [
        {"code": "300001", "name": "独苗股", "chg": 20.0, "is_limit_up": True,
         "is_limit_down": False, "main_net": 0.4e8, "amount": 1e9},
        {"code": "300002", "name": "板块A1", "chg": 1.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": 0.1e8, "amount": 9e9},
        {"code": "300003", "name": "板块A2", "chg": -1.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": -0.1e8, "amount": 8e9},
    ]
    board_map = {
        "300001": [{"board_symbol_name": "独苗概念", "board_type": "4",
                    "涨停数": 5, "跌停数": 0}],
        "300002": [{"board_symbol_name": "稳定板块", "board_type": "4",
                    "涨停数": 1, "跌停数": 0}],
        "300003": [{"board_symbol_name": "稳定板块", "board_type": "4",
                    "涨停数": 1, "跌停数": 0}],
    }

    class FakeClient:
        def stock_belong_board(self, market, code):
            return board_map.get(code, [])

    class FakeSvc:
        _retry = staticmethod(lambda fn, tries=1, delay=0, validate=None: fn())

    rot = _build_rotation(rows, rows, FakeSvc(), FakeClient())
    names = {s["name"] for s in rot["strong"] + rot["weak"]}
    assert "独苗概念" not in names      # n=1 → 剔除
    assert "稳定板块" in names          # n=2 → 保留


def test_build_rotation_prefers_board_index_over_probe_mean():
    """D12-01 回归：板块涨跌幅必须优先用板块指数 close/pre_close。

    实测失真（2026-12-07）：光刻机 131 只成分股真实均值 -3.10%、板块指数 -3.18%，
    但探针池只挑到 2 只跌幅榜前列的票（茂莱光学 -14.82 / 联合化学 -15.25），
    2 只均值 -14.82% 曾被卡片写成「光刻机均跌 -14.9%」，夸大 4.8 倍。
    """
    from kagent.live.service import _build_rotation

    rows = [
        {"code": "688502", "name": "茂莱光学", "chg": -14.82, "is_limit_up": False,
         "is_limit_down": True, "main_net": -0.73e8, "amount": 1.4e9},
        {"code": "301209", "name": "联合化学", "chg": -15.25, "is_limit_up": False,
         "is_limit_down": True, "main_net": -0.57e8, "amount": 1.0e9},
        {"code": "300308", "name": "中际旭创", "chg": 10.0, "is_limit_up": True,
         "is_limit_down": False, "main_net": 3.0e8, "amount": 9e9},
        {"code": "300502", "name": "新易盛", "chg": 5.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": 2.0e8, "amount": 8e9},
    ]
    # belong_board 自带板块指数行情：光刻机 -3.18%，CPO概念 +7.50%
    board_map = {
        "688502": [{"board_symbol_name": "光刻机", "board_type": "4",
                    "board_symbol": "880716", "close": 3199.42, "pre_close": 3304.41,
                    "涨停数": 0, "跌停数": 2}],
        "301209": [{"board_symbol_name": "光刻机", "board_type": "4",
                    "board_symbol": "880716", "close": 3199.42, "pre_close": 3304.41,
                    "涨停数": 0, "跌停数": 2}],
        "300308": [{"board_symbol_name": "CPO概念", "board_type": "4",
                    "board_symbol": "880656", "close": 107.5, "pre_close": 100.0,
                    "涨停数": 5, "跌停数": 0}],
        "300502": [{"board_symbol_name": "CPO概念", "board_type": "4",
                    "board_symbol": "880656", "close": 107.5, "pre_close": 100.0,
                    "涨停数": 5, "跌停数": 0}],
    }

    class FakeClient:
        def stock_belong_board(self, market, code):
            return board_map.get(code, [])

    class FakeSvc:
        _retry = staticmethod(lambda fn, tries=1, delay=0, validate=None: fn())

    rot = _build_rotation(rows, rows, FakeSvc(), FakeClient())
    assert rot["available"] is True
    litho = next(s for s in rot["strong"] + rot["weak"] if s["name"] == "光刻机")

    # 展示口径必须是板块指数，而不是 2 只探针的均值
    assert litho["chg"] == pytest.approx(-3.18, abs=0.02)
    assert litho["chg_basis"] == "tdx_board_index"
    assert litho["chg_source"] == "tdx"
    # 探针均值仍保留为参考，但不得冒充 chg
    assert litho["probe_mean"] == pytest.approx(-15.04, abs=0.05)
    assert litho["probe_n"] == 2
    assert abs(litho["chg"] - litho["probe_mean"]) > 10   # 两者差距巨大，必须区分

    # 价差必须由官方口径相减，不能是探针均值造出来的 +22pct 假轮动
    assert rot["spread"] == pytest.approx(7.5 - (-3.18), abs=0.02)
    assert rot["chg_basis"] == "tdx_board_index"


def test_build_rotation_excludes_thin_probe_sectors_from_poles():
    """D12-01 回归：探针 <5 只且无板块指数的板块，不得进入「最强/最弱」。

    探针池 = 成交额前 24 + 涨幅前 6 + 跌幅前 6，板块若只命中 2 只，
    它的「均值」就是那两只极端股的均值 —— 与全板块无关。
    """
    from kagent.live.service import _build_rotation

    rows = [
        # 光刻机：2 只探针，全在跌幅榜前列，**没有**板块指数返回
        {"code": "688502", "name": "茂莱光学", "chg": -14.82, "is_limit_up": False,
         "is_limit_down": True, "main_net": -0.73e8, "amount": 1.4e9},
        {"code": "301209", "name": "联合化学", "chg": -15.25, "is_limit_up": False,
         "is_limit_down": True, "main_net": -0.57e8, "amount": 1.0e9},
        # 有官方口径的板块：CPO +7.50%（5 只探针）、房地产开发 -1.20%
        {"code": "300308", "name": "中际旭创", "chg": 10.0, "is_limit_up": True,
         "is_limit_down": False, "main_net": 3.0e8, "amount": 9e9},
        {"code": "300502", "name": "新易盛", "chg": 6.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": 2.0e8, "amount": 8e9},
        {"code": "300394", "name": "天孚通信", "chg": 5.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": 1.5e8, "amount": 7e9},
        {"code": "002281", "name": "光迅科技", "chg": 7.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": 1.0e8, "amount": 6e9},
        {"code": "600487", "name": "亨通光电", "chg": 4.0, "is_limit_up": False,
         "is_limit_down": False, "main_net": 0.8e8, "amount": 5e9},
        {"code": "000002", "name": "万科A", "chg": -1.5, "is_limit_up": False,
         "is_limit_down": False, "main_net": -0.3e8, "amount": 4e9},
        {"code": "600048", "name": "保利发展", "chg": -0.9, "is_limit_up": False,
         "is_limit_down": False, "main_net": -0.2e8, "amount": 3e9},
    ]
    cpo = {"board_symbol_name": "CPO概念", "board_type": "4", "board_symbol": "880656",
           "close": 107.5, "pre_close": 100.0, "涨停数": 3, "跌停数": 0}
    re = {"board_symbol_name": "房地产开发", "board_type": "12", "board_symbol": "881418",
          "close": 98.8, "pre_close": 100.0, "涨停数": 0, "跌停数": 1}
    board_map = {
        "688502": [{"board_symbol_name": "光刻机", "board_type": "4",
                    "涨停数": 0, "跌停数": 2}],      # 无 close/pre_close
        "301209": [{"board_symbol_name": "光刻机", "board_type": "4",
                    "涨停数": 0, "跌停数": 2}],
        "300308": [cpo], "300502": [cpo], "300394": [cpo], "002281": [cpo],
        "600487": [cpo],
        "000002": [re], "600048": [re],
    }

    class FakeClient:
        def stock_belong_board(self, market, code):
            return board_map.get(code, [])

    class FakeSvc:
        _retry = staticmethod(lambda fn, tries=1, delay=0, validate=None: fn())

    rot = _build_rotation(rows, rows, FakeSvc(), FakeClient())
    names = {s["name"] for s in rot["strong"] + rot["weak"]}
    # 光刻机探针仅 2 只（<5）且无板块指数 → 不得被当成「最弱板块」
    assert "光刻机" not in names
    assert rot["weak"][0]["name"] == "房地产开发"
    assert rot["strong"][0]["name"] == "CPO概念"


def test_rotation_card_labels_probe_mean_as_incomplete():
    """D12-01 回归：卡片文案禁止把探针均值写成「板块均涨」。"""
    from kagent.live.judgements_parts.rotation_card import build_rotation_card

    snap = make_snapshot()
    snap["rotation"] = {
        "available": True,
        "strong": [{"name": "人工智能", "code": "880948", "kind": "concept",
                    "chg": -0.36, "chg_basis": "tdx_board_index", "chg_source": "tdx",
                    "probe_mean": 6.11, "probe_n": 12, "chg_min": -3.0, "chg_max": 20.02,
                    "limit_up": 19, "limit_down": 4, "net_limit": 15,
                    "main_net_yi": -30.93, "leads": []}],
        "weak": [{"name": "光刻机", "code": "880716", "kind": "concept",
                  "chg": -14.82, "chg_basis": "probe_mean", "chg_source": "probe",
                  "probe_mean": -14.82, "probe_n": 2, "chg_min": -15.25, "chg_max": -14.82,
                  "limit_up": 0, "limit_down": 2, "net_limit": -2,
                  "main_net_yi": -1.3, "leads": []}],
        "spread": 14.46, "switching": True, "chg_basis": "tdx_board_index",
    }
    card = build_rotation_card(snap, "2026-12-07", "2026-12-08",
                               {"limit_up": 48, "limit_down": 41}, {"ratio": 0.41})
    assert card is not None
    # 探针口径的板块必须显式标注，且不得出现「均跌」
    assert "均跌" not in card["claim"]
    assert "口径不完整" in card["claim"]
    assert "板块指数 -0.36%" in card["claim"]
    # 口径不完整的规则必须亮红灯（R_ROT_03 = False）
    r03 = next(r for r in card["rules"] if r["id"] == "R_ROT_03")
    assert r03["ok"] is False


def test_build_rotation_returns_unavailable_on_no_data():
    from kagent.live.service import _build_rotation

    class FakeSvc:
        _retry = staticmethod(lambda fn, tries=1, delay=0, validate=None: [])

    class FakeClient:
        def stock_belong_board(self, market, code):
            return []

    rot = _build_rotation([], [], FakeSvc(), FakeClient())
    assert rot["available"] is False


def test_when_why_how_present_and_data_backed():
    cards = build_judgements(make_snapshot())
    for c in cards:
        assert set(c["when"]) == {"at", "trigger", "detail"}
        assert c["when"]["at"].startswith("2026-11-27")
        assert "534" in c["why"]["text"] or "20,173" in c["why"]["text"] or "5.21" in c["why"]["text"]
        assert c["how"]["method"]
        assert c["how"]["verify"]


def test_evidence_rows_are_whitebox():
    cards = build_judgements(make_snapshot())
    for c in cards:
        assert len(c["evidence"]) >= 3
        for e in c["evidence"]:
            for key in ("field", "label", "value", "when", "source", "quality", "derived", "why"):
                assert key in e
            assert e["why"]
            assert e["quality"] in ("ok", "warn", "bad")
    # 资金类证据必须声明「仅交叉验证」
    flow_rows = [e for c in cards for e in c["evidence"] if "capital_flow" in e["source"]]
    assert flow_rows, "应包含资金流交叉验证证据"
    assert all("交叉验证" in e["why"] for e in flow_rows)


def test_confidence_history_recomputes_same_formula():
    cards = build_judgements(make_snapshot())
    for c in cards:
        hist = c["confidence_history"]
        assert 1 <= len(hist) <= 6
        for h in hist:
            assert 0.30 <= h["v"] <= 0.90
            assert h["t"] and h["why"]
        # 最后一点 = 当日置信度（同一公式）
        assert abs(hist[-1]["v"] - c["confidence"]) < 1e-9
        # A3 轮动卡的板块聚合无历史快照 → 只有当日一个点（契约允许的下限）
        if c["seq"] == 5:
            assert len(hist) == 1
            continue
        assert 2 <= len(hist) <= 6
        # 11-26 是低量能日 → 抱团/过热判断当日置信度明显更低
        assert hist[-2]["v"] < c["confidence"]


def test_breakdown_weights_sum_to_one():
    for c in build_judgements(make_snapshot()):
        assert abs(sum(b["weight"] for b in c["breakdown"]) - 1.0) < 1e-9
        for b in c["breakdown"]:
            assert 0 <= b["score"] <= 1
            assert b["note"]


# --------------------------------------------------------------- 观察池 / 告警 / 讨论

def test_watchlist_layers_and_roles():
    snap = make_snapshot()
    cards = build_judgements(snap)
    wl = build_watchlist(snap, cards)
    assert set(wl) == {"L1", "L2", "L3", "note"}
    # L1 只留三大指数；涨跌停 / 两市成交由顶栏统一显示，不在观察池重复一份。
    assert [x["code"] for x in wl["L1"]] == ["000001", "399006", "000688"]
    assert all(x["kind"] == "index" for x in wl["L1"])
    # 角色按**规则**判定（连板最高=龙头），不再按下标：
    # 旧断言是 ["龙头","先锋"]，等于「第 1 名永远是龙头」。
    # 本 fixture 两只都是 20cm 涨停、无连板数据 → 按成交额取龙头，但角色必须是
    # 合法的规则输出，且恰好只有一个龙头、一个 alert。
    role_set = {"龙头", "先锋", "中军", "跟风", "观察"}
    assert all(x["role"] in role_set for x in wl["L2"])
    assert [x["role"] for x in wl["L2"]].count("龙头") == 1
    assert [x for x in wl["L2"] if x["alert"]][0]["role"] == "龙头"
    assert all(x.get("role_reason") for x in wl["L2"])
    assert wl["L3"] == []


def test_alerts_carry_judgement_and_real_numbers():
    snap = make_snapshot()
    cards = build_judgements(snap)
    alerts = build_alerts(snap, cards)
    assert len(alerts) == 3
    top = alerts[0]
    assert top["code"] == "300308"
    assert top["need_confirm"] is True
    assert any("207" in w for w in top["why"])
    assert top["judgement_id"] == cards[0]["id"]


def test_discussion_has_event_ids_and_references():
    snap = make_snapshot()
    cards = build_judgements(snap)
    msgs = build_discussion(snap, cards)
    assert len(msgs) >= 8
    ids = [m["event_id"] for m in msgs]
    assert len(set(ids)) == len(ids)
    assert any(m["at"] for m in msgs), "应有 @ 责任链"
    assert any(m["tone"] == "block" for m in msgs), "应有风控红线消息"
    for m in msgs:
        assert m["agent"] and m["time"] and m["rule_version"]
        assert m["text"]
        for r in m["refs"]:
            assert r["label"] and r["value"] and r["field"]


def test_discussion_is_marked_simulated_and_drops_false_static_claims():
    """团队讨论是模板推演：必须标注；不能在缩量时写“增量”，在空仓时写“持股不动”。"""
    snap = make_snapshot()
    snap["_intraday_partial"] = True
    snap["liquidity"] = {"amount_yi": 2405.0, "ratio": 0.17,
                         "state": "CONTRACTING", "main_net_yi": -32.9}
    snap["breadth"].update({"limit_up": 18, "limit_down": 12, "up_ratio": 0.24})
    cards = build_judgements(snap)
    now = datetime(2026, 12, 23, 9, 43)
    msgs = build_discussion(snap, cards, now=now)
    assert all(m.get("simulated") is True for m in msgs)
    all_text = "\n".join(m["text"] for m in msgs)
    assert "这是增量不是存量搬家" not in all_text
    assert "情绪高潮的宽度" not in all_text
    assert "持股不动" not in all_text
    flow = next(m for m in msgs if m["agent"] == "FlowAgent")
    assert "待归一" in flow["text"]
    journal = next(m for m in msgs if m["agent"] == "JournalAgent")
    assert next_phase_check(now) in journal["text"]
    assert "09:15" not in journal["text"]


def test_verification_plan_three_stages_pending():
    snap = make_snapshot()
    cards = build_judgements(snap)
    plan = build_verification(snap, cards)
    assert [s["stage"] for s in plan["stages"]] == ["auction", "open30", "intraday"]
    for st in plan["stages"]:
        assert st["status"] == "pending"
        assert len(st["points"]) == 2
        assert all(p["result"] == "pending" for p in st["points"])
    assert plan["next_check"].startswith(next_trading_day())


# --------------------------------------------------------------- 筹码 / 结构 / 日期

def test_chip_distribution_normalises_and_reports():
    bars = []
    price = 10.0
    for i in range(40):
        o = price
        price = price * (1.01 if i % 3 else 0.995)
        bars.append({"d": f"2026-10-{i+1:02d}", "o": o, "h": max(o, price) * 1.02,
                     "l": min(o, price) * 0.98, "c": price,
                     "v": 1_000_000.0, "amt": price * 1_000_000.0, "turnover": 3.0})
    chip = chip_distribution(bars, bins=32, window=40)
    assert chip["derived"] is True
    assert len(chip["bins"]) == 32
    assert abs(sum(b["weight"] for b in chip["bins"]) - 1.0) < 1e-3  # 输出保留 5 位小数
    assert 0.0 <= chip["profit_ratio"] <= 1.0
    assert chip["range90"][0] <= chip["range90"][1]
    assert chip["avg_cost"] > 0
    assert chip["bars_used"] == 40


def test_chip_distribution_empty_is_safe():
    chip = chip_distribution([], bins=16)
    assert chip["bins"] == []
    assert chip["derived"] is True


def test_classify_structure_rules():
    breadth = {"up": 5382, "down": 181, "flat": 17, "n": 5580, "limit_up": 534,
               "limit_down": 6, "up_ratio": 0.9645}
    assert classify_structure(breadth, 1.36, 5.21)[0] == "情绪高潮"

    panic = {"up": 800, "down": 4600, "flat": 100, "n": 5500, "limit_up": 12,
             "limit_down": 60, "up_ratio": 0.145}
    assert classify_structure(panic, 0.8, -2.0)[0] == "撤退"

    broad = {"up": 3600, "down": 1500, "flat": 200, "n": 5300, "limit_up": 70,
             "limit_down": 3, "up_ratio": 0.679}
    assert classify_structure(broad, 1.0, 0.5)[0] == "普涨"


def test_classify_ebb_after_euphoria():
    """A2（D7-23）：高潮次日退潮能被正确命名，不再落进「混沌」。

    2026-12-01 实测形态：昨日涨停 534 家、今日跌停 25 家、科技强度 -3.77%、量能 0.59x。
    旧口径（不传新参）判「混沌」，新口径判「高潮退潮」。
    """
    b = {"up": 1500, "down": 3800, "flat": 200, "n": 5500, "limit_up": 60,
         "limit_down": 25, "up_ratio": 0.273, "median": -1.8}
    # W4：旧宽度标签里「没有明确命中」回落为震荡，不再默认混沌。
    assert classify_structure(b, 0.59, -2.4)[0] == "震荡"
    # 新口径：识别退潮，并给出可追溯理由
    t, reasons = classify_structure(b, 0.59, -2.4, tech_chg=-3.77, prev_limit_up=534)
    assert t == "高潮退潮"
    assert any("534" in r for r in reasons)
    assert any("25" in r for r in reasons)


def test_classify_high_level_selloff():
    """A2：科技急杀 + 跌停显著 → 高位杀跌。"""
    b = {"up": 1200, "down": 4100, "flat": 200, "n": 5500, "limit_up": 45,
         "limit_down": 30, "up_ratio": 0.218}
    assert classify_structure(b, 1.1, -2.0, tech_chg=-4.5, prev_limit_up=40)[0] == "高位杀跌"


def test_classify_ebb_requires_real_pullback():
    """A2 反例：昨日涨停多，但今日只小跌 → 不得误判退潮。"""
    b = {"up": 2600, "down": 2700, "flat": 200, "n": 5500, "limit_up": 60,
         "limit_down": 6, "up_ratio": 0.473}
    t, _ = classify_structure(b, 0.95, -0.5, tech_chg=-1.0, prev_limit_up=534)
    assert t not in ("高潮退潮", "高位杀跌")


def test_classify_euphoria_unaffected_by_new_params():
    """A2：新增两档不得抢走「情绪高潮」的判定优先级。"""
    b = {"up": 5310, "down": 150, "flat": 40, "n": 5500, "limit_up": 534,
         "limit_down": 3, "up_ratio": 0.965, "median": 6.91}
    assert classify_structure(b, 1.36, 4.9, tech_chg=13.76, prev_limit_up=60)[0] == "情绪高潮"


def test_next_trading_day_skips_weekend():
    assert next_trading_day(datetime(2026, 11, 27, 18, 0)) == "2026-11-30"  # 周五 → 周一
    assert next_trading_day(datetime(2026, 11, 28, 10, 0)) == "2026-11-30"  # 周六 → 周一


def test_session_phase_weekend_idle():
    phase, note = session_phase(datetime(2026, 11, 29, 10, 0))
    assert phase == "IDLE"
    assert "周末" in note


# --------------------------------------------------------------- API

@pytest.fixture()
def client(monkeypatch) -> TestClient:
    monkeypatch.setattr(live_api, "_service", StubService())
    live_api._cache.clear()
    app: FastAPI = create_app(InMemoryMemoryStore(), EventBus())
    return TestClient(app)


def test_api_bootstrap_shape(client: TestClient):
    r = client.get("/api/v2/bootstrap")
    assert r.status_code == 200
    body = r.json()
    for key in ("meta", "phase", "market", "judgements", "watchlist",
                "alerts", "discussion", "decision_audit", "verification",
                "timeline", "risk"):
        assert key in body
    # 旧模板讨论退出主接口；新右栏走真实事件审计。
    assert body["discussion"] == []
    assert body["decision_audit"]["events"]
    assert all(e["simulated"] is False for e in body["decision_audit"]["events"])
    assert body["meta"]["trade_date"] == "2026-11-27"
    assert body["market"]["structure"]["type"] == "情绪高潮"
    assert body["meta"]["next_trading_day"] == next_trading_day()
    # 下一验证应是尚未到点的时间轴节点，不是 next_trading_day()+09:15
    assert body["phase"]["next_check"] == next_phase_check()
    assert body["risk"]["position_cap"] == 0.6
    # 精确时段轴：补上 09:25 等开盘、11:30 午休、13:00 午后重开、
    # 14:57 收盘集合竞价，避免午休/收盘竞价被错误地当作盘中。
    tl = body["timeline"]
    assert [n["id"] for n in tl] == [
        "premarket", "auction", "preopen", "open30", "intraday", "lunch",
        "afternoon", "t_window", "close_auction", "close", "plan",
    ]
    assert sum(1 for n in tl if n.get("state") == "now") <= 1   # 至多一个「此刻」


def test_decision_audit_challenge_endpoint_calls_generator(client: TestClient, monkeypatch):
    from kagent.live import decision_challenge as dc

    called = {}

    def fake_generate(snap, cards, *, provider=None):
        called["as_of"] = snap.get("as_of")
        called["n"] = len(cards or [])
        return {"ok": True, "reason": "", "challenges": [],
                "run_id": "CHR-TEST", "provider": "fake", "model": "m"}

    monkeypatch.setattr(dc, "generate_and_save", fake_generate)
    r = client.post("/api/v2/decision-audit/challenge")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and called["n"] >= 4
    assert "advisory" in body["note"]


def test_api_market_and_bootstrap_have_unified_freshness_meta(client: TestClient):
    """2026-12-24：/market 与 /bootstrap 的 meta 统一带新鲜度字段。"""
    fields = ("request_id", "server_time", "observed_at", "expires_at",
              "finalized", "stale", "source", "quality")
    for path in ("/api/v2/market", "/api/v2/bootstrap"):
        meta = client.get(path).json()["meta"]
        for f in fields:
            assert f in meta, f"{path} meta 缺 {f}"
        assert meta["finalized"] is False
        assert meta["stale"] is False
        assert str(meta["request_id"]).startswith("req-")
        # observed_at 是快照真实抓取时刻，不是 generated_at / now()
        assert meta["observed_at"] == meta.get("collected_at")


def test_api_tick_has_freshness_meta(client: TestClient):
    class _Fast:
        quality = "ok"

        def latest(self):
            return {"t": "10:00:00", "ts": "2026-11-27T10:00:00", "seq": 3,
                    "quality": "ok", "error": "", "interval_s": 1.0,
                    "effective_s": 1.0, "indexes": []}

    import kagent.live.api as _api

    old, _api._fast = _api._fast, _Fast()
    try:
        body = client.get("/api/v2/tick").json()
    finally:
        _api._fast = old
    meta = body["meta"]
    assert meta["observed_at"] == "2026-11-27T10:00:00"
    assert meta["finalized"] is False and meta["stale"] is False
    assert meta["expires_at"].startswith("2026-11-27T10:00:01")
    assert meta["request_id"].startswith("req-")


def test_api_judgements_lite(client: TestClient):
    r = client.get("/api/v2/judgements")
    assert r.status_code == 200
    body = r.json()
    assert len(body["judgements"]) == 5   # A3 起含轮动卡（J-05）
    for j in body["judgements"]:
        assert {"id", "title", "status", "confidence", "confidence_history"} <= set(j)


def test_api_search_merges_etf_with_stock_results(client: TestClient):
    etf = client.get("/api/v2/search", params={"q": "etf"}).json()
    assert etf["total"] == 1
    assert etf["items"][0]["code"] == "510300"
    assert etf["items"][0]["kind"] == "etf"

    stock = client.get("/api/v2/search", params={"q": "中际"}).json()
    assert stock["items"][0]["code"] == "300308"
    assert stock["items"][0]["kind"] == "stock"


def test_api_search_matches_full_name_when_quote_name_has_ex_prefix(client: TestClient, monkeypatch):
    """除权日行情简称变成 XD贵州茅（还被截短），搜“贵州茅台”仍要命中。

    2026-12-19 实测：q=贵州茅台 → 0 条，q=600519 → XD贵州茅。
    """
    original = live_api._service.market_snapshot

    def with_ex_rights_row(force: bool = False) -> dict:
        snap = original(force)
        snap["_rows"] = [*snap.get("_rows", []), {
            "code": "600519", "name": "XD贵州茅", "chg": 2.02, "close": 1516.44,
            "amount": 5_044_425_728.0, "amount_yi": 50.44, "is_limit_up": False,
            "sector": "白酒",
        }]
        return snap

    monkeypatch.setattr(live_api._service, "market_snapshot", with_ex_rights_row)
    for query in ("贵州茅台", "XD贵州茅", "茅台", "600519"):
        got = client.get("/api/v2/search", params={"q": query})
        assert got.status_code == 200
        assert got.json()["items"][0]["code"] == "600519", (query, got.json())


def test_api_search_keeps_stock_results_if_etf_source_fails(client: TestClient, monkeypatch):
    def fail() -> list[dict]:
        raise RuntimeError("ETF source down")

    monkeypatch.setattr(live_api._service, "etf_rows", fail)
    r = client.get("/api/v2/search", params={"q": "中际"})
    assert r.status_code == 200
    body = r.json()
    assert body["items"][0]["code"] == "300308"
    assert body["items"][0]["kind"] == "stock"


def test_api_stock_and_decision(client: TestClient):
    r = client.get("/api/v2/stock/300308")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "中际旭创"
    assert body["chip"]["derived"] is True
    assert len(body["kline"]) == 2

    ok = client.post("/api/v2/decision",
                     json={"target": "J-20261127-01", "action": "accept", "reason": "等竞价确认"})
    assert ok.status_code == 200
    assert ok.json()["ok"] is True

    bad = client.post("/api/v2/decision",
                      json={"target": "x", "action": "buy"})
    assert bad.status_code == 400

    listed = client.get("/api/v2/decisions").json()
    assert listed["n"] == 1
    assert listed["items"][0]["operator"] == "human"


def test_api_has_no_order_endpoint(client: TestClient):
    """红线：不提供任何下单/交易接口。"""
    paths = {route.path for route in client.app.routes}
    for forbidden in ("/orders", "/order", "/trade", "/api/v2/order"):
        assert forbidden not in paths


# ------------------------------------------------- D12-14 空数据不得冒充盘面结论


def test_classify_structure_empty_breadth_is_not_collapse():
    """盘前横截面未就绪（全 0）时不得判「撤退」，且不得编造盘面理由。

    D12-14 实盘复现：旧实现命中 ``up_ratio(0) < 0.35`` 且
    ``limit_down(0) >= limit_up(0)``（0>=0 恒真），把「没有数据」说成
    「撤退」，理由还是「上涨占比 0%」「跌停 0 家 ≥涨停 0 家」这种自相矛盾的话。
    """
    empty = {"n": 0, "up": 0, "down": 0, "flat": 0,
             "limit_up": 0, "limit_down": 0, "up_ratio": 0.0}
    label, reasons = classify_structure(empty, 1.0, 0.0)
    assert label == "数据缺失", f"空数据被判成了 {label}"
    assert not any("上涨占比" in r for r in reasons), "为由空数据编造了盘面理由"


def test_classify_structure_real_collapse_still_works():
    """修复不能削弱真撤退：宽度崩 + 跌停成片仍必须判「撤退」。"""
    panic = {"n": 5580, "up": 1200, "down": 4200, "flat": 180,
             "limit_up": 18, "limit_down": 45, "up_ratio": 0.215}
    assert classify_structure(panic, 1.0, 0.0)[0] == "撤退"


def test_classify_structure_zero_limit_counts_is_not_panic():
    """涨停=跌停=0 时 ``0>=0`` 不得单独构成「恐慌」类撤退理由。"""
    zero = {"n": 5580, "up": 1900, "down": 3600, "flat": 80,
            "limit_up": 0, "limit_down": 0, "up_ratio": 0.34}
    label, reasons = classify_structure(zero, 1.0, 0.0)
    # 宽度确实崩（34% < 35%）+ 涨停为 0，仍应判撤退，但理由必须是「涨停仅 0 家」
    # 而不是「跌停 0 家 ≥涨停 0 家」这种伪恐慌
    assert not any("跌停 0 家" in r for r in reasons), f"伪恐慌理由：{reasons}"
