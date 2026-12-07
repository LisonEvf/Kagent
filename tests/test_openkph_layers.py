"""openkph 三层资金数据测试。

**全部离线**：不打网络，用 ``FakeClient`` 注入。

覆盖三块：
1. 大单净额四种经典模式的分类（deep-order-analysis Layer2 的核心判据）；
2. 三层数据缺失/异常时的降级（主链路绝不能因此失败）；
3. 接入事实表后，"数据缺口"警告消失、铁律正确生效。
"""

from __future__ import annotations

import pytest

from kagent.live import openkph_source
from kagent.live.openkph_source import (
    BsPoint,
    DadanPoint,
    FlowLayers,
    WeituoItem,
    classify_dadan,
    fetch_flow_layers,
)


# ---------------------------------------------------------------- 大单净额模式


def test_pure_inflow():
    """全程净流入，一次没回头 → 最强。"""
    pts = [DadanPoint("09:30", 1_000_000), DadanPoint("10:00", 5_000_000),
           DadanPoint("14:00", 12_000_000)]
    mode, now, peak, trough = classify_dadan(pts)
    assert mode == "pure_inflow"
    assert now == 12_000_000 and trough == 1_000_000


def test_pure_outflow():
    """全程净流出 → 最弱。"""
    pts = [DadanPoint("09:30", -1_000_000), DadanPoint("14:00", -9_000_000)]
    mode, now, _, trough = classify_dadan(pts)
    assert mode == "pure_outflow"
    assert now < 0 and trough < 0


def test_reversal_from_inflow_to_outflow():
    """先流入后转负 → 诱多出货（最危险）。

    实测样本：宁德时代 峰值 +9967万 → 谷值 -6929万。
    """
    pts = [DadanPoint("09:31", 2_000_000), DadanPoint("10:30", 99_670_000),
           DadanPoint("13:00", -20_000_000), DadanPoint("14:30", -69_290_000)]
    mode, now, peak, _ = classify_dadan(pts)
    assert mode == "reversal"
    assert now < 0 and peak > 0


def test_refill_from_outflow_to_inflow():
    """先流出后回补 → 反转信号（主力先砸后买）。"""
    pts = [DadanPoint("09:35", -80_000_000), DadanPoint("13:00", -17_000_000),
           DadanPoint("14:50", 140_000_000)]
    mode, now, _, trough = classify_dadan(pts)
    assert mode == "refill"
    assert now > 0 and trough < 0


def test_flat_and_empty():
    assert classify_dadan([])[0] == "unknown"
    assert classify_dadan([DadanPoint("09:30", 0)])[0] == "flat"


# ---------------------------------------------------------------- 拉取与降级


class FakeClient:
    def __init__(self, dadan=None, bs=None, weituo=None, duidao=None, raise_on=None):
        self._dadan = dadan or []
        self._bs = bs or []
        self._weituo = weituo or []
        self._duidao = duidao or []
        self._raise_on = raise_on or set()

    def get_stock_dadan_trend(self, sid):
        if "dadan" in self._raise_on:
            raise RuntimeError("dadan boom")
        return self._dadan

    def get_stock_bsvolume(self, sid):
        if "bs" in self._raise_on:
            raise RuntimeError("bs boom")
        return self._bs

    def get_stock_weituo_detail(self, sid):
        if "weituo" in self._raise_on:
            raise RuntimeError("weituo boom")
        return self._weituo

    def get_stock_duidao(self, sid):
        return ("", self._duidao)


class _Obj:
    """模拟 openkph 的 dataclass 返回对象。"""

    def __init__(self, **kw):
        self.__dict__.update(kw)


@pytest.fixture()
def patch_client(monkeypatch):
    def _apply(client):
        monkeypatch.setattr(openkph_source, "get_client", lambda *a, **k: client)
    return _apply


def test_fetch_layers_ok(patch_client):
    patch_client(FakeClient(
        dadan=[_Obj(time="09:30", amount=1_000_000), _Obj(time="14:00", amount=8_000_000)],
        bs=[_Obj(time="09:30", buy_amount=1000, sell_amount=1200,
                 buy_vol=10, sell_vol=12)],
        weituo=[_Obj(time="13:00", price=10.0, amount=500000.0, direction=1, cancelled=False),
                _Obj(time="13:01", price=10.1, amount=600000.0, direction=2, cancelled=False)],
        duidao=[_Obj(time="13:00", amount=1e8, total=1e8)],
    ))
    f = fetch_flow_layers("600519")
    assert f.available is True
    assert f.mode == "pure_inflow"
    assert len(f.dadan) == 2 and len(f.bs) == 1 and len(f.weituo) == 2
    assert f.buy_sell_ratio == pytest.approx(1000 / 1200, abs=0.01)
    assert f.big_buy == 1 and f.big_sell == 1
    assert f.duidao_total == pytest.approx(1e8)


def test_fetch_layers_unavailable_is_safe(monkeypatch):
    """openkph 不可用时返回 available=False，**绝不抛异常**。"""
    monkeypatch.setattr(openkph_source, "get_client", lambda *a, **k: None)
    monkeypatch.setattr(openkph_source, "available", lambda: (False, "未安装"))
    f = fetch_flow_layers("600519")
    assert f.available is False
    assert "未安装" in f.reason


def test_partial_failure_keeps_other_layers(patch_client):
    """某一层挂掉，其余层照常可用（不能因为 weituo 挂了就整段丢掉）。"""
    patch_client(FakeClient(
        dadan=[_Obj(time="09:30", amount=5_000_000)],
        raise_on={"weituo", "bs"},
    ))
    f = fetch_flow_layers("600519")
    assert f.available is True
    assert f.mode == "pure_inflow"
    assert "weituo_detail" in f.note


def test_all_layers_fail_marks_unavailable(patch_client):
    patch_client(FakeClient(raise_on={"dadan", "bs", "weituo"}))
    f = fetch_flow_layers("600519")
    assert f.available is False
    assert "dadan_trend" in f.reason


def test_bad_code_rejected():
    f = fetch_flow_layers("abc")
    assert f.available is False


# ---------------------------------------------------------------- 接入事实表


def _stock_with_bars() -> dict:
    closes = [100 + i * 0.5 for i in range(60)]
    bars = [{"d": f"2026-01-{i + 1:03d}", "o": closes[i - 1] if i else closes[i],
             "h": closes[i] * 1.01, "l": closes[i] * 0.99, "c": closes[i], "v": 1e6}
            for i in range(60)]
    return {
        "code": "600519", "name": "测试", "market": "SH", "as_of": "2026-12-07",
        "quote": {"close": closes[-1], "pre_close": closes[-2], "chg": 0.4,
                  "amount_yi": 10.0, "turnover": 1.0, "vol_ratio": 1.0,
                  "main_net_yi": 2.89, "main_net_5d_yi": 41.23},
        "kline": bars, "chip": {}, "key_levels": [],
        "flow": {"main_net_yi": 2.89, "main_net_5d_yi": 41.23},
        "sector": {}, "data_quality": {"quality": "ok", "collected_at": "now"},
    }


def test_facts_include_three_layers_when_available(monkeypatch):
    """三层可用时，事实表应出现大单净额/买卖比/委托/对倒，且**不再报数据缺口**。"""
    from kagent.live.stock_facts import build_stock_facts

    layers = FlowLayers(
        available=True, mode="pure_inflow",
        dadan=[DadanPoint("09:30", 1_000_000), DadanPoint("14:00", 31_100_000)],
        bs=[BsPoint("09:30", 1_000_000, 1_100_000)],
        weituo=[WeituoItem("13:00", 10.0, 5e5, 1, False)] * 3,
        net_now=31_100_000.0, net_peak=32_096_000.0, net_trough=1_755_000.0,
        buy_sell_ratio=0.93, big_buy=3, big_sell=0, duidao_total=4.7e8,
    )
    monkeypatch.setattr(openkph_source, "fetch_flow_layers", lambda *a, **k: layers)

    sheet = build_stock_facts(_stock_with_bars(), {}, None, as_of="2026-12-07")
    text = "\n".join(sheet.lines)
    assert "分时大单净额" in text
    assert "分时总买/总卖" in text
    assert "大单委托明细" in text
    assert "对倒金额" in text
    assert "资金层数据缺口" not in text, "三层已补齐，不该再报缺口"
    fields = {r.field for r in sheet.refs}
    assert {"dadan_net", "bs_ratio", "big_orders", "duidao_yi"} <= fields


def test_facts_report_gap_when_layers_unavailable(monkeypatch):
    """openkph 不可用时仍要如实标注缺口（不能假装有数据）。"""
    from kagent.live.stock_facts import build_stock_facts

    monkeypatch.setattr(openkph_source, "fetch_flow_layers",
                        lambda *a, **k: FlowLayers(available=False, reason="网络不通"))
    sheet = build_stock_facts(_stock_with_bars(), {}, None, as_of="2026-12-07")
    text = "\n".join(sheet.lines)
    assert "资金层数据缺口" in text
    assert "网络不通" in text


def test_iron_rule_fires_on_negative_layers_net(monkeypatch):
    """三层序列累计为负时，即使 opentdx 单点为正也要触发铁律。"""
    from kagent.live.stock_facts import build_stock_facts

    layers = FlowLayers(
        available=True, mode="reversal",
        dadan=[DadanPoint("09:30", 1_000_000), DadanPoint("14:00", -69_290_000)],
        net_now=-69_290_000.0, net_peak=99_670_000.0, net_trough=-69_290_000.0,
        buy_sell_ratio=0.89, big_buy=0, big_sell=5,
    )
    monkeypatch.setattr(openkph_source, "fetch_flow_layers", lambda *a, **k: layers)

    sheet = build_stock_facts(_stock_with_bars(), {}, None, as_of="2026-12-07")
    text = "\n".join(sheet.lines)
    assert "铁律命中" in text
    assert "分时大单净额累计为负" in text