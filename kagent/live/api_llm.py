"""LLM 接入配置路由（从 live/api.py 拆出，D11-08）。

## 为什么是本模块 + 显式 router

端点与 ``live/api.py`` 共享同一批模块级对象，而这些对象会被测试用
``monkeypatch.setattr(live_api, ...)`` 替换。为了让注入继续生效，本模块通过
``from kagent.live import api as _api`` **延迟访问**可变绑定，而不是在 import 期
固化引用；同时把端点注册到本模块自己的 router 上（由 ``live/api.py`` 负责挂载）。

## 边界

- 不下单、不接券商；写操作只落本地 JSON；
- 任何写操作都会让 ``action`` / ``bootstrap`` 缓存失效（计划依赖持仓与回单）。
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from kagent.llm import settings_store
from kagent.live.narrator import get_narrator

router_llm = APIRouter(prefix="/api/v2", tags=["llm-config"])

# 延迟访问 live/api.py 的模块级可变绑定（monkeypatch 友好）
from kagent.live import api as _api  # noqa: E402


def __getattr__(name: str):
    """把本模块里未定义的名字转发到 ``kagent.live.api``（供 ``from kagent.live.api_llm import X`` 用）。"""
    if name.startswith("_"):
        return getattr(_api, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ⚠️ 函数体内的全局查找走的是本模块 ``__dict__``，**不经过** 模块级 ``__getattr__``。
# 因此被端点直接使用的共享对象必须在这里显式绑定。它们是同一个 dict / 同一个 list
# 的**引用**（不是副本），所以 ``_cache.pop(...)`` 对 ``live/api.py`` 同样生效。
from kagent.live.api_state import _cache, _narrative, _narrative_fail  # noqa: E402
from kagent.live.api_state import get_analyst  # noqa: E402
from kagent.live.api import get_service  # noqa: E402
from kagent.live.api import _bootstrap, _schedule_enrich  # noqa: E402

class LlmConfigBody(BaseModel):
    """UI「模型接入」提交体。api_key 留空 = 保持原值。"""

    provider: str = Field("offline", description="openai | gateway | offline | auto")
    base_url: str = ""
    api_key: str = ""
    clear_api_key: bool = False
    model: str = ""
    gateway_url: str = ""
    gateway_token: str = ""
    temperature: float | None = None
    timeout_s: float | None = None
    max_tokens: int | None = None


def _reset_llm_runtime() -> None:
    """热切换：重建 narrator / 阶段分析 / 单票分析 / 轮动观察 + 清空缓存。"""
    from kagent.live.narrator import reset_narrator

    reset_narrator()
    _narrative.clear()
    _narrative_fail.clear()
    _cache.pop("bootstrap", None)
    # Fix #4: LLM 配置变更后重建 PhaseAnalyst 的 provider，否则仍走模板
    global _analyst
    if get_analyst() is not None:
        try:
            get_analyst().reload_provider()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api_llm:74', exc, kind="degraded")
    # 单票分析、轮动观察各自持有进程级单例 provider/预算快照；不重建就会
    # 继续用旧模型和旧 max_tokens，直到重启进程。
    try:
        from kagent.live import stock_analyst as _stock_analyst

        _stock_analyst.get_analyst().reload_provider()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api_llm:80', exc, kind="degraded")
    try:
        from kagent.live.rotation import reset_rotation_analyst

        reset_rotation_analyst()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api_llm:86', exc, kind="degraded")


@router_llm.get("/llm/config")
def llm_get_config() -> dict:
    """当前 LLM 配置（key 已掩码）+ 前端预设。"""
    return {
        "config": settings_store.public_config(),
        "narrator": get_narrator().describe(),
        "presets": settings_store.PRESETS,
    }


@router_llm.put("/llm/config")
def llm_set_config(body: LlmConfigBody) -> dict:
    payload = body.model_dump()
    try:
        merged = settings_store.apply_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _reset_llm_runtime()
    return {
        "ok": True,
        "config": settings_store.public_config(),
        "narrator": get_narrator().describe(),
        "effective": {k: merged[k] for k in ("llm_provider", "llm_base_url", "llm_model")},
    }


class LlmModelsBody(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None


@router_llm.post("/llm/models")
def llm_models(body: LlmModelsBody) -> dict:
    """按当前（或表单里未保存的）配置拉取可用模型列表（OpenAI 兼容 GET /models）。"""
    from kagent.llm.providers import ProviderError, build_provider

    payload = {
        "provider": body.provider or "",
        "base_url": body.base_url or "",
        "api_key": body.api_key or "",
        "model": body.model or "",
    }
    try:
        merged = settings_store.merge_payload(payload, require_model=False)
    except ValueError as exc:
        return {"ok": False, "models": [], "error": str(exc)}

    provider = build_provider(SimpleNamespace(**merged))
    if provider.name == "offline":
        return {"ok": False, "models": [], "error": "当前是 offline，未配置模型", "provider": "offline"}
    t0 = time.time()
    try:
        models = provider.list_models()
    except ProviderError as exc:
        return {"ok": False, "models": [], "provider": provider.name,
                "error": str(exc), "latency_ms": int((time.time() - t0) * 1000)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "models": [], "provider": provider.name,
                "error": f"{type(exc).__name__}: {exc}",
                "latency_ms": int((time.time() - t0) * 1000)}
    return {
        "ok": True,
        "provider": provider.name,
        "models": models,
        "count": len(models),
        "latency_ms": int((time.time() - t0) * 1000),
        "endpoint": getattr(provider, "_models_endpoint", lambda: "")(),
    }


@router_llm.post("/llm/test")
def llm_test(body: LlmConfigBody) -> dict:
    """用当前表单（未保存）试连通：发一条 16 token 的极短请求。"""
    from kagent.llm.providers import ProviderError, build_provider, classify_failure

    try:
        merged = settings_store.merge_payload(body.model_dump())
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    provider = build_provider(SimpleNamespace(**merged))
    if provider.name == "offline":
        return {"ok": False, "error": "当前是 offline，未配置模型"}
    try:
        res = provider.complete(
            [{"role": "user", "content": "只回复两个字：可用"}],
            temperature=0.0, max_tokens=16, json_mode=False,
        )
    except ProviderError as exc:
        return {"ok": False, "provider": provider.name, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "provider": provider.name, "error": f"{type(exc).__name__}: {exc}"}
    failure = classify_failure(res) or ("TRUNCATED" if res.truncated else None)
    if failure:
        detail = {
            "EMPTY_CONTENT": "模型返回空内容",
            "TRUNCATED": "输出被 max_tokens 截断",
            "REASONING_ONLY": "推理模型把预算用在思考过程，content 为空",
        }.get(failure, failure)
        return {
            "ok": False, "provider": res.provider, "model": res.model,
            "latency_ms": res.latency_ms, "failure": failure,
            "finish_reason": res.finish_reason,
            "error": f"模型返回不可用输出（{failure}）：{detail}",
        }
    return {
        "ok": True,
        "provider": res.provider,
        "model": res.model,
        "latency_ms": res.latency_ms,
        "sample": (res.text or "")[:120],
    }


@router_llm.post("/llm/reset")
def llm_reset() -> dict:
    """恢复环境变量默认（删除运行时覆盖文件）。"""
    settings_store.reset_to_env()
    _reset_llm_runtime()
    return {"ok": True, "config": settings_store.public_config(),
            "narrator": get_narrator().describe()}


@router_llm.post("/llm/regenerate")
def llm_regenerate() -> dict:
    """立即用新配置重算今天的叙述（后台跑，不阻塞）。"""
    # Fix #4: regenerate 时也重建 analyst provider（可能由 saveLlm 触发但未经 _reset_llm_runtime）
    global _analyst
    if get_analyst() is not None:
        try:
            get_analyst().reload_provider()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api_llm:200', exc, kind="degraded")
    snap = get_service().market_snapshot()
    _narrative.clear()
    _narrative_fail.clear()
    _cache.pop("bootstrap", None)
    payload = _bootstrap(snap)
    # 用户显式要求 → 绕过午休降频（force=True）
    _schedule_enrich(snap, payload["judgements"], force=True)
    return {"ok": True, "scheduled": get_narrator().enabled()}
