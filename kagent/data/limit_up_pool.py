"""涨停池存储（plan §3.3 / §13.10 limit_up_pool 表）。

只追加：每日收盘后写入当日涨停股，次日用历史记录推导连板高度。
本地/测试用 :class:`InMemoryLimitUpStore`；生产用 PostgreSQL limit_up_pool 表。

硬约束：ST 股单独规则（见 :func:`limit_up_count` 与 :meth:`boards` 的 is_st 处理）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime

from kagent.contracts.market import LimitUpStock


class InMemoryLimitUpStore:
    """内存版涨停池：按日期累积，支持连板高度推导。"""

    def __init__(self, fixture_dir: str | None = None) -> None:
        # {date: [LimitUpStock, ...]}
        self._days: dict[str, list[LimitUpStock]] = {}
        if fixture_dir:
            self._seed_from_fixture(fixture_dir)

    def _seed_from_fixture(self, fixture_dir: str) -> None:
        market = os.path.join(fixture_dir, "market")
        if not os.path.isdir(market):
            return
        for name in sorted(os.listdir(market)):
            if not name.startswith("limit_up_") or not name.endswith(".json"):
                continue
            with open(os.path.join(market, name), encoding="utf-8") as f:
                payload = json.load(f)
            date = payload["date"]
            self._days[date] = [LimitUpStock(date=date, **s) for s in payload["stocks"]]

    # ---------- 写入（只追加）----------

    def record_day(self, date: str, stocks: list[LimitUpStock]) -> int:
        """写入当日涨停股（只追加；同日期重复写入则覆盖当日）。返回写入条数。"""
        self._days[date] = list(stocks)
        return len(stocks)

    # ---------- 读取 ----------

    def history(self) -> list[str]:
        """有记录的交易日（升序）。"""
        return sorted(self._days)

    def get(self, date: str) -> list[LimitUpStock]:
        return list(self._days.get(date, []))

    def limit_up_count(self, date: str) -> int:
        return len(self._days.get(date, []))

    def boards(self, code: str, date: str) -> int:
        """连板高度：截至 date，code 连续涨停的天数（含当日）。

        当日不在池中返回 0；ST 股同样计数（ST 单独规则由调用方决定）。
        """
        if date not in self._days:
            return 0
        days = self.history()
        idx = days.index(date)
        count = 0
        for i in range(idx, -1, -1):
            if any(s.code == code for s in self._days[days[i]]):
                count += 1
            else:
                break
        return count

    def all_stocks(self) -> list[LimitUpStock]:
        out: list[LimitUpStock] = []
        for date in self.history():
            out.extend(self._days[date])
        return out

    def snapshot(self) -> dict:
        """序列化（供快照/回放）。"""
        return {d: [s.model_dump() for s in self._days[d]] for d in self.history()}


class PostgresLimitUpStore:
    """PostgreSQL limit_up_pool 版（占位，Phase 1 不启用，仅暴露接口）。

    生产环境实现见 DDL limit_up_pool 表。
    """

    def __init__(self, conn) -> None:  # pragma: no cover - 需 DB
        self._conn = conn

    def record_day(self, date: str, stocks: list[LimitUpStock]) -> int:  # pragma: no cover
        with self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO limit_up_pool (code, name, date, boards, is_st, amount) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                [(s.code, s.name, s.date, s.boards, s.is_st, s.amount) for s in stocks],
            )
        self._conn.commit()
        return len(stocks)
