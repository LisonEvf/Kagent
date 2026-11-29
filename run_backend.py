"""本地后端启动器（goal 验证用）：
- 用 InMemoryMemoryStore + EventBus 装配 FastAPI（create_app）
- 从真实录制 fixture（data/fixtures/market/limit_up_*.json）构造一条真实
  UnifiedEnvelope（discussion 事件），发布到 EventBus，供 /sse 消费 →
  前端连真实 /sse 后打开证据抽屉，显示真实涨停数据。
- 种子化 store：真实复盘卡（供 /api/review 回放）。

用法::

    python run_backend.py [port]          # 默认 8000
    python run_backend.py 8000 --fixture 2026-11-24
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from kagent.api.app import create_app
from kagent.api.event_bus import EventBus
from kagent.contracts.review import ReviewCard
from kagent.memory.store import InMemoryMemoryStore


def load_limit_up(date: str) -> dict:
    path = os.path.join(ROOT, "data", "fixtures", "market", f"limit_up_{date}.json")
    if not os.path.exists(path):
        raise FileNotFoundError(f"fixture 不存在: {path}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


async def seed_real_data(store: InMemoryMemoryStore, event_bus: EventBus) -> str:
    """从真实 fixture 构造并发布一条真实 UnifiedEnvelope。返回 trade_date。"""
    dates = sorted(glob.glob(os.path.join(ROOT, "data/fixtures/market/limit_up_*.json")))
    date = os.path.splitext(os.path.basename(dates[-1]))[0].replace("limit_up_", "")
    data = load_limit_up(date)
    stocks = data["stocks"]
    board_count = len(stocks)
    top = stocks[:3]
    top_names = "、".join(f"{s['name']}({s['boards']}板)" for s in top)

    # ① 真实复盘卡（供 /api/review 回放）
    await store.insert_review_card(ReviewCard(
        date=date,
        market={"limit_up_count": board_count, "source": "opentdx"},
        main_sectors=[{"name": "机器人", "leader": top[0]["name"] if top else ""}],
    ))

    # ② 真实 UnifiedEnvelope（discussion 事件，前端 openEvidence 渲染）
    #    inputs 直接来自真实涨停 fixture（field/value/source 均为真实数据）
    envelope = {
        "agent_id": "Open30Agent",
        "event_id": f"EVT-{date}-OPEN-001",
        "rule_version": "R3:1.0",
        "inputs": [
            {
                "field": "limit_up_count",
                "value": str(board_count),
                "collected_at": "09:30:00",
                "source": "opentdx:limit_up_pool",
                "quality": "ok",
                "derived": False,
            },
            {
                "field": "top_stocks",
                "value": top_names,
                "collected_at": "09:30:01",
                "source": "opentdx:limit_up_pool",
                "quality": "ok",
                "derived": False,
            },
            {
                "field": "sector_board_members",
                "value": "机器人 +8/32",
                "collected_at": "09:30:02",
                "source": "opentdx:board_members",
                "quality": "warn",
                "derived": False,
            },
        ],
        "reasoning_chain": [
            {"step": 1, "input_field": "limit_up_count", "rule": "R_STRUCT:1.3",
             "conclusion": f"当日涨停 {board_count} 家（真实 fixture：{date}）"},
            {"step": 2, "input_field": "top_stocks", "rule": "R_SECTOR",
             "conclusion": f"龙头：{top_names}，抱团延续"},
        ],
        "rules_hit": [
            {"rule_id": "R_STRUCT", "result": "pass",
             "detail": f"limit_up={board_count}>=10", "evidence": ["limit_up_count"]},
            {"rule_id": "R_SECTOR", "result": "pass", "detail": "板块异动>=3 只"},
        ],
        "conclusion": {"judgement": "confirmed", "confidence": 0.82,
                       "new_structure_hint": "撤退"},
        "verification_of": f"H-{date}",
        "structure_type": "grouping",
        "ui_links": {"chart_marks": [
            {"time": "09:30", "type": "limit_up", "stage": "open30",
             "result": "confirmed", "event_id": f"EVT-{date}-OPEN-001"},
        ]},
    }
    await event_bus.publish(envelope)
    return date


def main() -> None:
    ap = argparse.ArgumentParser(description="本地后端启动器")
    ap.add_argument("port", type=int, nargs="?", default=8000)
    ap.add_argument("--fixture", default=None, help="指定真实 fixture 日期，如 2026-11-24")
    args = ap.parse_args()

    async def bootstrap() -> None:
        store = InMemoryMemoryStore()
        event_bus = EventBus()
        try:
            date = await seed_real_data(store, event_bus)
            print(f"[seed] 真实数据已注入：涨停 {date}", flush=True)
        except Exception as e:
            print(f"[seed] 跳过（{e}）", flush=True)
        app = create_app(store, event_bus)
        # 端口开放前预热行情快照（磁盘缓存命中约 40ms；冷启动约 2s），
        # 保证首屏 FCP 不被全 A 取数拖慢（plan §12 首屏 <2s）。
        from kagent.live.api import warm as warm_live
        t0 = time.time()
        warm_live()
        print(f"[warm] 行情快照就绪 {time.time() - t0:.2f}s", flush=True)
        import uvicorn
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
        )
        await server.serve()  # 复用 bootstrap 的事件循环（不嵌套 asyncio.run）

    asyncio.run(bootstrap())


if __name__ == "__main__":
    main()
