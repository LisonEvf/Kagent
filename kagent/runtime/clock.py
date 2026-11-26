"""时钟抽象（plan T0-5）。

``Clock.now()`` 返回当前时间（可 ``freeze()`` 冻结到固定时刻），
``Clock.today()`` 返回当日日期（Asia/Shanghai），
``Clock.ttl_until_next_0830()`` 返回到次日 8:30 的剩余时间（供 Redis 工作记忆 TTL）。

测试用 ``freeze()`` 冻结时钟、``unfreeze()`` 恢复实时。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_TZ = ZoneInfo("Asia/Shanghai")
_0830 = timedelta(hours=8, minutes=30)


class Clock:
    """可冻结时钟（测试用 freeze 冻结到固定时刻）。"""

    _now: datetime | None = None

    @classmethod
    def now(cls) -> datetime:
        """当前时间（Asia/Shanghai）；冻结时返回冻结时刻。"""
        return cls._now if cls._now is not None else datetime.now(_TZ)

    @classmethod
    def today(cls) -> str:
        """当日日期 ``YYYY-MM-DD``。"""
        return cls.now().strftime("%Y-%m-%d")

    @classmethod
    def freeze(cls, ts: datetime | None = None) -> None:
        """冻结时钟到固定时刻（缺省=冻结到“现在”）。"""
        cls._now = ts or datetime.now(_TZ)

    @classmethod
    def unfreeze(cls) -> None:
        """恢复实时时钟。"""
        cls._now = None

    @classmethod
    def ttl_until_next_0830(cls) -> timedelta:
        """到次日 8:30 的剩余时间（Redis 工作记忆 TTL）。

        若当前时刻已过当日 8:30，则目标为次日 8:30。
        """
        now = cls.now()
        next_0830 = datetime(now.year, now.month, now.day) + _0830
        if now >= next_0830:
            next_0830 += timedelta(days=1)
        return next_0830 - now
