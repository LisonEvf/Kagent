"""影子运行场景数据（plan §9 Phase 6：影子运行 5 日）。

为 5 个交易日构造「只记录不执行」的盘中输入，驱动 IntradaySentinel / TTradingAgent /
JournalAgent 跑通完整交易日闭环。场景覆盖 DoD 关键路径：

- Day1 正常行情 · 做 T 经风控通过
- Day2 正常行情 · 做 T 被 R4 拦截（仓位超 1/3）
- Day3 双维度风格变换 STYLE_SHIFT → RISK_HALT
- Day4 单维度结构⚠（不触发 STYLE_SHIFT）
- Day5 诱多（bull_trap）

所有数据为合成 fixture，不接实时行情、不触发真实交易。
"""

from __future__ import annotations

from kagent.contracts.market import FlowDivergence, SectorAnomaly

# 持仓（5 日共用；代码取自 fixture 板块成分股）
HOLDINGS = [
    {"code": "600588", "name": "用友网络", "avg_price": 40.0, "position_pct": 0.3},
    {"code": "002371", "name": "北方华创", "avg_price": 200.0, "position_pct": 0.25},
]

# 板块异动：881319=半导体，880912=机器人
SEMI = "881319"
ROBOT = "880912"

# 分时点构造：price 相对 avg_price 的偏离落在 3%–5% 且末根量能衰减 → 触发做 T
def _intraday_points(
    avg_price: float,
    last_dev: float,
    last_vol_ratio: float,
    high_extra_pct: float = 0.0,
    low_extra_pct: float = 0.0,
) -> list[dict]:
    """构造 60 个分时点：前 59 根量平稳，末根按 last_dev 偏离、last_vol_ratio 衰减。

    ``high_extra_pct`` / ``low_extra_pct`` 为末根相对 price 的上/下影幅度，
    用于模拟「突破后长上影」（诱多）等形态。返回 ``[{time, price, avg, vol, high, low}]``。
    """
    pts: list[dict] = []
    base_vol = 1000.0
    for i in range(60):
        t = 9 * 60 + 30 + i  # 9:30 起，分钟偏移
        mm, ss = divmod(t, 60)
        time = f"{mm:02d}:{ss:02d}"
        # 前 59 根在均价附近小幅波动
        if i < 59:
            price = round(avg_price * (1 + (0.02 if i % 2 else -0.01)), 2)
            vol = base_vol
            high = low = price
        else:
            # 末根：落在目标偏离，并按影幅补 high/low
            price = round(avg_price * (1 + last_dev), 2)
            vol = round(base_vol * last_vol_ratio, 1)
            high = round(price * (1 + high_extra_pct), 2)
            low = round(price * (1 - low_extra_pct), 2)
        pts.append({"time": time, "price": price, "avg": avg_price, "vol": vol, "high": high, "low": low})
    return pts


# ─────────────── 每日场景 ───────────────
SCENARIOS = {
    "2026-11-20": {
        "label": "正常行情 · 做 T 经风控通过",
        "market_trend": "normal",
        "sector_anomalies": [SectorAnomaly(board_symbol=SEMI, board_name="半导体", anomaly_count=2)],
        "divergences": [FlowDivergence(code="600588", name="用友网络", type="neutral")],
        "size_bias_minutes": 10,
        "holdings": HOLDINGS,
        "intraday": {
            "600588": _intraday_points(40.0, last_dev=0.04, last_vol_ratio=0.7),
            "002371": _intraday_points(200.0, last_dev=-0.04, last_vol_ratio=0.7),
        },
        "is_leader_boarded": True,
        "plan_scenario": "inline",
        "actual_scenario": "inline",
        "execution_note": "按 inline 预案执行，无偏差",
        "verify_hit_num": 2,
        "verify_total": 2,
    },
    "2026-11-21": {
        "label": "加速行情 · 反 T 铁律拦截（600588 反 T 禁，002371 正 T 可行）",
        "market_trend": "accelerate",
        "sector_anomalies": [SectorAnomaly(board_symbol=SEMI, board_name="半导体", anomaly_count=2)],
        "divergences": [FlowDivergence(code="002371", name="北方华创", type="neutral")],
        "size_bias_minutes": 5,
        "holdings": HOLDINGS,
        "intraday": {
            "600588": _intraday_points(40.0, last_dev=0.04, last_vol_ratio=0.7),
            "002371": _intraday_points(200.0, last_dev=-0.04, last_vol_ratio=0.7),
        },
        "is_leader_boarded": True,
        "plan_scenario": "inline",
        "actual_scenario": "inline",
        "execution_note": "加速行情：600588 上探 4% 欲反 T 被铁律拦截，002371 下探 4% 正 T 可行",
        "verify_hit_num": 1,
        "verify_total": 2,
    },
    "2026-11-22": {
        "label": "双维度风格变换 STYLE_SHIFT → RISK_HALT（情景 C 复现）",
        "market_trend": "normal",
        # 结构维度：半导体 4 只异动（≥3）；资金维度：背离 35 分钟（≥30）
        "sector_anomalies": [SectorAnomaly(board_symbol=SEMI, board_name="半导体", anomaly_count=4)],
        "divergences": [
            FlowDivergence(code="板块半导体", name="半导体", type="price_up_flow_out", confirmed=True),
        ],
        "size_bias_minutes": 35,
        "holdings": HOLDINGS,
        "intraday": {
            "600588": _intraday_points(40.0, last_dev=0.04, last_vol_ratio=0.7),
            "002371": _intraday_points(200.0, last_dev=-0.04, last_vol_ratio=0.7),
        },
        "is_leader_boarded": True,
        "plan_scenario": "inline",
        "actual_scenario": "above",
        "execution_note": "盘中 11:05 结构⚠+资金⚠ 双触发 STYLE_SHIFT，机器人卡✅→🔁，转人工复核",
        "verify_hit_num": 1,
        "verify_total": 3,
    },
    "2026-11-23": {
        "label": "单维度结构⚠（不触发 STYLE_SHIFT）",
        "market_trend": "normal",
        "sector_anomalies": [SectorAnomaly(board_symbol=SEMI, board_name="半导体", anomaly_count=3)],
        "divergences": [FlowDivergence(code="600588", name="用友网络", type="neutral")],
        "size_bias_minutes": 8,
        "holdings": HOLDINGS,
        "intraday": {
            "600588": _intraday_points(40.0, last_dev=0.04, last_vol_ratio=0.7),
            "002371": _intraday_points(200.0, last_dev=-0.04, last_vol_ratio=0.7),
        },
        "is_leader_boarded": True,
        "plan_scenario": "inline",
        "actual_scenario": "inline",
        "execution_note": "结构维度单⚠，标记观察，未触发风格切换",
        "verify_hit_num": 2,
        "verify_total": 2,
    },
    "2026-11-24": {
        "label": "诱多（bull_trap）· 突破后量价背离",
        "market_trend": "normal",
        "sector_anomalies": [SectorAnomaly(board_symbol=SEMI, board_name="半导体", anomaly_count=1)],
        "divergences": [FlowDivergence(code="600588", name="用友网络", type="neutral")],
        "size_bias_minutes": 12,
        "holdings": HOLDINGS,
        # 末根：price 突破参考位 40.2，但上影长 + 量萎缩 → 诱多
        "intraday": {
            "600588": _intraday_points(40.0, last_dev=0.035, last_vol_ratio=0.6, high_extra_pct=0.03),
            "002371": _intraday_points(200.0, last_dev=-0.04, last_vol_ratio=0.7),
        },
        "breakout_ref": 40.2,
        "is_leader_boarded": True,
        "plan_scenario": "inline",
        "actual_scenario": "inline",
        "execution_note": "600588 突破后量价背离，触发诱多告警",
        "verify_hit_num": 2,
        "verify_total": 2,
    },
}

# 影子运行交易日顺序（与 fixture 涨停池日期对齐）
TRADE_DATES = ["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"]
