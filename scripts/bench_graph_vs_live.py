"""对照实验：同一份输入，LangGraph 状态机 vs 在线判定，各产出什么、耗时多少。

只做只读观察，不写任何运行时目录（store 用 InMemory，快照用假数据）。
"""
from __future__ import annotations

import time
import tracemalloc

# ---------------------------------------------------------------- 假快照


def make_snap():
    """构造一份结构与真实 market_snapshot() 同形的快照（字段名对齐 service._build_snapshot）。"""
    rows = []
    for i in range(5500):
        chg = 1.0 if i % 3 else -1.0
        rows.append({
            "code": f"{600000+i}", "name": f"股票{i}",
            "pre_close": 10.0, "open": 10.1, "high": 10.5, "low": 9.9,
            "close": 10.0 * (1 + chg / 100), "chg": chg,
            "amount": 1e8, "amount_yi": 1.0, "vol": 1e7, "turnover": 2.0,
            "vol_ratio": 1.0, "main_net": 1e6,
            "is_limit_up": False, "is_limit_down": False,
            "limit_pct": 10.0, "is_st": False, "is_bj": False,
            "is_new_listing": False, "mv_yi": 100.0,
        })
    return {
        "as_of": "2026-12-11",
        "source": "fixture",
        "collected_at": "2026-12-11T15:03:00",
        "quality": "ok",
        "structure": {"type": "混沌", "matched": ["chaos"], "basis": "ratio",
                      "decided_by": "rules:R_STRUCT_01..06", "confidence": 0.4,
                      "reasons": ["涨停 57 家 / 上涨占比 52%"]},
        "breadth": {"n": 5500, "up": 2800, "down": 2600, "flat": 100,
                    "limit_up": 57, "limit_down": 5, "fail_limit": 20,
                    "up_gt5": 120, "down_lt5": 80, "median": 0.1, "mean": 0.05,
                    "amount_yi": 11000.0, "main_net_yi": -12.0,
                    "up_ratio": 0.509, "limit_up_ratio": 0.0104},
        "indexes": [
            {"code": "000001", "name": "上证", "chg": 0.3, "close": 3200.0,
             "dev_ma20": 1.0, "spark": []},
            {"code": "399006", "name": "创业板", "chg": -0.5, "close": 2100.0,
             "dev_ma20": -0.5, "spark": []},
            {"code": "000688", "name": "科创50", "chg": 0.8, "close": 1000.0,
             "dev_ma20": 2.0, "spark": []},
            {"code": "000852", "name": "中证1000", "chg": 0.4, "close": 6000.0},
            {"code": "000016", "name": "上证50", "chg": 0.2, "close": 2600.0},
        ],
        "liquidity": {"ratio": 1.05, "amount_yi": 11000.0, "main_net_yi": -12.0},
        "size_bias": {"spread": 0.2, "large": 0.2, "small": 0.4},
        "concepts": [], "industries": [],
        "hot_concepts": [{"code": "881001", "name": "存储芯片", "chg": 3.0,
                          "limit_ups": 8, "count": 12, "flow_yi": 5.0}],
        "leaders": [], "top_list": [], "bottom_list": [],
        "daily": [], "rows": rows,
    }


# ---------------------------------------------------------------- 两条链路

def run_langgraph():
    from kagent.agents.orchestrator import invoke_orchestrator

    state = {
        "trade_date": "2026-12-11",
        "phase": "IDLE",
        "market_snapshot": make_snap(),
        "holdings": [],
        "data_quality": "ok",
        "sector_limit_up": 8,
        "leader_board_time_ok": True,
        "fail_limit_rate": 0.26,
        "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2,
        "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6,
        "market_trend": "normal",
        "plan_scenario": "inline",
        "human_confirm": True,
    }
    t0 = time.perf_counter()
    out = invoke_orchestrator(state)
    dt = time.perf_counter() - t0
    return out, dt


def run_live():
    from kagent.live import api

    t0 = time.perf_counter()
    snap = make_snap()
    cards = api.build_judgements(snap)
    dt_j = time.perf_counter() - t0
    t1 = time.perf_counter()
    alerts = api.evaluate(snap, cards, [], lambda c: {}, plans=[])
    dt_a = time.perf_counter() - t1
    return cards, alerts, dt_j, dt_a


if __name__ == "__main__":
    out, dt = run_langgraph()
    keys = sorted(k for k in out if not k.startswith("_"))
    print(f"[LangGraph]  {dt * 1000:8.1f} ms   输出键 {len(keys)} 个")
    for k in keys:
        v = out[k]
        n = len(v) if isinstance(v, list) else ("" if v is None else "")
        print(f"    - {k:24s} {type(v).__name__:10s} {n}")

    cards, alerts, dt_j, dt_a = run_live()
    print(f"\n[live] build_judgements {dt_j * 1000:7.1f} ms  → {len(cards)} 张卡")
    print(f"[live] evaluate         {dt_a * 1000:7.1f} ms  → {len(alerts)} 条告警")
    for c in cards:
        print(f"    · {c.get('id')}  {str(c.get('title'))[:40]}")
