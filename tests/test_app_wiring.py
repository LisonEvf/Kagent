"""create_app 的依赖装配：路由与 lifespan（调度器/闭环）必须共用同一 store。"""

from fastapi.testclient import TestClient

from kagent.api.app import create_app
from kagent.api.event_bus import EventBus
from kagent.memory.store import InMemoryMemoryStore


def test_create_app_exposes_injected_store_and_bus_on_state():
    store = InMemoryMemoryStore()
    bus = EventBus()
    app = create_app(store, bus, serve_frontend=False)
    # lifespan 创建 TradeScheduler 时读的是 app.state.store；缺了这个赋值，
    # 调度器会拿到 None → 幂等标记丢、journal 写进临时 store。
    assert app.state.store is store
    assert app.state.event_bus is bus


def test_test_mode_lifespan_does_not_start_background_workers(monkeypatch):
    monkeypatch.setenv("KAGENT_API_TEST_MODE", "1")
    app = create_app(InMemoryMemoryStore(), EventBus(), serve_frontend=False)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        # 测试模式不启动行情预热/监控线程/调度器，避免单测触网和留下后台线程。
        assert getattr(app.state, "trade_scheduler", None) is None
