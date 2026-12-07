"""分析可调用的数据工具（tool calling）。

## 为什么现在才放开

v1 时期刻意禁用工具，理由是「本地 3B 小模型对 function calling 驾驭弱，
会陷入工具循环耗尽轮次却出不了结论」。实测确认当前使用的 deepseek-flash
**完整支持 tool calling**（``finish_reason: tool_calls``，参数结构正确），
所以那条理由已不成立。

## 为什么要工具

事实表是**固定快照**：它一次给足"分析通常需要的东西"，但分析过程中会产生
**新的追问**——比如发现"5 日主力与当日方向相反"，就想看"逐日资金明细"；
发现"36.32 是成本区间下沿"，就想看"筹码分布"。
这些用固定事实表覆盖不了，放开工具才能让分析真正深入。

## 安全边界（与全系统口径一致）

- **只读**：所有工具只查数据，绝不产生任何写操作/下单；
- **有界**：单次分析最多 ``max_tool_calls`` 次调用（默认 6），超出即停；
- **指纹去重**：同一工具+同参数重复调用直接返回缓存并提示"已调用过"，
  防止模型原地打转——这是 v1 死循环的直接解药；
- **失败不炸**：任何工具异常都返回结构化错误（含错误码），模型自行决定是否继续。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

# 上限：实测一次分析最多值得查 2 个补充接口。
# 设 6 时模型会把所有工具都查一遍，上下文被撑爆、最后出不了 JSON
# （表现为"模型返回空内容"）。2 次足以补上事实表缺的那块，又不至于淹没结论。
MAX_TOOL_CALLS = 2


@dataclass
class ToolSpec:
    """一个工具的声明。"""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    returns: str = ""

    def to_schema(self) -> dict[str, Any]:
        """转成 OpenAI function-calling schema。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolRun:
    """一次工具执行的记录（写进轨迹）。"""

    name: str
    args: dict[str, Any]
    ok: bool
    latency_ms: int = 0
    result_chars: int = 0
    error: str = ""
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "args": self.args, "ok": self.ok,
                "latency_ms": self.latency_ms, "result_chars": self.result_chars,
                "error": self.error, "cached": self.cached}


@dataclass
class ToolRegistry:
    """工具注册与执行（带指纹去重与次数上限）。"""

    service: Any = None
    max_calls: int = MAX_TOOL_CALLS
    _tools: dict[str, ToolSpec] = field(default_factory=dict)
    _cache: dict[str, str] = field(default_factory=dict)
    runs: list[ToolRun] = field(default_factory=list)

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    @property
    def exhausted(self) -> bool:
        return len(self.runs) >= self.max_calls

    def schemas(self) -> list[dict[str, Any]]:
        return [t.to_schema() for t in self._tools.values()]

    @staticmethod
    def _fingerprint(name: str, args: dict[str, Any]) -> str:
        return f"{name}|{json.dumps(args, ensure_ascii=False, sort_keys=True)}"

    def execute(self, name: str, args: dict[str, Any]) -> str:
        """执行工具，返回**喂回模型**的文本（永远是可解析的 JSON 字符串）。"""
        args = dict(args or {})
        fp = self._fingerprint(name, args)

        # 指纹去重：重复调用直接返回上一次结果，并明确告知（防止原地打转）
        if fp in self._cache:
            self.runs.append(ToolRun(name, args, ok=True, cached=True,
                                     result_chars=len(self._cache[fp])))
            return json.dumps({"cached": True, "note": "该查询已执行过，结果同上",
                               "data": json.loads(self._cache[fp])}, ensure_ascii=False)

        if self.exhausted:
            self.runs.append(ToolRun(name, args, ok=False, error="exceeded_max_calls"))
            return json.dumps({"error": "TOOL_LIMIT",
                               "message": f"已达本次分析工具调用上限（{self.max_calls} 次），"
                                          f"请基于已有信息直接给出结论"},
                              ensure_ascii=False)

        spec = self._tools.get(name)
        if spec is None:
            self.runs.append(ToolRun(name, args, ok=False, error="unknown_tool"))
            return json.dumps({"error": "UNKNOWN_TOOL",
                               "message": f"未知工具 {name}，可用：{list(self._tools)}"},
                              ensure_ascii=False)

        t0 = time.time()
        try:
            data = spec.handler(**args)
            text = json.dumps(data, ensure_ascii=False, default=str)
            ms = int((time.time() - t0) * 1000)
            self._cache[fp] = text
            self.runs.append(ToolRun(name, args, ok=True, latency_ms=ms,
                                     result_chars=len(text)))
            return text
        except TypeError as exc:
            ms = int((time.time() - t0) * 1000)
            self.runs.append(ToolRun(name, args, ok=False, latency_ms=ms,
                                     error=f"参数错误: {exc}"))
            return json.dumps({"error": "BAD_ARGS", "message": str(exc)[:200]},
                              ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - 工具失败让模型自己决定怎么办
            ms = int((time.time() - t0) * 1000)
            msg = f"{type(exc).__name__}: {exc}"
            self.runs.append(ToolRun(name, args, ok=False, latency_ms=ms, error=msg[:200]))
            return json.dumps({"error": "UNHANDLED", "message": msg[:200]},
                              ensure_ascii=False)


# ---------------------------------------------------------------- 默认工具集


def _kline_between(service: Any, code: str, days: int = 30) -> dict:
    """近 N 日 K 线（比事实表更细：含每日涨跌幅与量比）。"""
    stock = service.stock(code)
    bars = (stock.get("kline") or [])[-days:]
    out = []
    prev = None
    for b in bars:
        c = float(b.get("c") or 0)
        chg = round((c / prev - 1) * 100, 2) if prev else 0.0
        out.append({"date": str(b.get("d")), "open": b.get("o"), "high": b.get("h"),
                    "low": b.get("l"), "close": c, "vol": b.get("v"), "chg_pct": chg})
        prev = c
    return {"code": code, "days": len(out), "bars": out}


def _capital_flow_detail(service: Any, code: str) -> dict:
    """资金流明细（当日 + 5 日 + 主力/散户拆分）。"""
    stock = service.stock(code)
    q = stock.get("quote") or {}
    f = stock.get("flow") or {}
    return {
        "code": code,
        "main_net_yi": f.get("main_net_yi", q.get("main_net_yi")),
        "main_net_5d_yi": q.get("main_net_5d_yi"),
        "main_in_yi": f.get("main_in_yi"),
        "main_out_yi": f.get("main_out_yi"),
        "retail_net_yi": f.get("retail_net_yi"),
        "note": "派生口径，仅交叉验证",
    }


def _flow_layers(code: str) -> dict:
    """三层资金数据（openkph）：大单净额序列摘要、买卖力量、委托明细。"""
    from kagent.live.openkph_source import fetch_flow_layers

    fl = fetch_flow_layers(code)
    if not getattr(fl, "available", False):
        return {"available": False, "reason": getattr(fl, "reason", "不可用")}
    # 序列只给关键点（首、峰、谷、尾），避免把上百个点灌进上下文
    pts = fl.dadan or []
    key = {}
    if pts:
        key = {"first": {"t": pts[0].time, "v": pts[0].amount},
               "last": {"t": pts[-1].time, "v": pts[-1].amount}}
    return {
        "available": True,
        "mode": fl.mode,
        "net_now_wan": round(fl.net_now / 1e4, 1),
        "peak_wan": round(fl.net_peak / 1e4, 1),
        "trough_wan": round(fl.net_trough / 1e4, 1),
        "key_points": key,
        "buy_sell_ratio": round(fl.buy_sell_ratio, 2),
        "big_buy": fl.big_buy, "big_sell": fl.big_sell,
        "cancelled_ratio": round(fl.cancelled_ratio, 3),
        "duidao_yi": round(fl.duidao_total / 1e8, 2),
    }


def _chip_profile(service: Any, code: str) -> dict:
    """筹码分布：获利盘、成本区间、峰值。"""
    stock = service.stock(code)
    chip = stock.get("chip") or {}
    return {
        "code": code,
        "profit_ratio": chip.get("profit_ratio"),
        "avg_cost": chip.get("avg_cost"),
        "range90": chip.get("range90"),
        "peak": chip.get("peak"),
        "bars_used": chip.get("bars_used"),
        "method": chip.get("method"),
        "derived": chip.get("derived", True),
    }


def _sector_peers(service: Any, code: str) -> dict:
    """所属板块与同板块个股表现（判断是不是板块共振）。"""
    stock = service.stock(code)
    sec = stock.get("sector") or {}
    return {
        "code": code,
        "industry": sec.get("industry") or [],
        "concepts": (sec.get("concepts") or [])[:8],
        "sector_limit_ups": sec.get("sector_limit_ups"),
        "note": "板块涨停数为所属板块口径，可用于判断共振",
    }


def _limit_ladder(service: Any) -> dict:
    """连板梯队（当日）——判断情绪高度用。

    **必须用传入的 service**：早期实现内部自己 new 了一个 LiveMarketService，
    导致单测打真实网络、也无法注入假数据（测试会偶发失败且变慢）。
    """
    if service is None:
        return {"available": False, "reason": "行情服务不可用"}
    snap = service.market_snapshot()
    rows = [r for r in (snap.get("_rows") or []) if r.get("is_limit_up")]
    return {
        "as_of": snap.get("as_of"),
        "limit_up_n": len(rows),
        "limit_down_n": sum(1 for r in (snap.get("_rows") or []) if r.get("is_limit_down")),
        "up_ratio": (snap.get("breadth") or {}).get("up_ratio"),
        "structure": (snap.get("structure") or {}).get("type"),
        "top_limit_up": [{"code": r["code"], "name": r.get("name"),
                          "chg": r.get("chg")} for r in rows[:10]],
    }


def build_registry(service: Any, code: str) -> ToolRegistry:
    """装配分析可用的工具集（绑定到具体标的）。"""
    reg = ToolRegistry(service=service)

    reg.register(ToolSpec(
        name="get_kline_detail",
        description="获取个股近 N 日日K明细（含每日涨跌幅），用于细看走势结构、"
                    "确认某个形态在更早时候的样子。默认 30 日。",
        parameters={"type": "object", "properties": {
            "days": {"type": "integer", "description": "天数，5-120，默认 30"}},
            "required": []},
        handler=lambda days=30: _kline_between(service, code, max(5, min(120, int(days)))),
        returns="{bars:[{date,open,high,low,close,vol,chg_pct}]}"))

    reg.register(ToolSpec(
        name="get_capital_flow",
        description="获取资金流明细（当日主力净额、5 日主力、主力流入流出、散户净额）。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda: _capital_flow_detail(service, code),
        returns="{main_net_yi,main_net_5d_yi,main_in_yi,...}"))

    reg.register(ToolSpec(
        name="get_flow_layers",
        description="获取三层资金数据：分时大单净额（峰值/谷值/当前）、买卖力量对比、"
                    "大单委托笔数、对倒金额。用于判断资金是吸筹还是出货。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda: _flow_layers(code),
        returns="{mode,net_now_wan,peak_wan,buy_sell_ratio,big_buy,big_sell,duidao_yi}"))

    reg.register(ToolSpec(
        name="get_chip_profile",
        description="获取筹码分布：获利盘比例、平均成本、90% 成本区间、筹码峰。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda: _chip_profile(service, code),
        returns="{profit_ratio,avg_cost,range90,peak}"))

    reg.register(ToolSpec(
        name="get_sector_peers",
        description="获取个股所属行业/概念板块及板块涨停数，用于判断是否板块共振。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda: _sector_peers(service, code),
        returns="{industry,concepts,sector_limit_ups}"))

    reg.register(ToolSpec(
        name="get_market_ladder",
        description="获取当日全市场涨停跌停家数、上涨占比、市场结构类型与涨停前列个股，"
                    "用于判断当前情绪环境。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda: _limit_ladder(service),
        returns="{limit_up_n,limit_down_n,up_ratio,structure,top_limit_up}"))

    return reg


__all__ = [
    "MAX_TOOL_CALLS",
    "ToolRegistry",
    "ToolRun",
    "ToolSpec",
    "build_registry",
]