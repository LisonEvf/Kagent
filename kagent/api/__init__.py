"""D1/D2 运行时：API（FastAPI）+ SSE 事件流（plan §5.1 / §5.2）。

- :func:`create_app` —— 装配 FastAPI 应用（store + event_bus）。
- :class:`EventBus` —— 进程内发布/订阅（D2 事件源）。
- :func:`sse_stream` / :func:`format_sse_event` —— SSE 流与序列化。
"""

from __future__ import annotations

from .app import create_app
from .event_bus import EventBus
from .sse import format_sse_event, sse_stream, sse_type

__all__ = [
    "create_app",
    "EventBus",
    "sse_stream",
    "format_sse_event",
    "sse_type",
]
