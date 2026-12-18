"""把现有 Kagent FastAPI 后端装配成「云端网关」（机器码鉴权 + Token 计费）。

桌面端只留 WebView 壳加载这里发的前端页面；行情取数、LLM 调用全部发生在
这台远程服务器上，API key / opentdx 连接只存在服务器侧。

用法::

    # 先在仓库根目录 build 前端：cd frontend && npm run build
    python -m kagent.cloud --host 0.0.0.0 --port 8080

环境变量::

    KAGENT_CLOUD_SECRET       会话 cookie 签名 secret（不设则落盘在账本 meta）
    KAGENT_CLOUD_ADMIN_KEY     管理员接口密钥（必须显式设置，否则管理端禁用）
    KAGENT_CLOUD_DB            账本 sqlite 路径（默认 <var_dir>/cloud/cloud.db）
    KAGENT_WEB_DIST            前端 dist 目录（默认 frontend/dist）
"""

from __future__ import annotations

import os
import secrets

from .store import CloudStore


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
    """在 create_app（**前端挂载之前**）把云路由 / 中间件 / 计费装上。"""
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


def create_cloud_app(*, serve_frontend: bool = True):
    """装配云端应用（与 ``create_app`` 同一套路由，再加云网关）。"""
    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    return create_app(
        InMemoryMemoryStore(), EventBus(), serve_frontend=serve_frontend, cloud=True
    )


__all__ = ["create_cloud_app", "install_cloud"]
