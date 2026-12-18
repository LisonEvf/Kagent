"""多源上游 LLM：列表校验 / 脱敏 / 路由构建。

「中转站」不绑定某一个上游：管理台可以配多条 OpenAI 兼容（或 pi-ai gateway）
来源，按 ``priority`` 升序逐个尝试；某一条构建失败、网络失败、HTTP 4xx/5xx
或 timeout 就自动切下一条，只有最后成功的那次用量才扣机器 Token。

列表为空时回退旧的单源 ``settings_store`` 配置（升级兼容）。第一次
``create_cloud_app()`` 启动时如果旧配置有效，会把它迁移成一条来源。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

_ALLOWED_PROVIDERS = ("openai", "gateway")


def mask_secret(value: str) -> str:
    """与 settings_store.mask_key 一致的展示用掩码（不暴露完整 key）。"""
    key = str(value or "")
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:3]}****{key[-4:]}"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def normalize_source_payload(payload: dict, existing: dict | None = None) -> dict:
    """把管理台提交 / 存储行的 dict 校验成可落库的字段（保留旧 key 语义）。"""
    existing = existing or {}
    name = _text(payload.get("name", existing.get("name", "")))
    if not name:
        raise ValueError("来源名称不能为空")
    if len(name) > 60:
        raise ValueError("来源名称不能超过 60 个字符")

    provider = _text(payload.get("provider", existing.get("provider", "openai"))).lower() or "openai"
    if provider not in _ALLOWED_PROVIDERS:
        raise ValueError("provider 必须是 openai（OpenAI 兼容）或 gateway（pi-ai/SSE）")

    def keep_or_clear(field: str, clear_field: str) -> str:
        if bool(payload.get(clear_field, False)):
            return ""
        raw = payload.get(field)
        if raw is None or _text(raw) == "":
            return _text(existing.get(field, ""))
        return _text(raw)

    api_key = keep_or_clear("api_key", "clear_api_key")
    gateway_token = keep_or_clear("gateway_token", "clear_gateway_token")
    base_url = _text(payload.get("base_url", existing.get("base_url", ""))).rstrip("/")
    gateway_url = _text(payload.get("gateway_url", existing.get("gateway_url", ""))).rstrip("/")
    model = _text(payload.get("model", existing.get("model", "")))
    if not model:
        raise ValueError("模型不能为空")
    if provider == "openai":
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("OpenAI 兼容来源的 Base URL 必须以 http:// 或 https:// 开头")
    else:
        if not gateway_url.startswith(("http://", "https://")):
            raise ValueError("gateway 来源的 Gateway URL 必须以 http:// 或 https:// 开头")

    raw_timeout = payload.get("timeout_s")
    if raw_timeout is None or raw_timeout == "":
        raw_timeout = existing.get("timeout_s", 20.0)
    try:
        timeout_s = float(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_s 必须是数字") from exc
    if not (3 <= timeout_s <= 600):
        raise ValueError("timeout_s 需在 3~600 之间")

    raw_priority = payload.get("priority")
    if raw_priority is None or raw_priority == "":
        raw_priority = existing.get("priority", 100)
    try:
        priority = int(raw_priority)
    except (TypeError, ValueError) as exc:
        raise ValueError("priority 必须是整数") from exc
    if not (0 <= priority <= 10000):
        raise ValueError("priority 需在 0~10000 之间")

    if "enabled" in payload:
        enabled = bool(payload.get("enabled"))
    else:
        enabled = bool(int(existing.get("enabled", 1)))

    return {
        "name": name,
        "provider": provider,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "gateway_url": gateway_url,
        "gateway_token": gateway_token,
        "timeout_s": timeout_s,
        "enabled": enabled,
        "priority": priority,
    }


def public_source(row: dict) -> dict:
    """API / admin overview 用：不返回明文 key / token。"""
    row = row or {}
    return {
        "id": int(row.get("id") or 0),
        "name": str(row.get("name") or ""),
        "provider": str(row.get("provider") or ""),
        "base_url": str(row.get("base_url") or ""),
        "model": str(row.get("model") or ""),
        "gateway_url": str(row.get("gateway_url") or ""),
        "timeout_s": float(row.get("timeout_s") or 20.0),
        "enabled": bool(int(row.get("enabled") or 0)),
        "priority": int(row.get("priority") or 0),
        "has_api_key": bool(row.get("api_key")),
        "api_key_masked": mask_secret(row.get("api_key") or ""),
        "has_gateway_token": bool(row.get("gateway_token")),
        "gateway_token_masked": mask_secret(row.get("gateway_token") or ""),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def source_cfg(row: dict) -> SimpleNamespace:
    """从一行 llm_sources 构造 providers.build_provider 能吃的 cfg。"""
    return SimpleNamespace(
        llm_provider=str(row.get("provider") or "openai"),
        llm_base_url=str(row.get("base_url") or ""),
        llm_api_key=str(row.get("api_key") or ""),
        llm_model=str(row.get("model") or ""),
        llm_gateway_url=str(row.get("gateway_url") or ""),
        llm_gateway_auth_token=str(row.get("gateway_token") or ""),
        llm_request_timeout_s=float(row.get("timeout_s") or 20.0),
        llm_strict=True,
    )


def legacy_candidate() -> tuple[str, SimpleNamespace] | None:
    """旧 ``settings_store`` 单源配置 → 候选（仅 sources 表为空时兜底）。"""
    try:
        from kagent.llm import settings_store

        eff = settings_store.effective()
    except Exception:  # noqa: BLE001
        return None
    kind = str(getattr(eff, "llm_provider", "offline") or "offline").lower()
    if kind == "auto":
        if getattr(eff, "llm_api_key", ""):
            kind = "openai"
        elif getattr(eff, "llm_gateway_url", ""):
            kind = "gateway"
    if kind == "openai" and not getattr(eff, "llm_base_url", ""):
        return None
    if kind == "gateway" and not getattr(eff, "llm_gateway_url", ""):
        return None
    if kind not in _ALLOWED_PROVIDERS:
        return None
    return ("旧单源配置", SimpleNamespace(
        llm_provider=kind,
        llm_base_url=str(getattr(eff, "llm_base_url", "") or ""),
        llm_api_key=str(getattr(eff, "llm_api_key", "") or ""),
        llm_model=str(getattr(eff, "llm_model", "") or "deepseek-chat"),
        llm_gateway_url=str(getattr(eff, "llm_gateway_url", "") or ""),
        llm_gateway_auth_token=str(getattr(eff, "llm_gateway_auth_token", "") or ""),
        llm_request_timeout_s=float(getattr(eff, "llm_request_timeout_s", 300.0) or 20.0),
        llm_strict=True,
    ))


def route_candidates(store=None) -> list[tuple[str, SimpleNamespace]]:
    """本次请求按顺序要尝试的 (name, cfg)。

    * ``llm_sources`` 有行：只用 enabled 行（全部禁用 = 没可用来源，不回退旧配置）。
    * 没有任何来源行：回退旧单源 ``settings_store`` 配置。
    """
    if store is None:
        try:
            from . import metering

            store = metering.get_store()
        except Exception:  # noqa: BLE001
            store = None
    if store is not None:
        rows = store.list_llm_sources()
        if rows:
            out: list[tuple[str, SimpleNamespace]] = []
            for row in rows:
                if not int(row.get("enabled") or 0):
                    continue
                out.append((str(row.get("name") or f"来源 #{row.get('id')}"), source_cfg(row)))
            return out
    legacy = legacy_candidate()
    return [legacy] if legacy else []


def seed_sources_from_legacy(store) -> bool:
    """迁移：llm_sources 表为空且旧单源配置有效 → 写成 priority=100 的来源。"""
    if store.list_llm_sources():
        return False
    cand = legacy_candidate()
    if cand is None:
        return False
    _name, cfg = cand
    store.create_llm_source(
        name="默认上游（旧配置迁移）",
        provider=cfg.llm_provider,
        base_url=cfg.llm_base_url,
        api_key=cfg.llm_api_key,
        model=cfg.llm_model,
        gateway_url=cfg.llm_gateway_url,
        gateway_token=cfg.llm_gateway_auth_token,
        timeout_s=cfg.llm_request_timeout_s,
        enabled=True,
        priority=100,
    )
    return True


__all__ = [
    "legacy_candidate",
    "mask_secret",
    "normalize_source_payload",
    "public_source",
    "route_candidates",
    "seed_sources_from_legacy",
    "source_cfg",
]
