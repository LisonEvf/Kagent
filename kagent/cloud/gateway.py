"""精简云端网关：公共行情 API + LLM 转发 + 机器计费控制面。

agent / 持仓 / 复盘 / 记忆都在桌面客户端本地；云端**不再挂载**原 Kagent
的完整路由（``bootstrap`` / ``action`` / ``holdings`` / ``stream`` 等都只在
本地客户端 app）。云端只保留：

    /api/v2/*    公共行情（market_api.py 白名单）
    /api/llm/v1/*  LLM 转发（llm_proxy.py；上游 key 只在服务器）
    /cloud/v1/*   机器激活 / 余额 / 充值 / 管理
    /admin        管理台页面

用法::

    python -m kagent.cloud --host 0.0.0.0 --port 8080

环境变量::

    KAGENT_CLOUD_SECRET       会话 cookie 签名 secret（不设则落盘在账本 meta）
    KAGENT_CLOUD_ADMIN_KEY     管理员接口密钥；python -m kagent.cloud 未设置时
                               自动生成本次进程随机密钥并打印在启动日志
    KAGENT_CLOUD_DB            账本 sqlite 路径（默认 <var_dir>/cloud/cloud.db）
    （主前端 / agent 由桌面客户端本地托管，不再需要 KAGENT_WEB_DIST）
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager

from .store import CloudStore

LOGGER = logging.getLogger("kagent.cloud.gateway")


def _resolve_secret(store: CloudStore) -> str:
    env = os.environ.get("KAGENT_CLOUD_SECRET", "")
    if env:
        return env
    stored = store.get_meta("session_secret")
    if not stored:
        stored = secrets.token_urlsafe(32)
        store.set_meta("session_secret", stored)
    return stored


def install_cloud(app, store: CloudStore | None = None):
    """把 /cloud/v1 路由、管理台、鉴权/指标中间件与计费装上（create_cloud_app 用）。"""
    from . import metering
    from .admin_page import router as admin_page_router
    from .api import router
    from .middleware import CloudAuthMiddleware, MetricsMiddleware

    store = store or CloudStore()
    secret = _resolve_secret(store)
    app.state.cloud_store = store
    app.state.cloud_secret = secret
    metering.configure(store)

    app.include_router(router)
    app.include_router(admin_page_router)
    app.add_middleware(CloudAuthMiddleware, store=store, secret=secret)
    # 最后 add 的在最外层：401 也计入请求总数 / 分类；不缓冲 SSE。
    app.add_middleware(MetricsMiddleware)
    return store


@asynccontextmanager
async def _cloud_lifespan(app):
    """只预热公共行情；不启动个人 agent、调度器、告警器或 PhaseAnalyst。"""
    try:
        from kagent.live.api import warm as warm_live

        threading.Thread(target=warm_live, name="cloud-market-warm", daemon=True).start()
    except Exception:  # noqa: BLE001 - 预热失败不阻止网关启动
        LOGGER.exception("cloud market warm failed")
    try:
        from . import cliproxy

        if cliproxy.is_enabled():
            # 同步路由默认 AnyIO 线程池仅 40；CLIProxyAPI 适配要跑高并发，
            # 且已用共享 httpx 连接池，所以把 sync 线程数上调（env 可覆盖）。
            try:
                target = int(os.environ.get("KAGENT_CLOUD_SYNC_THREADS", "200") or 200)
            except ValueError:
                target = 200
            target = max(40, min(2000, target))
            try:
                from anyio import to_thread

                limiter = to_thread.current_default_thread_limiter()
                if limiter.total_tokens < target:
                    limiter.total_tokens = target
                LOGGER.info(
                    "CLIProxyAPI 适配已启用：%s model=%s, sync_threads=%s",
                    cliproxy.base_url(), cliproxy.configured_model() or "(auto)",
                    limiter.total_tokens,
                )
            except Exception:  # noqa: BLE001
                LOGGER.exception("调整同步线程池失败（将继续以默认并发启动）")
    except Exception:  # noqa: BLE001
        LOGGER.exception("CLIProxyAPI relay init failed")
    try:
        yield
    finally:
        try:
            from . import cliproxy

            cliproxy.close_shared_client()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults

            _faults.record("silent.cloud.gateway.close_cliproxy", exc, kind="degraded")
        try:
            from .opentdx_proxy import close_client as close_opentdx_client

            await close_opentdx_client()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults

            _faults.record("silent.cloud.gateway.close_opentdx", exc, kind="degraded")


def create_cloud_app(*, serve_frontend: bool = True):
    """装配**精简云网关**：行情 API + LLM 转发 + 机器/计费控制面。

    不再调用 ``create_app``：那条路径会挂载整个 Kagent（bootstrap / action /
    holdings / review / narrative …）和个人状态。把 agent 移回桌面客户端后，
    云端不能也不该再拥有这些路由。``serve_frontend`` 仅为兼容旧调用保留：
    主前端由桌面客户端本地服务托管；云端只提供 ``/admin`` 管理页面。
    """
    from fastapi import FastAPI

    from .llm_proxy import legacy_router as llm_legacy_router
    from .llm_proxy import router as llm_proxy_router
    from .market_api import install_market_routes
    from .opentdx_proxy import router as opentdx_router

    app = FastAPI(
        title="Kagent Cloud Gateway",
        description="公共行情数据 API + LLM 转发 + 机器计费控制面",
        version="0.1.0",
        lifespan=_cloud_lifespan,
    )

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "service": "kagent-cloud"}

    store = install_cloud(app)
    try:
        from .llm_sources import seed_sources_from_legacy

        if seed_sources_from_legacy(store):
            LOGGER.info("已将旧单源 LLM 配置迁移为第一条上游来源")
    except Exception:  # noqa: BLE001 - 迁移失败不阻止网关启动
        LOGGER.exception("seed LLM sources from legacy config failed")
    install_market_routes(app)
    app.include_router(opentdx_router)
    app.include_router(llm_proxy_router)
    app.include_router(llm_legacy_router)
    return app


__all__ = ["create_cloud_app", "install_cloud"]
