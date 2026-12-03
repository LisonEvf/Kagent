"""``live/`` 层拆出模块之间的共享可变状态（D11-08）。

## 它解决什么

``live/api.py`` 拆成 ``api_llm.py`` / ``api_portfolio_input.py`` 之后，端点函数仍要用到
缓存 dict、叙述缓存、分析器句柄这些**模块级可变对象**。如果子模块直接
``from kagent.live.api import _cache``，就形成「api → 子模块 → api」的循环导入。

所以把这些对象**搬到这里**（单向依赖：api → 子模块 → api_state），
所有引用方拿到的是**同一个对象**：

- ``_cache`` / ``_narrative`` / ``_narrative_fail``：dict，跨模块共享内容变更；
- ``_analyst``：可能被重新赋值的句柄，统一通过 :func:`get_analyst` /
  :func:`set_analyst` 访问，避免「A 模块换了实例、B 模块还拿旧的」。

## 边界

只放**被多个模块共享**的可变状态；只被 ``api.py`` 自己用的状态留在原处。
"""

from __future__ import annotations

from typing import Any

# 响应缓存：键 → (写入时间, 值)。同一个 dict 被 api.py 与子模块共同使用。
_cache: dict[str, tuple[float, dict]] = {}

# 叙述缓存：key -> (fields, meta)；失败冷却记录
_narrative: dict = {}
_narrative_fail: dict = {}

# 分阶段分析器（可能被 LLM 配置热切换时重新赋值）
_analyst: Any = None


def get_analyst() -> Any:
    return _analyst


def set_analyst(value: Any) -> None:
    global _analyst
    _analyst = value