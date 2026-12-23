"""阈值配置（plan §12.6 / M-11 修复）。

判定阈值集中由 :func:`threshold_config` 管理，**不硬编码在 Agent 内**。

M-11：原 ``confirmed≥2 且无 falsified → confirmed`` 是自造判定并伪引不存在的
plan §12.2。现改为：判定阈值（``verify.confirmed_min`` / ``verify.pending_max``）
与逐点阈值（如 ``auction.open_pct_min``）均经 ``threshold_config`` 读取。

语义记忆（``store.get_effective_threshold``，async）是阈值唯一来源；本模块提供
同步读入口（带默认值），供纯规则 Agent（AuctionAgent / Open30Agent）使用。
"""

from __future__ import annotations

# 默认阈值（无语义记忆时的兜底；生产由语义记忆覆盖）
_DEFAULTS: dict[str, float | int] = {
    # 三段验证判定（M-11：替代自造的 "confirmed≥2"）
    "verify.confirmed_min": 2,
    "verify.pending_max": 1,
    # 竞价逐点阈值
    "auction.open_pct_min": 2.0,        # 龙头高开≥2%
    "auction.volume_ratio_min": 1.2,    # 竞价量≥昨同期 1.2 倍
    "auction.sector_high_open_min": 0.5,  # 板块高开家数≥50%
    # 开盘30 板块涨停阈值（N-11：按结构类型）
    "open30.sector_limit_up.grouping": 6,          # 抱团：涨停集中≥6 家
    "open30.sector_limit_up.trend_continuation": 4,  # 普涨：放量普涨，集中度要求放宽
    "open30.sector_limit_up.speculation": None,     # 妖股：不适用（不以此点确认）
    # 开盘30 非主线上涨家数阈值（N-11 新增确认点：非主线不恶化）
    "open30.advance_non_main.grouping": 0.0,        # 抱团：非主线不转负即可
    "open30.advance_non_main.trend_continuation": 100.0,  # 普涨：非主线需 substantial 参与
    # 风控阈值（C7：R4 做 T 仓位上限）
    "risk.t_position_max": 1 / 3,                   # 做 T 仓位≤1/3（plan §6.2 铁律）
    # 个股单票分析（P_STOCK_01）—— 自动复算与提醒口径，全部可配
    "stock_analysis.daily_budget": 120,             # 单票分析 LLM 日调用上限（与阶段分析分开计）
    "stock_analysis.hourly_budget": 40,             # 单票分析 LLM 每小时上限（防误触刷爆）
    "stock_analysis.watch_min_interval_s": 300,     # 同一自选票自动复分析的最小间隔
    "stock_analysis.manual_min_interval_s": 0,      # 手动触发不受间隔限制（0 = 不限制）
    "stock_analysis.min_confidence_alert": 0.6,     # 低于此置信度不推「结论变更」提醒
    "stock_analysis.alert_on_action_change": 1,     # 1 = action 变化时推提醒
    "stock_analysis.watch_max_items": 20,           # 自选上限（保护数据源与预算）
    "stock_analysis.watch_queue_size": 8,           # 复分析队列深度（满了丢最旧）
    "stock_analysis.confidence_delta_alert": 0.2,   # 置信度变化达到此幅度也推提醒
    "stock_analysis.flow_flip_yi": 0.3,             # 主力净额拐点判定基准（亿，绝对量）
    # 上下文深度：K 线明细展开多少根（越长信息越全，但会挤占结构判断的注意力）
    "stock_analysis.kline_lines": 30,
    # 输出预算：None = 跟随全局 llm_max_output_tokens；设了才覆盖
    "stock_analysis.max_tokens": None,
    # 单次分析的 LLM 超时（秒）。None = 跟随全局 llm_request_timeout_s。
    # 单独可配的意义：单票分析比叙述短，通常不需要叙述那么久的等待。
    "stock_analysis.timeout_s": None,
    # 采样温度：v2 放开到 0.6 允许模型权衡；风险由证伪条件+一致性校验兜住
    "stock_analysis.temperature": 0.6,
    # 允许模型在分析中调用工具补数据（1=开）。v1 因小模型工具循环禁用，
    # deepseek-flash 实测支持良好，v3.1 起默认开启。
    "stock_analysis.enable_tools": 1,
    # ---- 持仓级主动预警（P_STOCK_04）----
    # 接近止损：剩余空间 ≤ 止损地板的这个比例 → 提前预警（0.5 = 半个止损幅度）
    "monitor.holding.near_stop_frac": 0.5,
    # 浮盈回撤：曾达到止盈线后回吐超过「最高浮盈」的这个比例 → 止盈纪律提醒
    "monitor.holding.profit_giveback_frac": 1 / 3,
    # 浮盈回撤：日内高点回撤达到此值（%）才提醒（避免刚回撤 1% 就响）
    "monitor.holding.profit_giveback_drawdown_pct": 3.0,
    # 加仓过热：当日涨幅 ≥ 延伸线的这个倍数时提示「不许追着加仓」
    "monitor.holding.add_overheat_ratio": 1.0,
    # 板块退潮：所属板块涨跌 ≤ 此值（%）且个股未破位 → 预警
    "monitor.holding.sector_retreat_pct": -3.0,
    # 尾盘决策窗起始时刻（HH:MM）：之后满足减半条件且可卖 → 提醒当日最后一次机会
    "monitor.holding.tail_window": "14:30",
    # 市场级告警阈值（monitor.evaluate / alert_coverage 共用同源，别各写各的）
    "monitor.index_drop_pct": -2.0,     # 指数跌幅 ≤ 此值 → INDEX_DROP
    "monitor.breadth_weak_ratio": 0.30,  # 上涨占比 < 此值 → BREADTH_COLLAPSE
    # ---- W4：市场读数（四维事实；不是动作阈值）----
    "market_read.breadth.broad_up_ratio": 0.70,
    "market_read.breadth.weak_up_ratio": 0.35,
    # ---- 超跌反弹参考标准（reference_only；不是动作阈值）----
    # 20日涨跌幅 ≤ 此值记作超跌；当日收阳且收盘位置 ≥ close_pos_min 记作收阳收回。
    "market_read.oversold_rebound.chg_20d_max": -20.0,
    "market_read.oversold_rebound.close_pos_min": 0.60,
    "market_read.oversold_rebound.min_universe": 100,
    "market_read.oversold_rebound.top_n": 20,
    # ---- W4：RuleEngine 的结构参考标签（唯一样本化结构引擎；reference_only）----
    "rule.structure.puzhang_advance": 3500,
    "rule.structure.puzhang_limit_up": 60,
    "rule.structure.puzhang_limit_down": 5,
    "rule.structure.euphoria_limit_up": 80,
    "rule.structure.euphoria_boards": 5,
    "rule.structure.euphoria_fail": 0.20,
    "rule.structure.tuicui_fail": 0.25,
    "rule.structure.tuicui_advance": 1500,
    "rule.structure.tuicui_limit_down": 10,
    "rule.structure.grouping_sector": 8,
    "rule.structure.grouping_boards": 3,
    "rule.structure.yaogu_limit_up": 40,
    "rule.structure.yaogu_boards": 3,
    "rule.structure.hunxao_limit_up": 40,
    "rule.structure.hunxao_fail": 0.20,
    "rule.structure.puzhang_advance_ratio": 0.80,
    "rule.structure.puzhang_limit_up_ratio": 0.0140,
    "rule.structure.puzhang_limit_down_ratio": 0.0009,
    "rule.structure.euphoria_limit_up_ratio": 0.0145,
    "rule.structure.tuicui_advance_ratio": 0.35,
    "rule.structure.tuicui_limit_down_ratio": 0.0018,
    "rule.structure.yaogu_limit_up_ratio": 0.0073,
    "rule.structure.hunxao_limit_up_ratio": 0.0073,
    # ---- W4：旧宽度标签（reference_only；保留其阈值以便审计/回放，不再驱动动作）----
    "legacy_structure.euphoria_limit_up": 80,
    "legacy_structure.euphoria_up_ratio": 0.70,
    "legacy_structure.euphoria_spread": 1.0,
    "legacy_structure.broad_advance": 3500,
    "legacy_structure.broad_limit_up": 60,
    "legacy_structure.broad_limit_down": 5,
    "legacy_structure.ebb_prev_lu": 150,
    "legacy_structure.ebb_prev_halved_min": 60,
    "legacy_structure.ebb_halved_ratio": 0.6,
    "legacy_structure.ebb_limit_down": 10,
    "legacy_structure.ebb_tech_drop": 2.0,
    "legacy_structure.ebb_liq_ratio": 0.85,
    "legacy_structure.selloff_tech_drop": 3.0,
    "legacy_structure.selloff_limit_down": 20,
    "legacy_structure.retreat_up_ratio": 0.35,
    "legacy_structure.retreat_limit_down": 40,
    "legacy_structure.retreat_limit_up": 40,
    "legacy_structure.fail_retreat_rate": 0.25,
    "legacy_structure.chaos_limit_up": 40,
    "legacy_structure.chaos_fail_rate": 0.20,
}

# 同步缓存：由 async store 在读取前 populate；测试可直接写入
_cache: dict[str, float | int] = {}


def threshold_config(key: str, default: float | int | None = None) -> float | int | None:
    """读阈值：缓存命中 → 缓存；否则默认值 / ``default``。

    :param key: 阈值键名（如 ``verify.confirmed_min``）。
    :param default: 键名既不在缓存也不在默认值时的兜底。
    :returns: 阈值或 ``default``。
    """
    if key in _cache:
        return _cache[key]
    if key in _DEFAULTS:
        return _DEFAULTS[key]
    return default


def upsert_threshold_config(key: str, value: float | int) -> None:
    """写入阈值缓存（供测试与同步入口）；生产以语义记忆为准。"""
    _cache[key] = value


def reset_threshold_config() -> None:
    """测试隔离：清空缓存。"""
    _cache.clear()
