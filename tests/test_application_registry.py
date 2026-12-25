"""OperationRegistry：应用层参数校验与稳定错误（不依赖 FastAPI/WebView）。"""

from __future__ import annotations

import pytest

from kagent.application.errors import AppError
from kagent.application.registry import OperationRegistry


class _FakeServices:
    def __init__(self):
        self.calls = []

    def app_mode(self):
        return {"edition": "local"}

    def bootstrap(self, *, force=False):
        self.calls.append(("bootstrap", force))
        return {"forced": force}

    def judgements(self):
        return {"judgements": []}

    def market(self):
        return {}

    def tick(self):
        return {}

    def stock(self, code, chip_window=None):
        self.calls.append(("stock", code, chip_window))
        return {"code": code, "chip_window": chip_window}

    def action(self):
        return {}

    def paper(self):
        return {}

    def paper_run(self):
        return {}

    def paper_reset(self, initial_cash=None):
        self.calls.append(("paper_reset", initial_cash))
        return {}


def test_registry_routes_operations_with_validation():
    svc = _FakeServices()
    reg = OperationRegistry(svc)  # type: ignore[arg-type]
    assert reg.invoke("app.get_mode", {}) == {"edition": "local"}
    assert reg.invoke("bootstrap.get", {"force": True}) == {"forced": True}
    assert reg.invoke("stock.get", {"code": "600000", "chip_window": 60}) == {
        "code": "600000", "chip_window": 60,
    }
    assert reg.invoke("paper.reset", {"initial_cash": 500000}) == {}
    assert svc.calls == [
        ("bootstrap", True), ("stock", "600000", 60), ("paper_reset", 500000.0),
    ]


def test_registry_unknown_and_invalid_params():
    reg = OperationRegistry(_FakeServices())  # type: ignore[arg-type]
    with pytest.raises(AppError) as e1:
        reg.invoke("boo", {})
    assert e1.value.code == "method_not_found"
    with pytest.raises(AppError) as e2:
        reg.invoke("stock.get", {})
    assert e2.value.code == "invalid_params"
    with pytest.raises(AppError) as e3:
        reg.invoke("stock.get", {"code": "600000", "chip_window": 999})
    assert e3.value.code == "invalid_params"
