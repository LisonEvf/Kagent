"""云端**公共行情数据 API**（只读，不接触任何用户状态）。

前后端拆分后的第二轮：agent 留在桌面客户端，云端只提供：

- ``/api/llm/v1/*``         LLM 转发（见 llm_proxy.py）
- ``/api/market/...``       本文件：公共行情 / 快照 / 个股 / 板块 / 区间扫描等
- ``/cloud/v1/*``、``/admin`` 机器注册 / 计费 / 管理控制面

所有本文件暴露的 handler 只读共享行情缓存与公共数据，不读 holdings / fills /
watchlist / decisions / memory / llm 配置（后者只有 ``llm_proxy`` 用）。
我们不把原来的 ``live_router`` 整只挂上——它包含 action / holdings / 复盘 /
叙述等大量个人 agent 路由。这里只选纯行情的白名单 + 纯行情子路由。
"""

from __future__ import annotations

from fastapi import APIRouter

# 从 live_router 按路径挑选的纯行情读取端点（函数本身只读公共行情/共享缓存）。
_LIVE_MARKET_PATHS = {
    "/api/v2/market",
    "/api/v2/regime",
    "/api/v2/stock/{code}",
    "/api/v2/search",
    "/api/v2/flow/themes",
    "/api/v2/index-tick",
    "/api/v2/tick",
}


def install_market_routes(app) -> None:
    """把公共行情路由注册到云端 app（必须在应用启动前调用）。"""
    from fastapi.routing import APIRoute

    from kagent.live.api import router as live_router

    chosen = APIRouter()
    for route in live_router.routes:
        if isinstance(route, APIRoute) and route.path in _LIVE_MARKET_PATHS:
            chosen.routes.append(route)
    app.include_router(chosen)

    # 以下三组本来就不读个人状态：区间扫描 / K 线分时筹码 / 分钟复盘。
    from kagent.live import api_context, api_iv, api_iv_chart, api_minute_review

    for mod in (api_iv, api_iv_chart, api_minute_review, api_context):
        app.include_router(mod.router)


__all__ = ["install_market_routes"]
