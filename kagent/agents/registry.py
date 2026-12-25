"""LEGACY 旧 LangGraph 依赖注册表（D11-06）；不属于 live 主链。

## 状态

本注册表服务于 ``kagent.agents.orchestrator`` 的旧节点图。当前 live API
（bootstrap/action/pulse/decision_audit/prediction_ledger）**不调用这里的
Agent 类**；这里的名字是旧运行路径的依赖标签，不是实时多 Agent 团队。
保留是为了不破坏旧编排与迁移测试，不应再向 UI 暴露为“当前 Agent”。

## 原说明

Agent 依赖注册表（D11-06）：把「节点函数内部临时 import」收口到一处装配。

## 问题

旧实现里 ``orchestrator`` 的每个节点都在函数体里 ``from kagent.agents.review import
ReviewAgent``（全仓 88 处函数内导入），是为了切断 ``orchestrator ↔ agents`` 的
循环依赖。代价是：

1. **导入错误只会在运行时暴露** —— 拼错模块名、改名漏改，测试跑到那个节点才炸；
2. **静态分析看不见这些依赖** —— ruff 的 TID 规则、IDE 的跳转、依赖图生成全部失明；
3. **每个节点各自偷偷 new 一个 Agent** —— 想换实现（如测试替身、灰度新 Agent）
   必须去改节点代码。

## 做法

用一个**显式注册表**持有「节点 → Agent 工厂」，在 ``build_graph(registry=...)``
时一次性装配：

    registry = AgentRegistry()                 # 默认：真实 Agent
    graph = build_graph(registry)              # 生产
    graph = build_graph(AgentRegistry.overrides({"ReviewAgent": Fake}))  # 测试

模块之间的**顶层 import 仍然存在循环风险**，所以 :class:`AgentRegistry` 的默认工厂
保持惰性（``_lazy``）：**只有在第一次取用某个 Agent 时才导入该模块**。
这样既拿到了「集中装配 + 可替换」的好处，又不会在 import 期触发环。

## 边界

注册表只负责「谁来做」，不负责「做什么」；节点逻辑与状态读写不变。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# 节点名 → (模块路径, 类名)。新增 Agent 时只需在这里登记一行。
_SPECS: dict[str, tuple[str, str]] = {
    "ReviewAgent": ("kagent.agents.review", "ReviewAgent"),
    "PlanAgent": ("kagent.agents.plan", "PlanAgent"),
    "PreMarketAgent": ("kagent.agents.premarket", "PreMarketAgent"),
    "AuctionAgent": ("kagent.agents.auction", "AuctionAgent"),
    "Open30Agent": ("kagent.agents.open30", "Open30Agent"),
    "IntradaySentinel": ("kagent.agents.sentinel", "IntradaySentinel"),
    "TTradingAgent": ("kagent.agents.t_trading", "TTradingAgent"),
    "RiskAgent": ("kagent.agents.risk", "RiskAgent"),
    "JournalAgent": ("kagent.agents.journal", "JournalAgent"),
    "FlowAgent": ("kagent.agents.flow", "FlowAgent"),
}

# 工具/纯函数类依赖（不是 Agent，但同样被节点在运行时取用）
_UTIL_SPECS: dict[str, tuple[str, str]] = {
    "build_action_summary": ("kagent.metrics.action_builder", "build_action_summary"),
    "force_pending_on_degraded": ("kagent.rules.quality_gate", "force_pending_on_degraded"),
    "get_dedup": ("kagent.agents.event_dedup", "get_dedup"),
    "recheck_open30_result": ("kagent.agents.conflict", "recheck_open30_result"),
    "resolve_fact_conflict": ("kagent.agents.conflict", "resolve_fact_conflict"),
    "BadgeProjection": ("kagent.agents.badge", "BadgeProjection"),
    "BadgeMachine": ("kagent.agents.badge", "BadgeMachine"),
}


def modules() -> list[str]:
    """注册表里引用到的全部模块名（去重、保序）。

    用途：打包（PyInstaller）时静态分析看不到 ``importlib.import_module`` 的
    字符串参数，必须由打包配置把这些模块显式列进 ``hiddenimports``；
    与其在 ``.spec`` 里手抄一份、等着它和注册表漂移，不如让打包脚本
    **从这里取** —— 注册表加一行，打包自动跟上。

    （来自 ``feat/win-desktop-package`` 侧枝，随桌面版一起合入 main。）
    """
    seen: dict[str, None] = {}
    for module_name, _attr in (*_SPECS.values(), *_UTIL_SPECS.values()):
        seen.setdefault(module_name, None)
    return list(seen)


class AgentRegistry:
    """节点依赖的注册表：显式装配、可替换、惰性导入。

    :param overrides: ``{"ReviewAgent": SomeClass}`` —— 显式覆盖（测试替身/灰度）。
    """

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        self._overrides: dict[str, Any] = dict(overrides or {})
        self._cache: dict[str, Any] = {}
        self.resolve_log: list[str] = []   # 供测试断言「谁被真的取用了」

    # ---- 构造 ----
    @classmethod
    def overrides(cls, mapping: dict[str, Any]) -> AgentRegistry:
        """便捷构造：带覆盖的注册表（测试用）。"""
        return cls(overrides=mapping)

    # ---- 取用 ----
    def get(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """取一个 Agent/工具实例。

        语义（保持一致，避免"有时构造有时不构造"的歧义）：

        - **传了构造参数**（``*args`` / ``**kwargs``）→ 每次都调用构造函数，得到新实例；
        - **没传参数** → 返回**类本身**，由调用方自己 ``SomeAgent()``。这样节点的
          写法 ``reg.get("ReviewAgent")()`` 读起来与 ``ReviewAgent()`` 完全一致，
          且类本身可以缓存。
        - 覆盖值可以是类，也可以是**实例**（实例直接返回，便于注入已配置的替身）。
        """
        self.resolve_log.append(name)
        if name in self._overrides:
            ov = self._overrides[name]
            if args or kwargs:
                return ov(*args, **kwargs)
            return self._cache.setdefault(name, ov)
        if name in self._cache:
            target = self._cache[name]
        else:
            target = self._import_for(name)
            self._cache[name] = target
        if args or kwargs:
            return target(*args, **kwargs)
        return target

    @staticmethod
    def _import_for(name: str) -> Any:
        spec = _SPECS.get(name) or _UTIL_SPECS.get(name)
        if spec is None:
            raise KeyError(f"未注册的 Agent 依赖：{name}（见 kagent/agents/registry.py）")
        module_name, attr = spec
        import importlib

        module = importlib.import_module(module_name)
        return getattr(module, attr)

    # ---- 自检 ----
    @staticmethod
    def known() -> list[str]:
        return sorted({*_SPECS, *_UTIL_SPECS})

    def selfcheck(self) -> list[str]:
        """尝试解析全部注册项，返回解析失败的 ``名字 → 原因`` 列表。

        这是「导入错误只在运行时暴露」的正面解药：**一条测试就能覆盖全部
        依赖是否可导入**，不必等跑到那个节点。
        """
        errors: list[str] = []
        for name in self.known():
            try:
                self._import_for(name)
            except Exception as exc:  # noqa: BLE001 - 自检需要把失败收集起来
                errors.append(f"{name}: {type(exc).__name__}: {exc}")
        return errors


def make_resolver(name: str, registry: AgentRegistry) -> Callable[..., Any]:
    """生成一个「取该类/实例」的绑定函数（节点里可直接当类名用）。

        build = make_resolver("ReviewAgent", reg)
        agent = build()          # 等价于 ReviewAgent()

    ``functools.partial(reg.get, name)`` 的语义与之相同，本函数只是省掉 ``*args``
    的歧义（``reg.get("X")()`` 一步到位），并提供更可读的名字。
    """

    def _resolve(*args: Any, **kwargs: Any) -> Any:
        obj = registry.get(name, *args, **kwargs)
        return obj() if isinstance(obj, type) and not (args or kwargs) else obj

    _resolve.__name__ = f"resolve_{name}"
    return _resolve


def default_registry() -> AgentRegistry:
    """进程级默认注册表（生产路径用）。"""
    return AgentRegistry()


_override_factory: Callable[[], dict[str, Any]] | None = None


def set_override_factory(factory: Callable[[], dict[str, Any]] | None) -> None:
    """安装一个「全局覆盖工厂」（测试/灰度用）；``None`` 恢复默认。"""
    global _override_factory
    _override_factory = factory


def build_default() -> AgentRegistry:
    """按全局覆盖工厂构建注册表（``build_graph()`` 未显式传 registry 时使用）。"""
    if _override_factory is None:
        return default_registry()
    return AgentRegistry(overrides=_override_factory())
