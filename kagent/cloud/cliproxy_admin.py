"""CLIProxyAPI v8 Management API：管理 OpenAI 兼容上游（source of truth = CLIProxyAPI）。

Kagent 的 ``/admin`` 不再把 CLIProxyAPI 模式下的上游"藏起来"：这里通过 CLIProxyAPI
的 ``/v8/management/config``（ETag / If-Match 乐观锁）直接读写其
``api-keys.openai-compatibility`` 列表。没有本地镜像，所以：

- 管理台保存 → 立即写入 CLIProxyAPI（它会热更新运行中的上游池）
- 直接在 CLIProxyAPI 的 ``/management.html`` 或 config.yaml 修改 → 下次读取即可见

受保护的操作：
    list            GET  /cloud/v1/admin/cliproxy/upstreams
    detail          GET  /cloud/v1/admin/cliproxy/upstreams/{index}
    create          POST /cloud/v1/admin/cliproxy/upstreams
    update          PUT  /cloud/v1/admin/cliproxy/upstreams/{index}
    delete          DELETE /cloud/v1/admin/cliproxy/upstreams/{index}
    import          POST /cloud/v1/admin/cliproxy/upstreams/import
    export          GET  /cloud/v1/admin/cliproxy/upstreams/export

需要 ``KAGENT_CLIPROXY_MANAGEMENT_KEY``，等于 CLIProxyAPI 配置的
``management.secret-key``（不是客户端访问 key，也不是上游 API key）。
"""

from __future__ import annotations

import copy
import logging
import os
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from . import cliproxy
from .llm_sources import mask_secret as cliproxy_mask

LOGGER = logging.getLogger("kagent.cloud.cliproxy_admin")

_UNSET = object()


class ManagementError(RuntimeError):
    """CLIProxyAPI management 请求失败；``status_code`` 可直接给 FastAPI 用。"""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


def management_key() -> str:
    return os.environ.get("KAGENT_CLIPROXY_MANAGEMENT_KEY", "").strip()


def management_url() -> str:
    """CLIProxyAPI 的 management API 根（从 OpenAI 根去掉 ``/v1`` 后加 /v8/management）。"""
    base = cliproxy.base_url()
    if not base:
        return ""
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    path = path.rstrip("/") + "/v8/management"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def is_configured() -> bool:
    return cliproxy.is_enabled() and bool(management_key())


def _error_text(resp) -> str:
    try:
        doc = resp.json()
        if isinstance(doc, dict):
            return str(doc.get("message") or doc.get("error") or doc)[:300]
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults

        _faults.record("silent.cloud.cliproxy_admin.body", exc, kind="degraded")
    return str(getattr(resp, "text", "") or "")[:300]


def _call(
    method: str, path: str, *, body: Any = _UNSET, etag: str | None = None, timeout: float = 20.0,
):
    if not cliproxy.is_enabled():
        raise ManagementError("未启用 CLIProxyAPI 模式（请设置 KAGENT_CLIPROXY_URL）", 409)
    if not management_key():
        raise ManagementError(
            "未配置 KAGENT_CLIPROXY_MANAGEMENT_KEY：请填入 CLIProxyAPI 配置的 "
            "management.secret-key 后再管理上游"
        )
    headers = {"Authorization": f"Bearer {management_key()}"}
    if etag:
        headers["If-Match"] = etag
    kwargs: dict[str, Any] = {"headers": headers, "timeout": timeout}
    if body is not _UNSET:
        kwargs["json"] = body
    try:
        resp = cliproxy.shared_client().request(
            method, management_url() + path, **kwargs
        )
    except Exception as exc:  # noqa: BLE001
        raise ManagementError(f"CLIProxyAPI management 请求失败：{exc}", 502) from exc

    if resp.status_code in (409, 412):
        raise ManagementError("CLIProxyAPI 配置刚被修改（ETag 冲突），请刷新后重试", 409)
    if resp.status_code in (401, 403):
        raise ManagementError("CLIProxyAPI management 密钥无效或没有权限", 502)
    if resp.status_code >= 400:
        raise ManagementError(
            f"CLIProxyAPI management HTTP {resp.status_code}: {_error_text(resp)}", 502
        )
    return resp


def _api_key_entries(entry: dict) -> list:
    keys = entry.get("keys")
    if not isinstance(keys, list):
        keys = entry.get("api-key-entries")
    return keys if isinstance(keys, list) else []


def _read_upstreams() -> tuple[list[dict], str]:
    # 用整份 config 的 GET（ETag = 整个配置文件的 hash）；没有
    # openai-compatibility 时不会 404。写入仍走路径 PATCH/PUT。
    resp = _call("GET", "/config")
    doc = resp.json()
    api_keys = doc.get("api-keys") if isinstance(doc, dict) else None
    arr = api_keys.get("openai-compatibility") if isinstance(api_keys, dict) else None
    if arr is None:
        arr = []
    if not isinstance(arr, list):
        raise ManagementError("CLIProxyAPI config 的 api-keys.openai-compatibility 不是列表")
    return copy.deepcopy(arr), str(resp.headers.get("etag") or "")


def _write_upstreams(entries: list[dict], etag: str) -> None:
    _call("PUT", "/config/api-keys/openai-compatibility", body=entries, etag=etag or None)


def _mutate(fn: Callable[[list[dict]], list[dict]], *, retries: int = 3) -> list[dict]:
    """读-改-写（带 If-Match）；遇到 409/412 重读一次再重放。"""
    last: ManagementError | None = None
    for _ in range(max(1, retries)):
        entries, etag = _read_upstreams()
        new_entries = fn(copy.deepcopy(entries))
        try:
            _write_upstreams(new_entries, etag)
            return new_entries
        except ManagementError as exc:
            if exc.status_code != 409:
                raise
            last = exc
    raise last or ManagementError("CLIProxyAPI 配置写入冲突", 409)


# ---------------------------------------------------------------- public views


def public_upstream(entry: dict, index: int) -> dict:
    """给管理台列表/表格的视图；不包含明文 key。"""
    keys = _api_key_entries(entry)
    models = entry.get("models") if isinstance(entry.get("models"), list) else []
    first_key = str((keys[0] or {}).get("api-key") or "") if keys and isinstance(keys[0], dict) else ""
    return {
        "index": int(index),
        "name": str(entry.get("name") or ""),
        "base_url": str(entry.get("base-url") or ""),
        "priority": int(entry.get("priority") or 0),
        "prefix": str(entry.get("prefix") or ""),
        "enabled": not bool(entry.get("disabled")),
        "model": " / ".join(
            str(m.get("alias") or m.get("name") or "") for m in models if isinstance(m, dict)
        ),
        "models": [
            {"name": str(m.get("name") or ""), "alias": str(m.get("alias") or "")}
            for m in models if isinstance(m, dict)
        ],
        "key_count": len(keys),
        "has_api_key": bool(keys),
        "api_key_masked": cliproxy_mask(first_key),
        "key_masks": [
            cliproxy_mask(str(k.get("api-key") or "")) for k in keys if isinstance(k, dict)
        ],
        "connection_pool": bool(
            isinstance(entry.get("connection-pool"), dict)
            and entry["connection-pool"].get("enabled", True)
        ),
    }


def normalize_upstream(payload: Any) -> dict:
    """校验/规范化一个 CLIProxyAPI openai-compatibility 条目，保留未知字段。"""
    if not isinstance(payload, dict):
        raise ManagementError("来源必须是 JSON 对象", 400)
    entry = copy.deepcopy(payload)
    # v8 config JSON 会返回 keys；官方 config 也接受 api-key-entries 别名。
    if "keys" not in entry and isinstance(entry.get("api-key-entries"), list):
        entry["keys"] = entry.pop("api-key-entries")
    entry["name"] = str(entry.get("name") or "").strip()
    entry["base-url"] = str(entry.get("base-url") or "").strip()
    if not entry["name"]:
        raise ManagementError("name 不能为空", 400)
    if not entry["base-url"]:
        raise ManagementError("base-url 不能为空", 400)
    keys = entry.get("keys")
    if not isinstance(keys, list) or not keys:
        raise ManagementError("至少要有一个 keys[].api-key", 400)
    cleaned_keys: list = []
    for key in keys:
        if not isinstance(key, dict) or not str(key.get("api-key") or "").strip():
            raise ManagementError("keys[].api-key 不能为空", 400)
        key = dict(key)
        key.pop("auth_index", None)  # 仅 GET 时由 CLIProxyAPI 计算，不能回写
        key["api-key"] = str(key.get("api-key") or "").strip()
        cleaned_keys.append(key)
    entry["keys"] = cleaned_keys
    models = entry.get("models")
    if models is None:
        models = []
    if not isinstance(models, list):
        raise ManagementError("models 必须是数组", 400)
    cleaned_models = []
    for model in models:
        if not isinstance(model, dict) or not str(model.get("name") or "").strip():
            raise ManagementError("models[].name 不能为空", 400)
        model = dict(model)
        model["name"] = str(model.get("name") or "").strip()
        model["alias"] = str(model.get("alias") or "").strip()
        cleaned_models.append(model)
    entry["models"] = cleaned_models
    return entry


def list_upstreams() -> dict:
    entries, _etag = _read_upstreams()
    return {
        "ok": True,
        "mode": "cliproxy",
        "model": cliproxy.resolve_model(),
        "sources": [public_upstream(e, i) for i, e in enumerate(entries)],
    }


def get_upstream(index: int) -> dict:
    entries, _etag = _read_upstreams()
    if index < 0 or index >= len(entries):
        raise ManagementError("CLIProxyAPI 上游来源不存在", 404)
    return {"ok": True, "index": index, "source": entries[index]}


def add_upstream(payload: Any) -> dict:
    entry = normalize_upstream(payload)

    def updater(entries: list[dict]) -> list[dict]:
        if any(str(e.get("name") or "") == entry["name"] for e in entries):
            raise ManagementError(f"已有同名 CLIProxyAPI 上游来源：{entry['name']}", 400)
        entries.append(entry)
        return entries

    entries = _mutate(updater)
    idx = next(i for i, e in enumerate(entries) if str(e.get("name") or "") == entry["name"])
    return {"ok": True, "index": idx, "source": public_upstream(entries[idx], idx)}


def update_upstream(index: int, payload: Any) -> dict:
    entry = normalize_upstream(payload)

    def updater(entries: list[dict]) -> list[dict]:
        if index < 0 or index >= len(entries):
            raise ManagementError("CLIProxyAPI 上游来源不存在", 404)
        for i, old in enumerate(entries):
            if i != index and str(old.get("name") or "") == entry["name"]:
                raise ManagementError(f"已有同名 CLIProxyAPI 上游来源：{entry['name']}", 400)
        entries[index] = entry
        return entries

    entries = _mutate(updater)
    return {"ok": True, "index": index, "source": public_upstream(entries[index], index)}


def delete_upstream(index: int) -> dict:
    def updater(entries: list[dict]) -> list[dict]:
        if index < 0 or index >= len(entries):
            raise ManagementError("CLIProxyAPI 上游来源不存在", 404)
        out = entries[:index] + entries[index + 1:]
        return out

    _mutate(updater)
    return {"ok": True, "deleted": index}


def export_upstreams(*, include_secrets: bool = False) -> dict:
    entries, _etag = _read_upstreams()
    out: list[dict] = []
    for entry in entries:
        e = copy.deepcopy(entry)
        for key in _api_key_entries(e):
            if isinstance(key, dict):
                key.pop("auth_index", None)
                if not include_secrets and key.get("api-key"):
                    key["api-key"] = cliproxy_mask(str(key.get("api-key") or ""))
        out.append(e)
    return {
        "version": 1,
        "provider": "cliproxyapi",
        "secrets_included": bool(include_secrets),
        "sources": out,
    }


def import_upstreams(payload: Any, *, mode: str = "merge") -> dict:
    """导入裸数组或导出封套。``merge`` 按 name 覆盖同名，``replace`` 全量替换。"""
    if isinstance(payload, dict):
        payload = payload.get("sources")
    if not isinstance(payload, list):
        raise ManagementError("导入 JSON 必须是数组，或包含 sources 数组的导出封套", 400)
    incoming = [normalize_upstream(x) for x in payload]
    names = [str(x["name"]) for x in incoming]
    if len(names) != len(set(names)):
        raise ManagementError("导入数据里有重复 name", 400)
    mode = (mode or "merge").strip().lower()
    if mode not in ("merge", "replace"):
        raise ManagementError("mode 只能是 merge 或 replace", 400)

    def updater(entries: list[dict]) -> list[dict]:
        if mode == "replace":
            return incoming
        out = list(entries)
        by_name = {str(e.get("name") or ""): i for i, e in enumerate(out)}
        for e in incoming:
            if e["name"] in by_name:
                out[by_name[e["name"]]] = e
            else:
                out.append(e)
                by_name[e["name"]] = len(out) - 1
        return out

    entries = _mutate(updater)
    return {
        "ok": True,
        "mode": mode,
        "imported": len(incoming),
        "total": len(entries),
        "sources": [public_upstream(e, i) for i, e in enumerate(entries)],
    }


__all__ = [
    "ManagementError",
    "add_upstream",
    "delete_upstream",
    "export_upstreams",
    "get_upstream",
    "import_upstreams",
    "is_configured",
    "list_upstreams",
    "management_key",
    "management_url",
    "normalize_upstream",
    "public_upstream",
    "update_upstream",
]
