"""LLM 网关客户端（plan §16.2 / checkpoint pi-ai streamProxy 契约）。

经 pi-ai HTTP 网关调用：POST ``{model, context, options}`` 到 ``/api/stream``，
返回 SSE 事件流；解析 ``ProxyAssistantMessageEvent`` 事件拿回完整文本。

网关实现留后期；本模块在网关不可用时回退到 :class:`FallbackLLMProvider`，
保证 Phase 0 可离线跑通。
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass

# ---------------------------------------------------------------- 探测缓存
#
# ## 为什么需要
#
# ``build_provider`` 每次调用都要 ``GET {base_url}/health`` 探测一次。而调用方常常
# 在**每次构造**时都调一次：
#
# - ``LLMClient.__init__`` → ``build_provider``：``PreMarketAgent.__init__`` 里的
#   ``self.llm = llm or LLMClient()``，状态机每跑一个节点就 new 一个；
# - 网关没起时 httpx 要等满 3s 超时。实测单次 invoke 里 4 次探测吃掉了 **16.2s**
#   （占全部耗时的 92%），而真正的图计算只有约 1.1s。
#
# ## 设计
#
# - **成功探测**缓存 ``PROBE_OK_TTL``（10 分钟）：网关正常时不该每节点都探一次；
# - **失败探测**缓存 ``PROBE_FAIL_TTL``（默认 30s）：不能永久记住失败，否则网关
#   后启动就再也接不上了。这个窗口兼顾「别在一天里反复等 3s」与「网关恢复后能自愈」；
# - 两次 TTL 都可用环境变量覆盖；``reset_probe_cache()`` 供测试与 UI「重新测试连接」用。
#
# 缓存键包含 ``base_url``：换网关地址不能命中上一个地址的结论。

PROBE_OK_TTL = float(
    os.environ.get("LLM_GATEWAY_PROBE_OK_TTL", "600") or 600
)
PROBE_FAIL_TTL = float(
    os.environ.get("LLM_GATEWAY_PROBE_FAIL_TTL", "30") or 30
)

_probe_lock = threading.Lock()
# base_url -> (是否可用, 判定时刻 monotonic)
_probe_cache: dict[str, tuple[bool, float]] = {}


def reset_probe_cache() -> None:
    """清空网关探测缓存（测试用；UI「重新测试连接」也应调它）。"""
    with _probe_lock:
        _probe_cache.clear()


def _probe_gateway(base_url: str, timeout: float = 3.0) -> bool:
    """探测网关心跳；结果按 TTL 缓存，避免每个节点都等一次超时。"""
    key = base_url.rstrip("/")
    now = time.monotonic()
    with _probe_lock:
        hit = _probe_cache.get(key)
        if hit is not None:
            ok, at = hit
            ttl = PROBE_OK_TTL if ok else PROBE_FAIL_TTL
            if now - at < ttl:
                return ok

    import httpx

    try:
        with httpx.Client(timeout=timeout) as client:
            client.get(f"{key}/health")
        ok = True
    except Exception:  # noqa: BLE001 - 网关不可用即回退
        ok = False

    with _probe_lock:
        _probe_cache[key] = (ok, time.monotonic())
    return ok

@dataclass
class StreamChunk:
    """SSE 单块事件。"""

    event: str
    data: str
    raw: str


def _iter_sse(text: str):
    """解析 SSE 文本为 StreamChunk 列表。"""
    current_event = "message"
    buffer = ""
    for line in text.splitlines():
        line = line.rstrip("\r")
        if line.startswith("data:"):
            payload = line[5:].lstrip()
            if payload == "[DONE]":
                continue
            buffer += payload
            try:
                obj = json.loads(buffer)
                event = obj.get("event", current_event)
                data = obj.get("data", obj)
                yield StreamChunk(event=event, data=json.dumps(data, ensure_ascii=False), raw=buffer)
                current_event = event
                buffer = ""
            except json.JSONDecodeError:
                # 多块拼接，继续累积
                continue
        elif line.startswith("event:"):
            current_event = line[6:].strip()
    if buffer:
        try:
            obj = json.loads(buffer)
            yield StreamChunk(event=current_event, data=json.dumps(obj, ensure_ascii=False), raw=buffer)
        except json.JSONDecodeError:
            pass


class StreamProxyClient:
    """pi-ai streamProxy HTTP 网关客户端。

    契约：POST {model, context, options} -> /api/stream，SSE 事件流。
    """

    def __init__(self, base_url: str, auth_token: str = "", timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth_token = auth_token
        self.timeout = timeout

    def stream(self, model: str, context: list[dict], options: dict):
        """调用网关 SSE 流，yield StreamChunk。"""
        import httpx

        payload = {"model": model, "context": context, "options": options}
        headers = {"Content-Type": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"

        url = f"{self.base_url}/api/stream"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            yield from _iter_sse(resp.text)

    def complete(self, model: str, context: list[dict], options: dict) -> str:
        """合并 SSE 流为完整文本（提取 assistant 消息内容）。"""
        parts: list[str] = []
        for chunk in self.stream(model, context, options):
            if chunk.event in ("assistant", "message", "ProxyAssistantMessageEvent"):
                parts.append(self._extract_content(chunk))
        return "".join(parts)

    @staticmethod
    def _extract_content(chunk: StreamChunk) -> str:
        """从 SSE data 提取文本内容。"""
        try:
            data = json.loads(chunk.data)
        except json.JSONDecodeError:
            return chunk.data
        # 常见结构：{content: "..."} 或 {message: {content: "..."}} 或 {delta: "..."}
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            for key in ("content", "delta", "text", "message"):
                if key in data:
                    sub = data[key]
                    if isinstance(sub, str):
                        return sub
                    if isinstance(sub, dict) and "content" in sub:
                        return sub["content"]
        return ""


class FallbackLLMProvider:
    """无网关时的离线降级：返回结构化占位文本（JSON 字符串）。

    用于 Phase 0 离线测试；不产生真实 LLM 输出。
    """

    def complete(self, model: str, context: list[dict], options: dict) -> str:
        last = context[-1] if context else {}
        role = last.get("role", "user")
        preview = str(last.get("content", ""))[:80]
        return json.dumps(
            {
                "note": "fallback: pi-ai 网关不可用，返回占位输出",
                "role": role,
                "saw": preview,
                "model": model,
            },
            ensure_ascii=False,
        )


def build_provider(base_url: str, auth_token: str, timeout: float = 60.0):
    """按网关可用性构建 provider。网关 URL 为空或探测失败则回退离线。

    探测走 :func:`_probe_gateway` 的 TTL 缓存：网关没起时，**同一次请求里
    反复 new 客户端不再各等 3s 超时**（实测 4 次 → 16.2s 的那条耗时就是这里）。
    """
    if not base_url:
        return FallbackLLMProvider()
    if _probe_gateway(base_url):
        return StreamProxyClient(base_url, auth_token, timeout)
    return FallbackLLMProvider()
