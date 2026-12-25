"""JSON-RPC 风格 operation 注册表：参数校验 + 稳定错误。"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, Field

from .errors import AppError
from .services import AppServices


class BootstrapParams(BaseModel):
    force: bool = False


class StockParams(BaseModel):
    code: str = Field(min_length=1, max_length=16)
    chip_window: int | None = Field(default=None, ge=1, le=250)


class PaperResetParams(BaseModel):
    initial_cash: float | None = Field(default=None, gt=0)


class OperationRegistry:
    def __init__(self, services: AppServices) -> None:
        self.services = services
        self._ops: dict[str, Callable[[dict], Any]] = {
            "app.get_mode": lambda p: services.app_mode(),
            "bootstrap.get": lambda p: services.bootstrap(
                force=BootstrapParams.model_validate(p).force
            ),
            "judgements.list": lambda p: services.judgements(),
            "market.get": lambda p: services.market(),
            "tick.get": lambda p: services.tick(),
            "stock.get": lambda p: self._stock(p),
            "action.get": lambda p: services.action(),
            "paper.get": lambda p: services.paper(),
            "paper.run": lambda p: services.paper_run(),
            "paper.reset": lambda p: services.paper_reset(
                PaperResetParams.model_validate(p).initial_cash
            ),
            "ping": lambda p: {"ok": True, "service": "kagent-app"},
        }

    def methods(self) -> list[str]:
        return sorted(self._ops)

    def _stock(self, params: dict) -> dict:
        p = StockParams.model_validate(params)
        return self.services.stock(p.code, p.chip_window)

    def invoke(self, method: str, params: dict | None) -> Any:
        handler = self._ops.get(method)
        if handler is None:
            raise AppError("method_not_found", f"未知操作：{method}", status=404)
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise AppError("invalid_params", "params 必须是对象", status=400)
        try:
            return handler(params)
        except AppError:
            raise
        except Exception as exc:  # Pydantic ValidationError 不引入到 bridge 层
            from pydantic import ValidationError

            if isinstance(exc, ValidationError):
                raise AppError(
                    "invalid_params",
                    str(exc.errors()[0].get("msg") if exc.errors() else exc),
                    status=400,
                ) from exc
            raise


__all__ = ["OperationRegistry", "BootstrapParams", "StockParams", "PaperResetParams"]
