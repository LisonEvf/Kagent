"""契约 Schema 校验（plan §7 + Phase 0 DoD：Schema 校验缺字段失败）。

pydantic v2：必填字段缺失抛 ValidationError；未知字段默认 ignore。
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kagent.contracts.market import (
    KlinePoint, MarketSnapshot, SectorMember, CapitalFlow,
)


def test_market_snapshot_requires_as_of():
    with pytest.raises(ValidationError):
        MarketSnapshot()  # 缺 as_of
    MarketSnapshot(as_of="2026-11-25 15:00:00")  # 补齐通过


def test_market_snapshot_defaults():
    snap = MarketSnapshot(as_of="2026-11-25 15:00:00")
    assert snap.limit_up == 0
    assert snap.limit_down == 0
    assert snap.advance_decline == 0.0
    assert snap.timestamp is not None


def test_sector_member_requires_core_fields():
    # change_pct / amount 必填
    with pytest.raises(ValidationError):
        SectorMember(code="688256", name="x")  # 缺 change_pct, amount
    SectorMember(code="688256", name="x", change_pct=1.0, amount=100.0)


def test_sector_member_limit_flags_default_false():
    m = SectorMember(code="1", name="x", change_pct=0.0, amount=1.0)
    assert m.is_limit_up is False
    assert m.is_limit_down is False


def test_extra_fields_ignored():
    """opentdx 原始响应含契约外字段（float_shares 等），应被 ignore 而非报错。"""
    p = KlinePoint.model_validate({
        "datetime": "2026-11-25 00:00:00",
        "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5,
        "vol": 100.0, "amount": 1000.0,
        "float_shares": 1e9, "total_shares": 1e9,  # 契约外
    })
    assert p.open == 1.0
    assert p.amount == 1000.0


def test_capital_flow_all_optional():
    cf = CapitalFlow()
    assert cf.main_net is None
    CapitalFlow(main_net=1.0, main_net_ratio=0.1)
