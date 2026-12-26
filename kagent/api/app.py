"""D1 API（plan §5.1）：FastAPI 运行时入口。

``create_app(store, event_bus)`` 装配：
- ``/health`` —— 存储 + 数据源健康；
- ``/status`` —— 当前 phase / 仓位 / 风控 / 日期（供状态条）；
- ``/sse`` —— 事件流（D2）；
- 回放：``/api/review/{date}``、``/api/plan/{date}``、``/api/verdicts/{hypothesis_id}``；
- 人工写：``POST /api/plan/{id}/decision``、``POST /api/threshold/{id}/approve|reject``、
  ``POST /api/annotations``；
- ``GET /api/chart/{code}?period=`` —— 单只标的盘中图（B3.9 依赖，返回骨架）。

**红线**（plan §1.2-5）：不提供"提交交易/下单"接口；写接口只允许上述 4 类人工动作。
"""

from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from kagent.api.event_bus import EventBus
from kagent.api.sse import enable_sse_disconnect_listener, sse_stream
from kagent.contracts.human_decision import HumanDecision
from kagent.live.api import router as live_router
from kagent.live.api import start_monitor, stop_monitor
from kagent.live.api import warm as warm_live
from kagent.memory.store import MemoryStore
from kagent.paths import bundle_dir


class ThresholdDecision(BaseModel):
    """阈值审批（plan §7.7）：approve / reject + 理由留痕。"""

    action: str = Field(..., description="approve | reject",
                        choices=["approve", "reject"])
    reason: str = Field(default="", max_length=500)


class Annotation(BaseModel):
    """图表打点 / 存疑（plan §7.5）：留痕。"""

    code: str
    time: str
    note: str = ""
    stage: str = ""


_scheduler_instance = None
#: 最近一次 ``create_app()`` 装配的实例；供 ``/api/v2/pulse`` 的调度自检读取
#: ``app.state.trade_scheduler``。此前自检写 ``from kagent.api.app import app``，
#: 但本模块是工厂没有全局 app → 线上 selfcheck 恒为 "ImportError"。
_app_instance = None


def frontend_dist() -> Path | None:
    """前端构建产物目录（有 ``index.html`` 才算数），找不到返回 ``None``。

    查找顺序：

    1. 环境变量 ``KAGENT_WEB_DIST``（桌面外壳 / 自定义部署显式指定）；
    2. 随包资源 ``<bundle>/web``——源码态 bundle 是仓库根，于是这条同时覆盖了
       仓库里的 ``frontend/dist``：PyInstaller 打包时把 ``frontend/dist`` 整个
       拷成 ``web/``（见 ``kagent.spec``），所以"源码/冻结"不需要两套相对路径。

    源码开发时前端由 Vite 提供、dist 可能陈旧，所以**只有显式要求**才托管：
    见 :func:`create_app` 的 ``serve_frontend`` 参数。
    """
    candidates = []
    env = os.environ.get("KAGENT_WEB_DIST")
    if env:
        candidates.append(Path(env))
    candidates.append(bundle_dir() / "web")
    for c in candidates:
        try:
            if (c / "index.html").is_file():
                return c
        except OSError:
            continue
    return None


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """把前端产物挂到后端：``/assets`` 静态资源 + SPA 回退（未知路径回 index.html）。

    API 路由先注册、静态挂载后注册，因此不会遮挡；SPA 回退只对 ``GET`` 且
    **非 API 前缀**的路径生效，避免把接口 404 变成 HTML。
    """
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    index = dist / "index.html"
    dist_root = dist.resolve()
    reserved = (
        "api/", "assets/", "sse", "health", "status", "docs", "redoc", "openapi.json",
        "cloud/",  # 云网关路由是真实 API，404 不该回退成 index.html
        "admin/",  # 云网关管理台（/admin 与 /admin/assets/* 都有自己的路由）
    )

    # response_model=None：返回类型是 Response 的联合，FastAPI 不能拿它推导模型
    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    async def spa_fallback(full_path: str) -> Response:
        if full_path.startswith(reserved):
            raise HTTPException(status_code=404, detail="Not Found")
        target = (dist / full_path).resolve()
        try:
            target.relative_to(dist_root)      # 防路径穿越
        except ValueError:
            raise HTTPException(status_code=404, detail="Not Found") from None
        if full_path and target.is_file():
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


@asynccontextmanager
async def lifespan(app: FastAPI):
    """lifespan：启动预热 + 调度器 + 错过补偿。

    L1: 启动 TradeScheduler（APScheduler cron job 自动触发）
    L1: catch_up_on_start（当天已过时刻的 job 立即补跑）
    L3: check_yesterday_completion（昨日未闭环则补跑）
    """
    global _scheduler_instance
    # 默认单测只验证路由/状态，不启动行情预热、监控线程与调度器：
    # 否则每个 ``with TestClient(app)`` 都会触网并留下后台线程，结果既慢又
    # 依赖外部行情状态。需要完整生命周期的测试应显式使用非测试模式或直接
    # 测试对应组件。
    if os.getenv("KAGENT_API_TEST_MODE") == "1":
        yield
        return
    # 本机行情守护进程先于预热/入库启动；用 Socket 兼容口，不开放 HTTP。
    try:
        from kagent.data import api as market_data

        market_data.start_opentdxd()
    except Exception as exc:  # noqa: BLE001 - 守护进程失败会由数据层报错，不退回直连
        import logging

        logging.getLogger("kagent.ingest").warning("[opentdxd] 启动失败，行情数据层不可用（无直连旁路）：%s", exc)
    # 空库/收盘后自动落库：与行情预热并行，绝不阻塞首屏；状态在 /api/v2/ingest/*。
    try:
        from kagent.data import api as market_data

        market_data.start_auto_ingest()
    except Exception as exc:  # noqa: BLE001 - 自动落库失败不阻塞主服务启动
        import logging

        logging.getLogger("kagent.ingest").warning("[auto-ingest] 启动失败：%s", exc)
    threading.Thread(target=warm_live, name="live-warm", daemon=True).start()
    start_monitor()
    # 区间通道：覆盖自检 + 静默回补（融合方案 B3 / G1）。
    # 放在最前面且同步执行——自检只读本地文件，实测 <1 秒；
    # 回补本身是异步线程，不等它。
    _iv_startup()

    # L1+L2: 启动 APScheduler（misfire_grace_time=300 自动生效）
    from kagent.runtime.scheduler import TradeScheduler
    store = getattr(app.state, "store", None)
    scheduler = TradeScheduler(store=store)
    # P2-3：把真实的分阶段处理器接上。
    #
    # 此前这里不传 handlers，于是 8 个 job 全落到 ``_noop`` ——
    # 「阶段状态机自己推进」实际只有 ``journal`` 那一次闭环在跑，
    # 而 trigger_owners 把它们标成 deferred 之后自检返回 0 条问题，
    # **"没有报警"被当成了"没问题"**。
    #
    # handler 只做该阶段的事实采集与落盘，不跑完整闭环（run_day 由 journal 负责），
    # 否则同一交易日会被重跑 5 次。
    from kagent.runtime.job_handlers import as_async_handlers

    scheduler.register_defaults(handlers=as_async_handlers())
    # 标记为「应用默认实例」，供 /pulse 的 triggers.selfcheck 读取
    scheduler.is_default = True
    app.state.trade_scheduler = scheduler
    # 区间扫描（融合方案 C2）：每个评估区间边界跑一次，与既有 9 个 job 并列
    try:
        from kagent.agents.iv_scan import make_graph_job_handler
        from kagent.ivchannel.clock import default_clock
        from kagent.runtime.scheduler import JobSpec

        _ivc = default_clock()
        scheduler.register(
            JobSpec(
                # 第 2 档第 1 步：扫描改为**经由图**执行（默认）。
                # 旧直调路径可用 KAGENT_IV_VIA_GRAPH=0 回退——两条路径的
                # 落库结果一致，区别只在是否经过图的节点/状态语义。
                "iv_scan", 0, 0, make_graph_job_handler(),
                idempotency_key="ivscan",
                intraday_boundaries=_ivc.boundary_jobs(),
            )
        )
    except Exception as exc:  # noqa: BLE001 - 区间扫描接不上不影响 Kagent 启动
        import logging

        logging.getLogger("kagent.iv").warning("[iv] 区间扫描 job 注册失败：%s", exc)
    await scheduler.start()
    _scheduler_instance = scheduler

    # L1: 启动追赶（当天已过的 job 补跑）
    caught = await scheduler.catch_up_on_start()
    if caught:
        import logging
        logging.getLogger("kagent.scheduler").info(
            "catch_up_on_start: 补跑 %s", caught
        )

    # D11-10：两套调度（APScheduler + pulse 后台线程）的职责边界自检。
    # 不阻断启动，但把「谁管什么、谁还没接线」写进日志与 /pulse，避免长期处于
    # 「看起来在跑、其实没人知道归属」的状态。
    try:
        from kagent.runtime import trigger_owners

        # 2026-12-15：改用 summary()，它同时给出 checked / n_noop 两个计数——
        # 只看 findings 是否为空，无法区分「全都接好了」与「压根没传参数」。
        _job_names = [s.name for s in scheduler.specs()]
        summary = trigger_owners.summary(
            scheduler_jobs=_job_names,
            # D12-14：把「实际是空操作」的 job 也交给自检，
            # 否则「登记为 scheduler 负责、实际 _noop」永远不会被发现。
            noop_jobs=scheduler.noop_jobs(),
        )
        findings = trigger_owners.check(
            scheduler_jobs=_job_names, noop_jobs=scheduler.noop_jobs())
        if findings:
            import logging

            logging.getLogger("kagent.scheduler").warning(
                "trigger_owners 自检：%d 条问题 / %d 个 job 空转：%s",
                len(findings), summary["n_noop"], [f.to_dict() for f in findings])
        else:
            import logging

            logging.getLogger("kagent.scheduler").info(
                "trigger_owners 自检：无问题（%d 个 job，其中空转 %d 个）",
                summary["scheduler_jobs"], summary["n_noop"])
    except Exception as _exc:  # noqa: BLE001 - 自检失败不影响启动
        from kagent.runtime import faults

        faults.record("app.trigger_owners", _exc)

    # L3: 昨日闭环检查
    completed = await scheduler.check_yesterday_completion()
    if completed:
        import logging
        logging.getLogger("kagent.scheduler").info(
            "check_yesterday_completion: 补跑昨日 journal"
        )

    yield

    # 关闭
    try:
        from kagent.data import api as market_data

        market_data.stop_auto_ingest()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("silent.api.app.ingest_close", exc, kind="degraded")
    # 先停掉所有会发行情请求的后台生产者，再关池/停 daemon；否则全量走
    # opentdxd 且 new_tdx_client 自动拉起时，退出阶段可能把 daemon 再拉起来。
    _iv_shutdown()
    await scheduler.stop()
    _scheduler_instance = None
    try:
        stop_monitor()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("silent.api.app.monitor_close", exc, kind="degraded")
    try:
        from kagent.data import api as market_data

        market_data.close_data_service()
    except Exception as exc:  # noqa: BLE001 - 收尾失败不影响主进程退出
        from kagent.runtime import faults as _faults
        _faults.record("silent.api.app.tdxview_close", exc, kind="degraded")
    try:
        from kagent.data import api as market_data

        market_data.close_pools()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("silent.api.app.pool_close", exc, kind="degraded")
    try:
        from kagent.data import api as market_data

        market_data.stop_opentdxd()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("silent.api.app.opentdxd_close", exc, kind="degraded")


def _iv_shutdown() -> None:
    """区间通道收尾（融合方案 B3）：停回补线程、释放独立连接。"""
    try:
        from kagent.ivchannel import backfill, datasource

        backfill.worker().stop()
        datasource.close()
    except Exception as exc:  # noqa: BLE001 - 收尾失败不影响主进程退出
        from kagent.runtime import faults as _faults
        _faults.record('silent.api.app:236', exc, kind="degraded")


def _iv_startup() -> None:
    """区间通道启动自检（融合方案 B3 / G1）。

    **必须 ≤2 秒返回**：只做本地文件检查（实测 4–600 ms），不足则**异步**拉起
    后台回补，绝不阻塞启动；不弹窗、不刷 SSE，只写一行日志（C5）。
    """
    try:
        from kagent.ivchannel import backfill

        backfill.startup_check()
    except Exception as exc:  # noqa: BLE001 - 区间通道不可用不得影响 Kagent 启动
        import logging

        logging.getLogger("kagent.iv").warning("[iv] 启动自检失败（不影响主链路）：%s", exc)


def create_app(store: MemoryStore, event_bus: EventBus,
               serve_frontend: bool | None = None,
               cloud: bool = False,
               client_cloud: bool = False,
               local_llm: bool | None = None) -> FastAPI:
    """装配 FastAPI 应用。

    参数 ``store`` / ``event_bus`` 由运行时注入（lifespan 启动时创建）。

    参数 ``serve_frontend``：是否托管前端构建产物（桌面应用 / 单端口部署）。
    ``None`` 表示自动判断——**只有冻结态（打包后的 exe）才托管**；源码开发时
    前端仍由 Vite 提供，避免读到陈旧的 ``frontend/dist``。

    参数 ``cloud``：装不装云端网关（机器码鉴权 / Token 账本 / LLM 计费）。
    必须在 SPA 回退路由注册**之前**装（见下方 ``install_cloud`` 调用位置）。

    参数 ``client_cloud``：桌面客户端的本地 agent —— 把 /cloud/v1/* 账户接口
    透视转发到云网关（带机器会话 Bearer token）。只用于本地桌面运行，不启云鉴权。

    参数 ``local_llm``：是否开放 /api/v2/llm/* 配置路由。无后端桌面版由用户自行配置
    LLM，需为 True；连接云端网关的版本由后端管控 LLM，本地不再开放改写入口（默认
    随 ``client_cloud`` 关闭）。
    """
    if local_llm is None:
        local_llm = not client_cloud

    @asynccontextmanager
    async def _deps(app: FastAPI):
        yield {"store": store, "bus": event_bus}

    app = FastAPI(title="kagent runtime", description="复盘与盘中验证 Agent",
                  lifespan=lifespan)
    global _app_instance
    _app_instance = app
    # 路由与 lifespan 共用同一份依赖；后者从 app.state 读取，避免调度器/
    # 闭环任务拿到 None 后落到临时 InMemoryMemoryStore 导致幂等与结果落库失效。
    app.state.store = store
    app.state.event_bus = event_bus
    # 发行版模式只在这里定义一次：HTTP 的 /api/v2/app/mode 与 Electron bridge
    # 的 AppServices 都从 app.state 读取，避免两条传输给出不同答案（cloud 会被
    # 误判成 local，进而在刷新时清掉 sessionStorage 的云端标记）。
    app.state.app_mode = {
        "edition": "cloud" if client_cloud else "local",
        "local_llm": bool(local_llm),
        "cloud_account": bool(client_cloud),
    }

    # UI v2：真实行情 + 挂起判断 + 讨论流（只读 + 人工复核留痕）
    app.include_router(live_router)
    # 空库首启 / 收盘后自动落库状态（只读状态 + 手动重试）
    from kagent.live.api_ingest import router as ingest_router

    app.include_router(ingest_router)
    # D11-08：从 live/api.py 拆出的两组路由（薄壳仍在 live_api 里，保持对外符号不变）
    from kagent.live.api_advisors import router as advisors_router
    from kagent.live.api_llm import router_llm
    from kagent.live.api_portfolio_input import router_input
    from kagent.live.api_review import router as review_router
    from kagent.live.api_stock_analysis import router as stock_analysis_router
    from kagent.live.api_verdicts import router as verdicts_router
    from kagent.live.api_watch import router as watch_router
    from kagent.live.api_weights import router as weights_router

    if local_llm:
        app.include_router(router_llm)
    app.include_router(router_input)
    # 个股单票分析（P_STOCK_01）：一键分析 + 分析历史 + 自选持续观察
    app.include_router(stock_analysis_router)
    app.include_router(watch_router)
    # 阶段关注档案：每个时段的「关注标的」冻结 + 进出场原因留痕（只读回看）
    from kagent.live.api_watch_archive import router as watch_archive_router

    app.include_router(watch_archive_router)
    # 时段结论档案：每个时段「现在做什么/不做什么」的结论 + 冻结快照（只读回看）
    from kagent.live.api_slot_conclusion import router as slot_conclusion_router

    app.include_router(slot_conclusion_router)
    # 证伪档案：每条判断怎么结案的（只追加，可补录/修正）
    app.include_router(verdicts_router)
    # 复盘调权：归因 → 建议 → 人工确认 → 可回滚
    app.include_router(weights_router)
    # 顾问：预置参数包，按市场风格挂载（不生成代码，全留痕）
    app.include_router(advisors_router)
    # 历史复盘：复核旧档案 → 与今日对比 → 变化与结论
    app.include_router(review_router)
    # 分钟复盘中间件：分钟事件 → 题材强度时序 → 可溯源时间线
    from kagent.live.api_minute_review import router as minute_review_router

    app.include_router(minute_review_router)
    # 区间扫描（融合方案 C3）：scanner 的判断，只读、不过滤、可回顾
    from kagent.live.api_iv import router as iv_router

    app.include_router(iv_router)
    # 分时分析：周期切换 / 历史分时 / 量价筹码竞价 / 规则标注
    from kagent.live.api_iv_chart import router as iv_chart_router

    app.include_router(iv_chart_router)
    # 自持上下文（D15-20）：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验
    from kagent.live.api_context import router as context_router

    app.include_router(context_router)
    # 跟风观察（Follow-Watch）：C-0001 研究落成的只读观察板块
    # 强封板→次日高开基准 / 出货不顺利代理→诱多证伪 / 昨日名单今日兑现
    from kagent.live.api_follow import router as follow_watch_router

    app.include_router(follow_watch_router)

    # ---------- 健康 / 状态 ----------

    @app.get("/health")
    async def health() -> dict:
        store_health = await store.health()
        # 数据源健康由运行时写入（避免每次探活触发网络）。
        # D15-14：此前读的 ``work_get("data_source_health")`` 全仓无人写入，
        # 于是恒为 ``{"source": "unknown", "quality": "ok"}`` —— 假健康。
        # 现在 ``_run_monitor`` 每轮把快照的 source/quality 写进 health_state。
        data_source = await store.work_get("data_source_health")
        if not data_source:
            try:
                from kagent.live.health_state import get_data_source

                data_source = get_data_source()
            except Exception:  # noqa: BLE001 - 健康端点不能因读取失败而挂
                data_source = None
        if not data_source:
            data_source = {"source": "unknown", "quality": "ok"}
        # ``pid`` 供 scripts/test_gate.py 判断「data/ 的变化是不是这个常驻后端写的」。
        # 没有它，门禁会把后端的正常写入误判成"测试污染"——实测踩到：
        # 后端在 8000 常驻时跑门禁，每次都报一堆 data/memory、data/cache 被改写，
        # 而真正的原因只是后端脉冲在跑。
        return {"store": store_health, "data_source": data_source,
                "pid": os.getpid()}

    @app.get("/status")
    async def status() -> dict:
        """当前 phase / 仓位 / 风控 / 日期（供状态条）。"""
        return {
            "phase": await store.work_get("current_phase"),
            "current_position": await store.work_get("current_position"),
            "risk_tone": await store.work_get("risk_tone"),
            "trade_date": await store.work_get("trade_date"),
        }

    @app.get("/api/v2/app/mode")
    async def app_mode() -> dict:
        """前后端共享的发行版事实：本地版可配 LLM，云版隐藏并禁用本地改写。"""
        return dict(app.state.app_mode)

    # ---------- D2 事件流 ----------

    @app.get("/sse")
    async def sse(request: Request) -> StreamingResponse:
        last_id = request.query_params.get("Last-Event-ID")
        enable_sse_disconnect_listener(request.scope)
        return StreamingResponse(
            sse_stream(event_bus, last_event_id=last_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",  # 关闭代理缓冲
            },
        )

    # ---------- 回放（只读）----------

    @app.get("/api/review/{date}")
    async def get_review(date: str) -> list[dict]:
        return await store.list_review_cards(date)

    @app.get("/api/plan/{date}")
    async def get_plan(date: str) -> list[dict]:
        return await store.list_scenario_plans(date)

    @app.get("/api/verdicts/{hypothesis_id}")
    async def get_verdicts(hypothesis_id: str) -> list[dict]:
        return await store.list_verdicts(hypothesis_id)

    @app.get("/api/chart/{code}")
    async def get_chart(
        code: str,
        period: str = Query("intraday", description="intraday | daily | weekly"),
    ) -> dict:
        """单只标的盘中图骨架（B3.9 依赖；下游填充 bars/key_levels/verification_marks）。"""
        return {
            "target": {"code": code, "name": ""},
            "period": period,
            "bars": [],
            "key_levels": [],
            "verification_marks": [],
            "sector_role": None,
            "related_conclusions": [],
        }

    # ---------- 人工写（唯一允许的键盘输入，plan §1.2-5）----------

    @app.post("/api/plan/{id}/decision")
    async def plan_decision(id: str, decision: HumanDecision) -> dict:
        """人工确认 / 驳回 / 修改预案（HumanDecision）。"""
        if decision.target != id:
            raise HTTPException(status_code=400,
                                detail=f"target {decision.target!r} 与路径 id {id!r} 不符")
        await store.work_set(f"human_decision:{id}", decision.model_dump())
        return {"ok": True, "published": decision.published,
                "action": decision.action, "target": id}

    @app.post("/api/threshold/{id}/approve")
    async def threshold_approve(id: str, body: ThresholdDecision) -> dict:
        await store.work_set(f"threshold_decision:{id}", body.model_dump())
        return {"ok": True, "action": "approve", "id": id}

    @app.post("/api/threshold/{id}/reject")
    async def threshold_reject(id: str, body: ThresholdDecision) -> dict:
        await store.work_set(f"threshold_decision:{id}", body.model_dump())
        return {"ok": True, "action": "reject", "id": id}

    @app.post("/api/annotations")
    async def create_annotation(body: Annotation) -> dict:
        await store.work_set("annotations", body.model_dump())
        return {"ok": True, "code": body.code}

    # ---------- 云端网关（机器码鉴权 / 充值 / LLM Token 计费）----------
    # 必须在 SPA 回退路由之前注册；否则 /cloud/v1/* 的 GET 会被 /{path:path} 吃掉。
    if cloud:
        from kagent.cloud.gateway import install_cloud

        install_cloud(app)
    if client_cloud:
        from kagent.client_cloud import install_client_cloud_bridge
        from kagent.market_telemetry import install_market_telemetry_middleware

        install_client_cloud_bridge(app)
        install_market_telemetry_middleware(app)

    # ---------- 前端托管（桌面应用单端口，P1-6 自侧枝合并）----------
    # 必须**最后**注册：先让所有 API 路由占位，再做 SPA 回退，否则
    # /{full_path:path} 会把 /api/v2/* 一并吃掉。
    from kagent.paths import is_frozen

    if serve_frontend is None:
        serve_frontend = is_frozen()
    if serve_frontend:
        dist = frontend_dist()
        if dist is not None:
            _mount_frontend(app, dist)
        elif is_frozen():
            import logging

            logging.getLogger("kagent.api").warning(
                "未找到前端构建产物（<bundle>/web/index.html），桌面窗口将无界面可加载")

    return app
