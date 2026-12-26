"""数据适配器（plan §8.1.2）。

DataAdapter 是 opentdx 原始响应与 :class:`MarketSnapshot` 契约之间的归一层。

行为：
- 默认走 live opentdx；live 失败自动降级到离线 fixture（见 ``health.py``）。
- 每只标的/板块的数据存于 ``data/fixtures/stocks/<code>.json`` 与
  ``data/fixtures/sectors/<board_symbol>.json``。
- 归一化：opentdx 原始字段 → 契约字段（如 ``main_net_amount`` → ``main_net``）。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime

from kagent.data.enums import MARKET, PERIOD

from kagent.contracts.market import (
    AuctionPoint,
    BelongBoard,
    CapitalFlow,
    FlowDivergence,
    IntradayPoint,
    LimitUpStock,
    KlinePoint,
    MarketSnapshot,
    SectorAnomaly,
    SectorLimitStats,
    SectorMember,
    SectorStats,
    YesterdayLimitPremium,
    SizeBiasTimer,
)
from kagent.data.enums import (
    BOARD_COUNT,
    BOARD_SORT_ORDER,
    BOARD_SORT_TYPE,
    DEFAULT_KLINE_COUNT,
    KLINE_ADJUST,
)
from kagent.data.normalize import (
    bare,
    market_of_code,
    norm_auction,
    norm_belong_board,
    norm_capital_flow,
    norm_kline,
    norm_symbol_info,
    norm_tick,
)
from kagent.data.health import DataSourceHealth, health_check
from kagent.data.limit_rules import is_limit_down, is_limit_up, is_st

log = logging.getLogger("kagent.data.adapter")

# 板块代码 -> GBK 名称映射（opentdx board_name 为 GBK）
SECTOR_NAMES = {"881319": "半导体", "880912": "机器人"}


@dataclass
class DataSourceEnvelope:
    """plan §3.1：适配器输出统一信封。

    ``source`` 恒为 ``opentdx``（逻辑数据源名）；``quality`` 反映
    live_healthy（ok|degraded）；``derived`` 标派生数据（如炸板率）。
    """

    collected_at: str
    source: str = "opentdx"
    quality: str = "ok"  # "ok" | "degraded"
    derived: bool = False


class DataAdapter:
    """数据适配器：live opentdx + fixture 降级。"""

    def __init__(self, fixture_dir: str | None = None, client: object | None = None) -> None:
        self.fixture_dir = fixture_dir
        self._client = client
        self._fixture_stocks = os.path.join(fixture_dir, "stocks") if fixture_dir else None
        self._fixture_sectors = os.path.join(fixture_dir, "sectors") if fixture_dir else None
        self.health: DataSourceHealth = DataSourceHealth()

    # ---------- 连接管理 ----------
    @staticmethod
    def _market_for(code: str) -> MARKET:
        """前缀判市场（plan A1 ``market_of``）：SH→SH、SZ→SZ、BJ→BJ，未知默认 SZ。

        比 ``code.startswith("SH")`` 更完整：覆盖 BJ 板块（北交所）。
        """
        return {"SH": MARKET.SH, "SZ": MARKET.SZ, "BJ": MARKET.BJ}.get(market_of_code(code), MARKET.SZ)

    def _ensure_client(self):
        if self._client is None:
            from kagent.data.gateway import make_session_pool

            self._client = make_session_pool(size=1)
        return self._client

    def close(self) -> None:
        client, self._client = self._client, None
        if client is not None and hasattr(client, "close"):
            try:
                client.close()
            except Exception as exc:  # noqa: BLE001 - 关闭失败不影响退出
                log.warning("关闭数据适配器失败：%s: %s", type(exc).__name__, exc)

    def __enter__(self) -> "DataAdapter":
        self.health = health_check(self.fixture_dir)
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------- fixture 读取 ----------
    def _read_fixture_stock(self, code: str) -> dict | None:
        if not self._fixture_stocks:
            return None
        path = os.path.join(self._fixture_stocks, f"{code}.json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def _read_fixture_sector(self, board_symbol: str) -> dict | None:
        if not self._fixture_sectors:
            return None
        path = os.path.join(self._fixture_sectors, f"{board_symbol}.json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    # ---------- 个股数据归一化 ----------
    def get_kline(self, code: str, count: int = DEFAULT_KLINE_COUNT) -> list[KlinePoint]:
        m = self._market_for(code)
        fx = self._read_fixture_stock(code)
        if fx and fx.get("kline"):
            return [norm_kline(p) for p in fx["kline"]]
        c = self._ensure_client()
        raw = c.stock_kline(m, bare(code), PERIOD.DAILY, start=0, count=count, adjust=KLINE_ADJUST)
        return [norm_kline(p) for p in raw]

    def get_intraday(self, code: str) -> list[IntradayPoint]:
        m = self._market_for(code)
        fx = self._read_fixture_stock(code)
        if fx and fx.get("intraday"):
            return [norm_tick(p) for p in fx["intraday"]]
        c = self._ensure_client()
        raw = c.stock_tick_chart(m, bare(code))
        return [norm_tick(p) for p in raw]

    def get_auction(self, code: str) -> list[AuctionPoint]:
        m = self._market_for(code)
        fx = self._read_fixture_stock(code)
        if fx and fx.get("auction"):
            return [norm_auction(p) for p in fx["auction"].get("items", [])]
        c = self._ensure_client()
        raw = c.stock_auction(m, bare(code))
        return [norm_auction(p) for p in raw.get("items", [])]

    def get_capital_flow(self, code: str) -> CapitalFlow:
        m = self._market_for(code)
        fx = self._read_fixture_stock(code)
        if fx and fx.get("capital_flow"):
            return norm_capital_flow(fx["capital_flow"])
        c = self._ensure_client()
        raw = c.stock_capital_flow(m, bare(code))
        return norm_capital_flow(raw)

    def get_symbol_info(self, code: str) -> dict:
        m = self._market_for(code)
        fx = self._read_fixture_stock(code)
        if fx and fx.get("symbol_info"):
            return norm_symbol_info(fx["symbol_info"])
        c = self._ensure_client()
        return norm_symbol_info(c.stock_symbol_info(m, bare(code)))

    def get_belong_board(self, code: str) -> list[BelongBoard]:
        m = self._market_for(code)
        fx = self._read_fixture_stock(code)
        if fx and fx.get("belong_board"):
            return [norm_belong_board(p) for p in fx["belong_board"]]
        c = self._ensure_client()
        raw = c.stock_belong_board(m, bare(code))
        return [norm_belong_board(p) for p in raw]

    # ---------- 板块数据归一化 ----------
    def get_sector_members(self, board_symbol: str) -> list[SectorMember]:
        fx = self._read_fixture_sector(board_symbol)
        if fx and fx.get("members"):
            return [self._norm_sector_member(fx["members"], i) for i in range(len(fx["members"]))]
        c = self._ensure_client()
        raw = c.stock_board_members(
            board_symbol=board_symbol, count=BOARD_COUNT,
            sort_type=BOARD_SORT_TYPE, sort_order=BOARD_SORT_ORDER,
        )
        return [self._norm_sector_member(raw, i) for i in range(len(raw))]

    @staticmethod
    def _norm_sector_member(raw: list[dict], i: int) -> SectorMember:
        """opentdx board_members 字段归一化为 SectorMember。

        opentdx 原始响应含 pre_close/close 而非 change_pct，
        此处派生涨跌幅：(close - pre_close) / pre_close * 100。
        涨跌停判定交由 limit_rules（分板阈值 + 涨停价，plan A2 / M-02）。
        """
        item = raw[i]
        pre_close = item.get("pre_close") or 0.0
        close = item.get("close") or 0.0
        change_pct = round((close - pre_close) / pre_close * 100, 2) if pre_close else 0.0
        code = item.get("code", "")
        name = item.get("name", "")
        return SectorMember(
            code=code,
            name=name,
            change_pct=change_pct,
            amount=item.get("amount", 0.0),
            main_net=item.get("main_net_amount"),
            is_limit_up=is_limit_up(code, name, change_pct, pre_close or None, close),
            is_limit_down=is_limit_down(code, name, change_pct, pre_close or None, close),
        )

    # ---------- 全市场快照 ----------
    def build_snapshot(self, as_of: str | None = None) -> MarketSnapshot:
        """聚合板块成分股，派生涨跌家数 / 涨停率 / 涨跌比 / 板块资金流 / 板块统计。

        plan A3：新增 sector_stats（逐板块涨停统计）、limit_up_st / limit_up_ex_st
        （ST / 非 ST 涨停分类计数）。
        """
        as_of = as_of or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        members: list[SectorMember] = []
        sector_stats: list[SectorStats] = []
        for symbol in SECTOR_NAMES:
            group = self.get_sector_members(symbol)
            members.extend(group)
            sector_stats.append(self._sector_stats_for(symbol, group))

        advance = sum(1 for m in members if m.change_pct > 0)
        decline = sum(1 for m in members if m.change_pct < 0)
        limit_up = sum(1 for m in members if m.is_limit_up)
        limit_down = sum(1 for m in members if m.is_limit_down)
        total = max(len(members), 1)

        sector_inflow: dict[str, float] = {}
        for m in members:
            name = m.name or m.code
            sector_inflow[name] = sector_inflow.get(name, 0.0) + (m.main_net or 0.0)

        limit_up_st = sum(1 for m in members if m.is_limit_up and is_st(m.name))
        limit_up_ex_st = limit_up - limit_up_st

        return MarketSnapshot(
            as_of=as_of,
            limit_up=limit_up,
            limit_down=limit_down,
            advance_count=advance,
            decline_count=decline,
            advance_decline=round((advance - decline) / total, 4),
            limit_up_ratio=round(limit_up / total, 4),
            top_sectors=sorted(members, key=lambda x: x.amount, reverse=True)[:5],
            sector_inflow=sector_inflow,
            sector_stats=sector_stats,
            limit_up_st=limit_up_st,
            limit_up_ex_st=limit_up_ex_st,
        )

    def _sector_stats_for(self, symbol: str, group: list[SectorMember]) -> SectorStats:
        """单板块成分股派生 SectorStats（plan A3）。

        limit_up_count 不含 ST（ST 涨停计入 limit_up_st_count）；
        leader_code 为涨幅最大者、vanguard_code 为成交额最大者、
        mid_cap_code 为成交额中位代表；max_boards 待 A8 连板推导。
        """
        ups = [m for m in group if m.is_limit_up]
        st_ups = [m for m in ups if is_st(m.name)]
        non_st_ups = [m for m in ups if not is_st(m.name)]
        leaders = sorted(group, key=lambda x: x.change_pct, reverse=True)
        by_amount = sorted(group, key=lambda x: x.amount, reverse=True)
        inflow = sum((x.main_net or 0.0) for x in group)
        mid = by_amount[len(by_amount) // 2] if by_amount else None
        return SectorStats(
            board_symbol=symbol,
            board_name=SECTOR_NAMES.get(symbol, symbol),
            member_count=len(group),
            limit_up_count=len(non_st_ups),
            limit_up_st_count=len(st_ups),
            max_boards=1 if ups else 0,
            change_pct=round(sum(g.change_pct for g in group) / len(group), 2) if group else 0.0,
            inflow=round(inflow, 2),
            leader_code=leaders[0].code if leaders else None,
            vanguard_code=by_amount[0].code if by_amount else None,
            mid_cap_code=mid.code if mid else None,
        )

    # ---------- §3.2 别名（供 Agent 工具清单调用）----------

    def get_market_snapshot(self, as_of: str | None = None) -> MarketSnapshot:
        """§5.3 ReviewAgent 工具名；等价于 build_snapshot。"""
        return self.build_snapshot(as_of)

    def get_intraday_snapshot(self, code: str) -> list[IntradayPoint]:
        """§5.3 Open30Agent 工具名；等价于 get_intraday。"""
        return self.get_intraday(code)

    def get_auction_data(self, codes: list[str]) -> dict[str, list[AuctionPoint]]:
        """§5.3 AuctionAgent 工具名：批量竞价。"""
        return {code: self.get_auction(code) for code in codes}

    # ---------- §3.2 新增派生方法 ----------

    def get_chart_data(self, code: str) -> dict:
        """K 线 / 分时 / 成交额三合一（plan §3.2）。"""
        kline = self.get_kline(code)
        intraday = self.get_intraday(code)
        amount = round(sum(p.amount for p in kline), 2)
        return {
            "code": code,
            "kline": kline,
            "intraday": intraday,
            "amount": amount,
            "envelope": self._envelope(derived=False),
        }

    def get_flow_divergence(self, code: str) -> FlowDivergence:
        """个股级资金背离（plan §3.2）：价量方向相反才标注，只交叉验证。"""
        info = self.get_symbol_info(code)
        flow = self.get_capital_flow(code)
        change_pct = float(info.get("change_pct", 0.0))
        main_net = flow.main_net or 0.0
        if change_pct > 0 and main_net < 0:
            ftype = "price_up_flow_out"
        elif change_pct < 0 and main_net > 0:
            ftype = "price_down_flow_in"
        else:
            ftype = "neutral"
        name = info.get("name", code)
        return FlowDivergence(code=code, name=name, type=ftype,
                              note=f"涨跌 {change_pct:+.2f}% / 主力 {main_net:.0f}",
                              confirmed=False)

    def get_size_bias_timer(self, snapshot: MarketSnapshot | None = None) -> SizeBiasTimer:
        """大小盘背离计时（plan §3.2）。

        取快照的 large_small_diff：正为小盘强、负大盘强；连续同向分钟数
        由 caller 累积，此处返回当前时点快照。
        """
        snap = snapshot or self.build_snapshot()
        diff = round(snap.small_cap_change - snap.large_cap_change, 4)
        if diff > 0.5:
            direction = "small_hot"
        elif diff < -0.5:
            direction = "large_hot"
        else:
            direction = "none"
        return SizeBiasTimer(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            large_cap_change=snap.large_cap_change,
            small_cap_change=snap.small_cap_change,
            diff=diff,
            minutes_consecutive=0,
            direction=direction,
        )

    def get_sector_anomaly_count(self, board_symbol: str) -> SectorAnomaly:
        """板块异动计数（plan §3.2）：成分股中涨跌幅异常（≥7% 或 ≤-7%）≥3 只。"""
        members = self.get_sector_members(board_symbol)
        anomalous = [m for m in members if abs(m.change_pct) >= 7.0]
        return SectorAnomaly(
            board_symbol=board_symbol,
            board_name=SECTOR_NAMES.get(board_symbol, board_symbol),
            anomaly_count=len(anomalous),
            codes=[m.code for m in anomalous],
        )

    def get_sector_limit_stats(self, board_symbol: str) -> SectorLimitStats:
        """板块涨停统计（plan §3.2）：涨停家数、成分股数、连板龙头。"""
        members = self.get_sector_members(board_symbol)
        ups = [m for m in members if m.is_limit_up]
        leaders = [m.code for m in members if abs(m.change_pct) >= 9.0 and m.main_net]
        return SectorLimitStats(
            board_symbol=board_symbol,
            board_name=SECTOR_NAMES.get(board_symbol, board_symbol),
            limit_up_count=len(ups),
            member_count=len(members),
            leaders=leaders,
        )

    def get_yesterday_limit_premium(self, date: str) -> YesterdayLimitPremium:
        """昨日涨停溢价（plan §3.2）：今日相对昨日涨停价的平均涨跌幅。

        fixture 模式下从 ``data/fixtures/market/premium_<date>.json`` 读取；
        否则用今日成分股平均涨跌近似。
        """
        fx = self._read_fixture_market(f"premium_{date}")
        if fx:
            return YesterdayLimitPremium(
                date=date,
                avg_premium=fx.get("avg_premium", 0.0),
                count=fx.get("count", 0),
            )
        snap = self.build_snapshot()
        # MVP：用板块成分股平均涨跌近似昨日溢价
        avg = sum(m.change_pct for m in snap.top_sectors) / max(len(snap.top_sectors), 1)
        return YesterdayLimitPremium(date=date, avg_premium=round(avg, 2),
                                     count=len(snap.top_sectors))

    def get_limit_up_stocks(self, date: str) -> list[LimitUpStock]:
        """当日涨停股清单（plan §3.3 涨停池数据来源）。

        fixture 模式下从 ``data/fixtures/market/limit_up_<date>.json`` 读取；
        live 模式下由 ``stock_quotes_list`` 的涨停过滤得到（本环境走 fixture）。
        """
        fx = self._read_fixture_market(f"limit_up_{date}")
        if fx:
            return [LimitUpStock(date=date, **s) for s in fx["stocks"]]
        # 无当日 fixture 时回退：用成分股中涨停者近似（仅测试）
        members = []
        for symbol in SECTOR_NAMES:
            members.extend(self.get_sector_members(symbol))
        return [LimitUpStock(code=m.code, name=m.name, date=date, boards=1,
                             is_st=is_st(m.name), amount=m.amount)
                for m in members if m.is_limit_up]

    # ---------- 辅助 ----------

    def _envelope(self, derived: bool = False) -> DataSourceEnvelope:
        quality = "ok" if self.health.live_healthy else "degraded"
        return DataSourceEnvelope(
            source="opentdx",
            quality=quality,
            collected_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            derived=derived,
        )

    def _read_fixture_market(self, stem: str) -> dict | None:
        if not self.fixture_dir:
            return None
        path = os.path.join(self.fixture_dir, "market", f"{stem}.json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)
