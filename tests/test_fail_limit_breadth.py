"""装配层：``seal_stats`` 的结果必须真的写进 ``breadth`` 并流进规则引擎。

与 ``tests/test_seal_stats.py`` 分工不同——那个文件测的是**纯函数口径**
（``classify_seal`` / ``summarize`` 怎么算）；本文件测的是**装配是否正确**：
``_build_snapshot`` 有没有把这个值真的放进对外的 ``breadth``，以及
``_snapshot_for_rules`` 有没有把它交给 ``MarketSnapshot.fail_limit``。

这是另一个容易退化的地方：算法对了、但没接线，炸板率照样恒为 0。
"""

from __future__ import annotations

import pytest

from kagent.live.service import LiveMarketService, _snapshot_for_rules


def _row(code: str, name: str, pre: float, close: float, high: float) -> dict:
    return {
        "code": code, "name": name, "pre_close": pre, "close": close,
        "open": pre, "high": high, "low": pre * 0.98, "amount": 1e8,
        "vol": 1e6, "turnover": 1.0, "vol_ratio": 1.0,
        "main_net_amount": 0.0, "total_market_cap_ab": 1e10,
    }


def _members() -> list[dict]:
    """>1000 行的全A横截面（满足 ``_build_snapshot`` 的 validate 门槛）。

    主板涨停幅 10%，pre=10.0 → 涨停价 11.0。
    """
    rows: list[dict] = []
    for i in range(20):                      # 封住涨停 → 60xxxx
        rows.append(_row(f"6000{i:02d}", f"封板{i}", 10.0, 11.0, 11.0))
    for i in range(10):                      # 触板未封 → 610xxx
        rows.append(_row(f"6100{i:02d}", f"炸板{i}", 10.0, 10.5, 11.0))
    for i in range(10):                      # 大涨但没触板 → 620xxx
        rows.append(_row(f"6200{i:02d}", f"大涨{i}", 10.0, 10.7, 10.8))
    # 凑数票必须用**不会与上面撞号**的号段。
    # 旧写法 ``f"6{i:05d}"`` 会生成 600000~601099，正好覆盖掉 6000xx/6001xx/6002xx，
    # 于是断言「在跑」但数据已被静默替换——测试通过得毫无意义。
    for i in range(1100):                    # 凑数 → 6900xx~6910xx
        rows.append(_row(f"69{i:04d}", f"普通{i}", 10.0, 10.05, 10.1))
    codes = [r["code"] for r in rows]
    assert len(set(codes)) == len(codes), "测试数据的代码撞号了，断言会失去意义"
    return rows


class _Stub:
    class CATEGORY:
        A = "A"

    def __init__(self, members: list[dict]) -> None:
        self._members = members

    def stock_board_members(self, _cat):
        return self._members

    def __getattr__(self, _name):
        return lambda *a, **k: []


@pytest.fixture(scope="module")
def breadth(tmp_path_factory) -> dict:
    """构建一次快照（module 级缓存）。

    指数/板块等接口在 stub 下返回空，``_retry`` 每次退避约 4s，整体构建较慢，
    所以只建一次并共享。
    """
    svc = LiveMarketService(ttl_s=0, cache_dir=tmp_path_factory.mktemp("snap"))
    svc.client = lambda: _Stub(_members())  # type: ignore[method-assign]
    return svc._build_snapshot()["breadth"]


def test_breadth_writes_fail_limit_from_seal_stats(breadth):
    """封住 20、炸板 10 → breadth 必须写出 fail_limit=10。"""
    assert breadth["limit_up"] == 20
    assert breadth["fail_limit"] == 10


def test_untouched_big_gain_not_counted_as_fail(breadth):
    """涨到 10.7 但最高价只到 10.8（未触板）→ 不计入炸板。"""
    assert breadth["fail_limit"] == 10, "未触板的大涨票被误算成炸板"


def test_fail_rate_present_and_consistent(breadth):
    """炸板率字段存在，且与 fail/(sealed+failed) 同口径。"""
    assert breadth["fail_rate"] == pytest.approx(10 / 30, abs=1e-4)
    assert breadth["fail_limit_ratio"] == pytest.approx(breadth["fail_rate"], abs=1e-9)


def test_breadth_feeds_rule_engine_snapshot(breadth):
    """端到端：breadth.fail_limit 必须真的流进 MarketSnapshot。"""
    ms = _snapshot_for_rules(breadth, "混沌")
    assert ms.fail_limit == 10, "fail_limit 没有流进 MarketSnapshot"
    assert ms.total_count > 0
    _denom = ms.limit_up + ms.fail_limit
    assert (_denom and ms.fail_limit / _denom) == pytest.approx(10 / 30, abs=1e-4)
