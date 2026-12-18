"""LLM Token 计费：按请求上下文里的机器码，从云端余额里扣 token。

## 为什么用 ContextVar

云端网关是「一个进程服务多台机器」。HTTP 请求进来时，鉴权中间件把
``machine_code`` 塞进 ContextVar；请求里任何地方调
:func:`kagent.llm.providers.build_provider` 得到的 provider 就会被包一层
:class:`MeteredProvider`，``complete()`` 返回后再按服务商回传的
``prompt_tokens / completion_tokens`` 扣余额。

- 不依赖 FastAPI 的 request 对象 —— 调用链里那些 sync/thread 小函数也能读到；
- 请求结束 ContextVar 复原，下一台机器不会被前一台的余额影响；
- 没有机器上下文的后台调度（scheduler 的自动任务）不扣任何人的余额（不按
  「最后访问的机器」乱扣），调用照旧走。
- provider 是模块级单例（如 narrator）时，``complete()`` 每次都**重新读**
  ContextVar，所以第一次请求创建出来的实例也能正确扣后续请求的机器。
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

from . import metrics as cloud_metrics
from .store import CloudStore

_current_machine: ContextVar[str | None] = ContextVar("kagent_cloud_machine", default=None)
_store: CloudStore | None = None


def configure(store: CloudStore | None) -> None:
    """网关启动时注册共享账本（测试也可用临时 store 调它）。"""
    global _store
    _store = store


def get_store() -> CloudStore | None:
    return _store


def set_current_machine(machine_code: str | None) -> Token:
    return _current_machine.set(machine_code)


def reset_current_machine(token: Token) -> None:
    _current_machine.reset(token)


def current_machine() -> str | None:
    return _current_machine.get()


class MeteredProvider:
    """透明代理一个 ``LLMProvider``：调用前检查余额，调用后按 usage 扣 token。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    @property
    def name(self) -> str:
        return str(getattr(self._inner, "name", "") or "")

    @property
    def model(self) -> str:
        return str(getattr(self._inner, "model", "") or "")

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)

    def complete(self, *args: Any, **kwargs: Any) -> Any:
        mc = _current_machine.get()
        store = _store
        if not mc or store is None or self.name == "offline":
            return self._inner.complete(*args, **kwargs)

        from kagent.llm.providers import ProviderError

        row = store.get_machine(mc)
        if row is None:
            raise ProviderError("云端机器码未激活，请从 Kagent 桌面端重新启动")
        if int(row.get("balance_tokens") or 0) <= 0:
            raise ProviderError(
                "云端 Token 余额不足：请到「更多 → 账户与充值」用充值码充值后再调用 LLM"
            )

        m = cloud_metrics.get_metrics()
        try:
            limit = int(store.get_meta("llm_max_concurrency") or 0)
        except (TypeError, ValueError):
            limit = 0
        source = str(getattr(self, "source_name", "") or "")
        lease = m.llm_begin(self.name, self.model, limit=limit, source=source)
        if lease is None:
            raise ProviderError(
                f"云端上游 LLM 并发已达上限（{limit}），请稍后重试或让管理员调大并发上限"
            )

        try:
            result = self._inner.complete(*args, **kwargs)
        except Exception as exc:
            m.llm_end(lease, ok=False, error=f"{type(exc).__name__}: {exc}")
            raise

        # 以服务商**实际回传**的 usage 为准（OpenAI 兼容接口），不估算。
        try:
            prompt_tokens = int(getattr(result, "prompt_tokens", 0) or 0)
            completion_tokens = int(getattr(result, "completion_tokens", 0) or 0)
        except (TypeError, ValueError):
            prompt_tokens = completion_tokens = 0

        m.llm_end(
            lease,
            ok=True,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

        if prompt_tokens + completion_tokens > 0:
            try:
                store.charge_llm(
                    mc,
                    prompt_tokens,
                    completion_tokens,
                    model=str(getattr(result, "model", "") or self.model),
                    provider=str(getattr(result, "provider", "") or self.name),
                    source=source,
                )
            except Exception:  # noqa: BLE001 - 计费写失败不该吞掉已经拿到的模型结果
                import logging

                logging.getLogger("kagent.cloud.metering").exception(
                    "charge_llm failed machine=%s tokens=%s+%s",
                    mc, prompt_tokens, completion_tokens,
                )
        return result


def wrap_provider(provider: Any) -> Any:
    """在请求上下文内把 provider 包上计费层；上下文外原样返回（本地开发无影响）。"""
    if _current_machine.get() is None or _store is None:
        return provider
    if getattr(provider, "name", "") == "offline":
        return provider  # 规则模板不是 LLM 调用，不收费
    return MeteredProvider(provider)


__all__ = [
    "MeteredProvider",
    "configure",
    "current_machine",
    "get_store",
    "reset_current_machine",
    "set_current_machine",
    "wrap_provider",
]
