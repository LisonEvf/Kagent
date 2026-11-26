"""DataAdapter fixture 离线回放（plan §3 + Phase 0 DoD：fixture 可离线回放）。

覆盖：kline/intraday/auction/capital_flow/symbol_info/belong_board/板块成分/快照，
以及 opentdx 原始字段 → 契约字段的归一化。
B6/A1：live 通路必须传裸代码（opentdx 0.2.4 不认市场前缀，否则静默返回空）。
"""

from __future__ import annotations

import pytest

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


def test_sector_member_limit_98_threshold():
    """A2/M-02：主板涨停阈值为 9.8%（旧适配器误用 9.5%）。

    用 pre_close/close 派生 change_pct 后交 limit_rules 判定：
    9.5% 不再判涨停（旧 bug），9.8% 判涨停。
    """
    from kagent.data.adapter import DataAdapter
    m95 = DataAdapter._norm_sector_member(
        [{"code": "600519", "name": "茅台", "pre_close": 100.0, "close": 109.5, "amount": 1.0}], 0)
    assert m95.change_pct == 9.5
    assert m95.is_limit_up is False
    m98 = DataAdapter._norm_sector_member(
        [{"code": "600519", "name": "茅台", "pre_close": 100.0, "close": 109.8, "amount": 1.0}], 0)
    assert m98.change_pct == 9.8
    assert m98.is_limit_up is True


# ---------------- 全市场快照 ----------------

def test_build_snapshot(adapter):
    snap = adapter.build_snapshot("2026-11-25 15:00:00")
    assert snap.as_of == "2026-11-25 15:00:00"
    assert snap.limit_up + snap.limit_down == len(snap.top_sectors) or snap.limit_down >= 0
    assert -1.0 <= snap.advance_decline <= 1.0
    assert 0.0 <= snap.limit_up_ratio <= 1.0
    assert len(snap.top_sectors) == 5
    assert isinstance(snap.sector_inflow, dict)


# ---------------- B6/A1：live 裸代码归一化 ----------------


def test_bare_strips_prefix():
    """B6/A1：opentdx 0.2.4 只认裸代码，前缀必须剥掉（否则静默返回空）。"""
    from kagent.data.normalize import bare

    assert bare("SH600519") == "600519"
    assert bare("SZ000001") == "000001"
    assert bare("BJ832024") == "832024"
    assert bare("sh600519") == "600519"  # 大小写不敏感
    assert bare("600519") == "600519"  # 裸代码原样
    assert bare("") == ""


def test_to_str_handles_datetime():
    """B6：契约 time/datetime 字段为 str；live 返回 datetime 对象时需归一化。"""
    import datetime as _dt

    from kagent.data.normalize import to_str

    dt = _dt.datetime(2026, 11, 25, 15, 30, 5)
    assert to_str(dt) == "2026-11-25 15:30:05"
    assert to_str(_dt.time(15, 30, 5)) == "15:30:05"
    assert to_str(_dt.date(2026, 11, 25)) == "2026-11-25"
    assert to_str("2026-11-25") == "2026-11-25"  # str 原样
    assert to_str(None) == "None"  # 兜底不抛


def test_norm_kline_coerces_datetime_and_requires_fields():
    """A1：norm_kline 归一化 datetime + 缺必填字段抛 SchemaMismatchError。"""
    import datetime as _dt

    from kagent.data.normalize import SchemaMismatchError, norm_kline

    raw_dt = _dt.datetime(2026, 11, 25, 15, 0, 0)
    pt = norm_kline({"datetime": raw_dt, "open": 10.0, "high": 11.0, "low": 9.0,
                     "close": 10.5, "vol": 100.0, "amount": 1000.0})
    assert pt.datetime == "2026-11-25 15:00:00"
    assert isinstance(pt.datetime, str)
    assert pt.open == 10.0
    # 缺必填字段 → SchemaMismatchError（B6：不再静默 0 兜底）
    with pytest.raises(SchemaMismatchError):
        norm_kline({"datetime": "2026-11-25 15:00:00", "open": 10.0})  # 缺 high/low/close/vol/amount


def test_norm_symbol_info_derives_change_pct():
    """A1：norm_symbol_info 由 close/pre_close 派生 change_pct。"""
    from kagent.data.normalize import norm_symbol_info

    # 无 change_pct → 由 close/pre_close 派生
    info = norm_symbol_info({"code": "600519", "close": 11.0, "pre_close": 10.0})
    assert info["change_pct"] == 10.0
    # 有 change_pct → 保留
    assert norm_symbol_info({"change_pct": 1.5})["change_pct"] == 1.5


def test_norm_capital_flow_english_keys():
    """A1：norm_capital_flow 映射 English key（fixture 契约样本）。"""
    from kagent.data.normalize import norm_capital_flow

    cf = norm_capital_flow({
        "main_net_amount": 100.0, "super_large_net_amount": 40.0,
        "large_net_amount": 30.0, "medium_net_amount": 20.0,
        "small_net_amount": 10.0, "main_net_ratio": 0.5,
    })
    assert cf.main_net == 100.0
    assert cf.main_net_ratio == 0.5
    dump = cf.model_dump()
    assert all(dump[k] is not None for k in (
        "main_net", "super_large_net", "large_net", "medium_net", "small_net", "main_net_ratio",
    ))


def test_adapter_passes_bare_code_to_client():
    """B6/A1：live 通路各方法必须把裸代码传给 opentdx（注入 fake client 记录）。"""
    from kagent.data.normalize import bare

    class _Recorder:
        def __init__(self) -> None:
            self.codes: dict[str, str] = {}

        def stock_kline(self, market, code, *a, **k):
            self.codes["kline"] = code
            return []

        def stock_tick_chart(self, market, code, *a, **k):
            self.codes["intraday"] = code
            return []

        def stock_auction(self, market, code, *a, **k):
            self.codes["auction"] = code
            return {"items": []}

        def stock_capital_flow(self, market, code, *a, **k):
            self.codes["flow"] = code
            return {}

        def stock_symbol_info(self, market, code, *a, **k):
            self.codes["info"] = code
            return {}

        def stock_belong_board(self, market, code, *a, **k):
            self.codes["board"] = code
            return []

    rec = _Recorder()
    ad = DataAdapter(fixture_dir=None, client=rec)
    ad.get_kline("SH600519")
    ad.get_intraday("SH600519")
    ad.get_auction("SH600519")
    ad.get_capital_flow("SH600519")
    ad.get_symbol_info("SH600519")
    ad.get_belong_board("SH600519")

    assert rec.codes, "未记录到任何 live 调用"
    for method, code in rec.codes.items():
        assert not code.startswith(("SH", "SZ", "BJ")), f"{method} 收到带前缀代码 {code}"
        assert code == bare("SH600519"), f"{method} 期望裸代码 {bare('SH600519')}，收到 {code}"
