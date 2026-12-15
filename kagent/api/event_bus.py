"""兼容 shim（D15-14）：实现已下沉到 :mod:`kagent.runtime.event_bus`。

``runtime/`` 此前反向 import ``kagent.api.event_bus``（调度器 → 接口层）。
现在实现搬到 ``kagent/runtime/event_bus.py``，这里只做再导出，保证旧
``from kagent.api.event_bus import EventBus`` 的调用方（测试/外部）不破。
"""

from __future__ import annotations

from kagent.runtime.event_bus import EventBus

__all__ = ["EventBus"]
