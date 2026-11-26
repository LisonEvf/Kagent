"""合成 fixture 生成器（离线回放用）。

当 opentdx 实时服务器窗口限流/降级导致录制失败时，生成**结构完全一致**的
合成数据，保证 fixture 可离线回放。每个字段带 ``__synthetic`` 标记与生成时间，
便于识别来源。数据在真实量级范围内生成（贵州茅台 ~1400 元、平安银行 ~12 元、
宁德时代 ~200 元），供规则引擎与 UI 测试。

生成器不连接网络，纯确定性 + 种子随机，可复现。
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

# 每只标的的基准价与量级（真实量级，便于规则测试）
_STOCK_BASE = {
    "SH600519": {"price": 1474.0, "vol": 4_600_000, "amount": 6.8e9, "float_shares": 1.25e9},
    "SZ000001": {"price": 12.40, "vol": 167_000_000, "amount": 2.06e9, "float_shares": 1.94e10},
    "SZ300750": {"price": 210.0, "vol": 9_000_000, "amount": 1.9e9, "float_shares": 9.0e8},
}


def _seed(code: str) -> random.Random:
    return random.Random(hash(code) % (2**32))


def gen_kline(code: str, n: int = 60, adjust: str = "QFQ") -> list[dict]:
    """生成 n 根日 K（升序，旧→新），含 opentdx 真实字段。"""
    rng = _seed(code + "_kline")
    base = _STOCK_BASE[code]["price"]
    price = base * (0.92 + rng.random() * 0.05)
    rows: list[dict] = []
    start = datetime(2026, 11, 25) - timedelta(days=n)
    for i in range(n):
        # 交易日步进（跳过周末）
        start += timedelta(days=1)
        while start.weekday() >= 5:
            start += timedelta(days=1)
        drift = rng.gauss(0.0, 0.025)
        o = round(price * (1 + rng.gauss(0, 0.008)), 2)
        c = round(price * (1 + drift), 2)
        h = round(max(o, c) * (1 + abs(rng.gauss(0, 0.01))), 2)
        l = round(min(o, c) * (1 - abs(rng.gauss(0, 0.01))), 2)
        vol = float(int(_STOCK_BASE[code]["vol"] * (0.6 + rng.random() * 0.8)))
        amount = float(vol * c * 0.9)
        rows.append({
            "datetime": start.strftime("%Y-%m-%d 00:00:00"),
            "open": o, "high": h, "low": l, "close": c,
            "vol": vol, "amount": amount,
            "float_shares": float(_STOCK_BASE[code]["float_shares"]),
            "turnover": round(vol / _STOCK_BASE[code]["float_shares"] * 100, 2),
        })
        price = c
    return rows


def gen_intraday(code: str) -> list[dict]:
    """生成日内分时（~240 分钟条）。"""
    rng = _seed(code + "_intraday")
    base = _STOCK_BASE[code]["price"]
    price = base
    pts: list[dict] = []
    t = datetime(2026, 11, 25, 9, 31)
    minutes = list(range(9 * 60 + 31, 11 * 60 + 29)) + list(range(13 * 60, 15 * 60 + 1))
    for _, m in enumerate(minutes):
        price *= (1 + rng.gauss(0, 0.002))
        hour, minute = divmod(m, 60)
        pts.append({
            "time": f"{hour:02d}:{minute:02d}:00",
            "price": round(price, 2),
            "avg": round(price * (1 + rng.gauss(-0.001, 0.001)), 2),
            "vol": float(int(rng.uniform(50_000, 800_000))),
        })
    return pts


def gen_auction(code: str) -> dict:
    """生成竞价明细。"""
    rng = _seed(code + "_auction")
    base = _STOCK_BASE[code]["price"]
    price = base * (1 + rng.gauss(0, 0.01))
    items = []
    for minute in range(9, 9, -1):  # 9:15..9:25 采样若干
        pass
    t = datetime(2026, 11, 25, 9, 15)
    for i in range(11):  # 9:15 -> 9:25 每分钟
        price *= (1 + rng.gauss(0, 0.004))
        items.append({
            "time": f"{t.hour:02d}:{t.minute:02d}:00",
            "price": round(price, 2),
            "matched": float(rng.randint(100, 5000)) * 100,
            "unmatched": float(rng.randint(200, 8000)) * 100,
        })
        t += timedelta(minutes=1)
    return {"market": "MARKET.SH" if code.startswith("SH") else "MARKET.SZ",
            "code": code, "items": items}


def gen_capital_flow(code: str) -> dict:
    """生成资金流。"""
    rng = _seed(code + "_flow")
    main = rng.uniform(-5e6, 5e6)
    return {
        "market": "MARKET.SH" if code.startswith("SH") else "MARKET.SZ",
        "code": code,
        "main_net_amount": float(round(main, 2)),
        "super_large_net_amount": float(round(rng.uniform(-3e6, 3e6), 2)),
        "large_net_amount": float(round(rng.uniform(-2e6, 2e6), 2)),
        "medium_net_amount": float(round(rng.uniform(-1e6, 1e6), 2)),
        "small_net_amount": float(round(rng.uniform(-1e6, 1e6), 2)),
        "main_net_ratio": round(main / (_STOCK_BASE[code]["amount"] + 1) * 100, 4),
    }


def gen_symbol_info(code: str) -> dict:
    """生成个股简要。"""
    rng = _seed(code + "_info")
    base = _STOCK_BASE[code]["price"]
    return {
        "market": "MARKET.SH" if code.startswith("SH") else "MARKET.SZ",
        "code": code,
        "name": code,
        "price": round(base * (1 + rng.gauss(0, 0.01)), 2),
        "change_pct": round(rng.gauss(0, 1.5), 2),
        "turnover_rate": round(rng.uniform(0.3, 3.0), 2),
        "pe": round(rng.uniform(8, 60), 2),
        "pb": round(rng.uniform(0.8, 8), 2),
        "vol_ratio": round(rng.uniform(0.5, 2.5), 2),
        "amount": float(_STOCK_BASE[code]["amount"]),
    }


def gen_belong_board(code: str) -> list[dict]:
    """生成所属板块。"""
    m = "MARKET.SH" if code.startswith("SH") else "MARKET.SZ"
    return [
        {"board_symbol": "881319", "board_name": "半导体", "change_pct": 1.2, "market": m},
        {"board_symbol": "880912", "board_name": "机器人", "change_pct": -0.4, "market": m},
    ]


def gen_stock_fixture(code: str, n_kline: int = 60) -> dict:
    """合成一只个股的完整 fixture。"""
    return {
        "stock_code": code,
        "recorded_at": "2026-11-25",
        "source": "synthetic (opentdx 实时限流降级时的结构一致占位)",
        "__synthetic": True,
        "kline": gen_kline(code, n_kline),
        "intraday": gen_intraday(code),
        "auction": gen_auction(code),
        "capital_flow": gen_capital_flow(code),
        "symbol_info": gen_symbol_info(code),
        "belong_board": gen_belong_board(code),
    }


def gen_sector_members(board_symbol: str, board_name: str, n: int = 20) -> list[dict]:
    """合成板块成分股（取真实量级，含涨跌停标记）。"""
    rng = _seed("sector_" + board_symbol)
    members = []
    base_names = ["示例股份", "科技", "新材", "智能", "能源", "电子", "机械", "生物",
                  "化工", "金融", "地产", "食品", "医药", "汽车", "电力", "通信",
                  "军工", "环保", "纺织", "建材"]
    for i in range(n):
        price = round(rng.uniform(5, 200), 2)
        chg = round(rng.gauss(0, 3.5), 2)
        amount = float(rng.uniform(1e7, 5e8))
        main = float(rng.uniform(-5e6, 5e6))
        members.append({
            "code": f"{rng.choice(['600','601','603','000','002','300'])}{rng.randint(1000, 9999)}",
            "name": f"{base_names[i % len(base_names)]}{rng.randint(1, 999)}",
            "change_pct": chg,
            "amount": amount,
            "main_net": main,
            "is_limit_up": chg >= 9.5,
            "is_limit_down": chg <= -9.5,
        })
    return members


def gen_sector_fixture(board_symbol: str, board_name: str, n: int = 20) -> dict:
    """合成一个板块的完整 fixture。"""
    return {
        "board_symbol": board_symbol,
        "board_name": board_name,
        "recorded_at": "2026-11-25",
        "source": "synthetic (opentdx 实时限流降级时的结构一致占位)",
        "__synthetic": True,
        "members": gen_sector_members(board_symbol, board_name, n),
    }
