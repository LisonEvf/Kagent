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
