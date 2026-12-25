"""应用服务的核心读写入口。

这一层不依赖 FastAPI / Electron：HTTP 适配器、Electron IPC bridge 适配器都调用
同一批方法。当前先把高频读取、纸面账户和模式查询收敛进来；其余旧端点通过
BridgeHost 的 ``route.call`` 过渡（见 bridge_host.py）。
"""

from __future__ import annotations

from typing import Any

from .errors import AppError


class AppServices:
    def __init__(
        self,
        *,
        edition: str = "local",
        local_llm: bool = True,
        cloud_account: bool = False,
    ) -> None:
        self.edition = edition
        self.local_llm = bool(local_llm)
        self.cloud_account = bool(cloud_account)

    @staticmethod
    def _live():
        from kagent.live import api as live

        return live

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        fn = getattr(self._live(), name)
        try:
            return fn(*args, **kwargs)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - 用属性识别 HTTPException，避免依赖 FastAPI
            detail = getattr(exc, "detail", None)
            status = getattr(exc, "status_code", None)
            if detail is not None and isinstance(status, int):
                raise AppError("request_rejected", str(detail), status=status) from exc
            if isinstance(exc, ValueError):
                raise AppError("invalid_argument", str(exc), status=400) from exc
            raise

    # ------------------------------------------------------------ 只读 / 模式
    def app_mode(self) -> dict:
        return {
            "edition": self.edition,
            "local_llm": self.local_llm,
            "cloud_account": self.cloud_account,
        }

    def bootstrap(self, *, force: bool = False) -> dict:
        return self._call("bootstrap", force=bool(force))

    def judgements(self) -> dict:
        return self._call("judgements")

    def market(self) -> dict:
        return self._call("market_slice")

    def tick(self) -> dict:
        return self._call("tick")

    def stock(self, code: str, chip_window: int | None = None) -> dict:
        return self._call("stock", code, chip_window=chip_window)

    def action(self) -> dict:
        return self._call("action")

    # ------------------------------------------------------------ 纸面账户
    def paper(self) -> dict:
        return self._call("paper_status")

    def paper_run(self) -> dict:
        return self._call("paper_run_now")

    def paper_reset(self, initial_cash: float | None = None) -> dict:
        return self._call("paper_reset", initial_cash)


__all__ = ["AppServices"]
