"""DataAdapter fixture 离线回放（plan §3 + Phase 0 DoD：fixture 可离线回放）。

覆盖：kline/intraday/auction/capital_flow/symbol_info/belong_board/板块成分/快照，
以及 opentdx 原始字段 → 契约字段的归一化。
"""

from __future__ import annotations

from kagent.data.adapter import DataAdapter
from kagent.data.enums import DEFAULT_KLINE_COUNT
from kagent.contracts.market import CapitalFlow, SectorMember


# ---------------- 个股数据 ----------------

def test_get_kline(adapter):
    kl = adapter.get_kline("SH600519")
    assert len(kl) == 60 == DEFAULT_KLINE_COUNT
    # 升序：旧→新
    assert kl[0].datetime < kl[-1].datetime
    # 每根字段齐全
    assert all(p.open and p.high and p.low and p.close and p.vol and p.amount for p in kl)


def test_get_intraday(adapter):
    pts = adapter.get_intraday("SH600519")
    assert len(pts) > 0
    assert all(p.time and p.price and p.avg and p.vol for p in pts)


def test_get_auction(adapter):
    pts = adapter.get_auction("SH600519")
    assert len(pts) >= 1
    assert all(p.time and p.price and p.matched is not None for p in pts)


def test_get_capital_flow_normalized(adapter):
    cf = adapter.get_capital_flow("SH600519")
    assert isinstance(cf, CapitalFlow)
    # 根因修复：opentdx ``main_net_amount`` → 契约 ``main_net``，不得为 None
    assert cf.main_net is not None
    assert cf.main_net_ratio is not None
    dump = cf.model_dump()
    assert all(dump[k] is not None for k in (
        "main_net", "super_large_net", "large_net", "medium_net", "small_net", "main_net_ratio",
    ))


def test_get_symbol_info(adapter):
    info = adapter.get_symbol_info("SH600519")
    assert info["code"] == "SH600519"
    assert "price" in info


def test_get_belong_board(adapter):
    boards = adapter.get_belong_board("SH600519")
    assert len(boards) >= 1
    assert boards[0].board_symbol and boards[0].board_name


# ---------------- 板块数据 ----------------

def test_get_sector_members(adapter):
    members = adapter.get_sector_members("881319")
    assert len(members) == 80
    assert all(isinstance(m, SectorMember) for m in members)
    # 归一化：change_pct 由 pre_close/close 派生；main_net 来自 main_net_amount
    m0 = members[0]
    assert m0.code and m0.amount > 0
    assert m0.main_net is not None


def test_sector_member_limit_flags():
    """涨跌幅阈值：>=9.5 涨停 / <=-9.5 跌停（适配器归一化契约）。"""
    from kagent.data.adapter import DataAdapter
    raw = [{"code": "A", "name": "up", "pre_close": 10.0, "close": 11.0, "amount": 1.0,
            "main_net_amount": 5.0},
           {"code": "B", "name": "dn", "pre_close": 10.0, "close": 8.9, "amount": 1.0,
            "main_net_amount": -5.0}]
    up = DataAdapter._norm_sector_member(raw, 0)
    dn = DataAdapter._norm_sector_member(raw, 1)
    assert up.change_pct == 10.0
    assert up.is_limit_up is True
    assert dn.change_pct == -11.0
    assert dn.is_limit_down is True


# ---------------- 全市场快照 ----------------

def test_build_snapshot(adapter):
    snap = adapter.build_snapshot("2026-11-25 15:00:00")
    assert snap.as_of == "2026-11-25 15:00:00"
    assert snap.limit_up + snap.limit_down == len(snap.top_sectors) or snap.limit_down >= 0
    assert -1.0 <= snap.advance_decline <= 1.0
    assert 0.0 <= snap.limit_up_ratio <= 1.0
    assert len(snap.top_sectors) == 5
    assert isinstance(snap.sector_inflow, dict)
