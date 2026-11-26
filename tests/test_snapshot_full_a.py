"""A3：全 A 快照 — 板块级统计（sector_stats / limit_up_st / limit_up_ex_st）。

注入 fake client 返回 golden 成分股样本，断言板块统计计数精确。
（live 全 A 通路 stock_board_members(CATEGORY.A) 本环境不可用，走合成样本。）
"""

from __future__ import annotations

from kagent.data.adapter import DataAdapter


class _FakeClient:
    """只实现 stock_board_members 的假客户端：按板块代码返回合成成分股。"""

    def __init__(self, members_by_symbol: dict[str, list[dict]]) -> None:
        self._members_by_symbol = members_by_symbol

    def stock_board_members(self, board_symbol: str, count: int, sort_type: str, sort_order: str) -> list[dict]:
        return self._members_by_symbol.get(board_symbol, [])


def _main_up(i: int, close: float = 11.0) -> dict:
    """主板涨停（pre_close=10, close=11.0 → 涨停价 10.98）非 ST 成分股。

    close 可覆盖以制造明确领涨（涨幅最大）者。
    """
    return {"code": f"60061{i}", "name": f"半导体{i}", "pre_close": 10.0,
            "close": close, "amount": 100.0 + i, "main_net_amount": 10.0}


def _main_down(i: int) -> dict:
    """主板未涨停（close=10.2）成分股。"""
    return {"code": f"60062{i}", "name": f"半导体{i}", "pre_close": 10.0,
            "close": 10.2, "amount": 50.0 + i, "main_net_amount": -5.0}


def _st_up() -> dict:
    """ST 涨停（name 含 ST，pre_close=10, close=10.48 → ST 涨停价 10.48）。"""
    return {"code": "000002", "name": "ST测试", "pre_close": 10.0,
            "close": 10.48, "amount": 30.0, "main_net_amount": 3.0}


def test_sector_stats_limit_up_counts():
    """单板块 9 家非 ST 涨停 + 1 家未涨停 → limit_up_count==9、limit_up_st_count==0。"""
    members = [_main_up(i) for i in range(8)] + [_main_up(8, close=11.5)] + [_main_down(0)]
    da = DataAdapter(fixture_dir=None, client=_FakeClient({"881319": members}))
    snap = da.build_snapshot("2026-11-25 15:00:00")

    # sector_stats 一板块一条（881319 有数据，880912 为空）
    assert len(snap.sector_stats) == 2
    st = next(s for s in snap.sector_stats if s.board_symbol == "881319")
    assert st.member_count == 10
    assert st.limit_up_count == 9
    assert st.limit_up_st_count == 0
    # 非 ST 涨停数 = snapshot 级 limit_up_ex_st
    assert snap.limit_up_ex_st == 9
    assert snap.limit_up_st == 0
    # 领涨股为涨幅最大者（600618 close=11.5）
    assert st.leader_code == "600618"


def test_sector_stats_st_limit_up_separated():
    """ST 涨停单独计数：limit_up_st_count 计入、limit_up_count 不含 ST。"""
    members = [_main_up(i) for i in range(8)] + [_st_up()]
    da = DataAdapter(fixture_dir=None, client=_FakeClient({"881319": members}))
    snap = da.build_snapshot("2026-11-25 15:00:00")

    st = next(s for s in snap.sector_stats if s.board_symbol == "881319")
    assert st.limit_up_count == 8          # 非 ST 涨停
    assert st.limit_up_st_count == 1       # ST 涨停单计
    assert snap.limit_up_st == 1
    assert snap.limit_up_ex_st == 8


def test_sector_stats_leader_and_inflow():
    """leader_code 为涨幅最大者；inflow 为成分股 main_net 之和。"""
    members = [_main_up(i) for i in range(2)] + [_main_up(2, close=11.5)]
    da = DataAdapter(fixture_dir=None, client=_FakeClient({"881319": members}))
    snap = da.build_snapshot("2026-11-25 15:00:00")

    st = snap.sector_stats[0]
    assert st.leader_code == "600612"      # 领涨：涨幅最大（close=11.5）
    assert st.inflow == 30.0               # 3 * 10.0
    assert st.member_count == 3


def test_review_top_sector_limit_up_reads_sector_stats():
    """A3：review._top_sector_limit_up 读 snapshot.sector_stats（旧 top_sectors 兜底已删）。"""
    from kagent.agents.review import ReviewAgent
    from kagent.contracts.market import MarketSnapshot, SectorStats

    snap = MarketSnapshot(
        as_of="2026-11-25 15:00:00",
        sector_stats=[
            SectorStats(board_symbol="881319", board_name="半导体", member_count=10,
                        limit_up_count=9, limit_up_st_count=0),
            SectorStats(board_symbol="880912", board_name="机器人", member_count=5,
                        limit_up_count=2, limit_up_st_count=0),
        ],
    )
    assert ReviewAgent._top_sector_limit_up(snap) == 9
