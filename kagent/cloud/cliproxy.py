"""CLIProxyAPI 适配：把它的 OpenAI 兼容端点当作云端多源上游池。

Kagent 云网关仍然负责**机器码鉴权、余额、扣费、并发上限与审计**；LLM 的
多源路由/重试/流式/多账号池交给 CLIProxyAPI（Go 服务）：

    Kagent 客户端 → Kagent /api/llm/v1/*（本适配）
                      → CLIProxyAPI /v1/chat/completions（内部 API key）
                         → 多源上游 LLM

启用方式（仅云网关进程，默认不启用）：

    KAGENT_CLIPROXY_URL=http://127.0.0.1:8317      # 可带 /v1；不带会自动补
    KAGENT_CLIPROXY_KEY=内部访问 key（CLIProxyAPI access.api-keys 之一）
    KAGENT_CLIPROXY_MODEL=kagent-chat               # CLIProxyAPI 模型别名；不填则取 /v1/models 第一个
    KAGENT_CLIPROXY_TIMEOUT_S=300                    # 可选
    KAGENT_CLIPROXY_MAX_CONNECTIONS=300               # 共享 HTTP 连接池上限，可选

Kagent 的 llm_sources 多源表在 CLIProxyAPI 模式下不参与路由（管理台会显示由
CLIProxyAPI 接管）。未配置 KAGENT_CLIPROXY_URL 时完全走原来的 native 多源路径。
"""

from __future__ import annotations

import logging
import os
import threading
from types import SimpleNamespace

LOGGER = logging.getLogger("kagent.cloud.cliproxy")

_client = None
_client_lock = threading.RLock()
_discovered_model = ""


def _raw_url() -> str:
    return os.environ.get("KAGENT_CLIPROXY_URL", "").strip().rstrip("/")


def base_url() -> str:
    """CLIProxyAPI 的 OpenAI API 根（保证以 ``/v1`` 结尾）。"""
    raw = _raw_url()
    if not raw:
        return ""
    return raw if raw.endswith("/v1") else raw + "/v1"


def api_key() -> str:
    return os.environ.get("KAGENT_CLIPROXY_KEY", "").strip()


def configured_model() -> str:
    return os.environ.get("KAGENT_CLIPROXY_MODEL", "").strip()


def timeout_s() -> float:
    raw = os.environ.get("KAGENT_CLIPROXY_TIMEOUT_S", "").strip()
    try:
        value = float(raw) if raw else 300.0
    except ValueError:
        value = 300.0
    return max(3.0, value)


def is_enabled() -> bool:
    return bool(base_url())


def shared_client():
    """所有适配请求共用的 httpx.Client（线程安全；不要每请求新建）。"""
    global _client
    with _client_lock:
        if _client is None:
            import httpx

            max_conn = int(os.environ.get("KAGENT_CLIPROXY_MAX_CONNECTIONS", "300") or 300)
            # CLIProxyAPI 是本地边车，新建回环连接很便宜；默认不保留 keep-alive，
            # 也避免 httpcore 空闲连接在连续高压突发下出现整波排队（实测对比）。
            # 需要时可用 env 调高；到 LLM 上游的连接池由 CLIProxyAPI 自己管。
            keepalive = int(os.environ.get("KAGENT_CLIPROXY_KEEPALIVE_CONNECTIONS", "0") or 0)
            keepalive = max(0, min(max_conn, keepalive))
            _client = httpx.Client(
                timeout=httpx.Timeout(timeout_s(), connect=10.0),
                limits=httpx.Limits(
                    max_connections=max(10, max_conn),
                    max_keepalive_connections=keepalive,
                ),
            )
        return _client


def close_shared_client() -> None:
    global _client
    with _client_lock:
        if _client is not None:
            try:
                _client.close()
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults

                _faults.record("silent.cloud.cliproxy.close", exc, kind="degraded")
            _client = None


def reset_discovered_model() -> None:
    global _discovered_model
    _discovered_model = ""


def discover_model() -> str:
    """未显式配置 KAGENT_CLIPROXY_MODEL 时，从 /v1/models 取第一个模型 id。"""
    global _discovered_model
    if _discovered_model:
        return _discovered_model
    if not is_enabled():
        return ""
    try:
        headers = {"Authorization": f"Bearer {api_key()}"} if api_key() else {}
        resp = shared_client().get(base_url() + "/models", headers=headers, timeout=5.0)
        resp.raise_for_status()
        doc = resp.json()
        items = doc.get("data") if isinstance(doc, dict) else None
        for item in items or []:
            mid = item.get("id") if isinstance(item, dict) else str(item)
            if mid:
                _discovered_model = str(mid)
                return _discovered_model
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("CLIProxyAPI /v1/models 发现模型失败：%s", exc)
    return ""


def resolve_model() -> str:
    return configured_model() or discover_model()


def public_info() -> dict:
    """管理台 overview 用：不暴露 key，不发网络请求。"""
    return {
        "enabled": is_enabled(),
        "base_url": base_url(),
        "model": configured_model() or _discovered_model,
        "key_set": bool(api_key()),
        "management_configured": bool(
            os.environ.get("KAGENT_CLIPROXY_MANAGEMENT_KEY", "").strip()
        ),
    }


def build_cfg() -> SimpleNamespace:
    """构造 providers.build_provider 可用的单源 cfg。

    传入 ``llm_http_client`` 让 OpenAICompatibleProvider 复用共享连接池，
    避免每请求 0.24s 的 httpx.Client 构造开销（上一轮压测发现的瓶颈）。
    """
    model = resolve_model()
    if not model:
        raise ValueError(
            "CLIProxyAPI 模式没有可用模型：请设置 KAGENT_CLIPROXY_MODEL，"
            "或确认 CLIProxyAPI 的 /v1/models 能返回模型"
        )
    return SimpleNamespace(
        llm_provider="openai",
        llm_base_url=base_url(),
        llm_api_key=api_key(),
        llm_model=model,
        llm_request_timeout_s=timeout_s(),
        llm_strict=True,
        llm_http_client=shared_client(),
    )


__all__ = [
    "api_key",
    "base_url",
    "build_cfg",
    "close_shared_client",
    "configured_model",
    "discover_model",
    "is_enabled",
    "public_info",
    "reset_discovered_model",
    "resolve_model",
    "shared_client",
    "timeout_s",
]
