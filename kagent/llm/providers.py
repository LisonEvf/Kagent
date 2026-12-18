"""可插拔 LLM Provider（换接口只改环境变量，不改代码）。

三种实现，统一 ``complete(messages, ...) -> ProviderResult``：

| provider | 适用 | 关键配置 |
|---|---|---|
| ``openai``  | 任何 OpenAI 兼容 ``/chat/completions``：DeepSeek、OpenAI、通义、Kimi、SiliconFlow、vLLM、Ollama… | ``LLM_BASE_URL`` + ``LLM_API_KEY`` + ``LLM_MODEL`` |
| ``gateway`` | 既有 pi-ai streamProxy（SSE 契约） | ``LLM_GATEWAY_URL`` + ``LLM_GATEWAY_AUTH_TOKEN`` |
| ``offline`` | 不调用模型，全部走规则模板（默认最安全） | — |

``LLM_PROVIDER=auto`` 时：有 ``LLM_API_KEY`` → openai；否则有网关 URL → gateway；都没有 → offline。

红线（plan §16.1）：provider 只负责「把文本变成文本」，不做任何判定；调用方必须做
schema / 禁止词 / 数字白名单 校验，失败降级为规则模板。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from kagent.config import settings


class ProviderError(RuntimeError):
    """调用失败（网络 / 鉴权 / 形参不支持等）。"""


@dataclass
class ProviderResult:
    text: str
    model: str
    provider: str
    latency_ms: int
    raw: dict[str, Any] = field(default_factory=dict)
    # 工具调用（v3）：模型要求执行的函数。为空表示模型直接给了文本结论。
    # 返回 ``[{id, name, arguments(dict)}]``，由调用方执行后以 role=tool 回灌。
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # D11-28：推理模型的「思考过程」与输出预算统计。
    # 真实案例：ornith（本地 gguf 推理模型）max_tokens=16 也要 60s，
    # 且 content 为空、reasoning_content 占满预算 → 调用方看到的永远是「空输出 → 降级模板」。
    reasoning_text: str = ""
    finish_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 扩展标记：比如 ``tools_unsupported=True`` 表示端点明确拒绝 tools 参数。
    # 调用方据此**降级到纯文本 JSON 模式**，而不是把这次失败算成模型的问题。
    flags: dict[str, Any] = field(default_factory=dict)

    @property
    def tools_unsupported(self) -> bool:
        """端点是否明确表示不支持 tools / 函数调用。"""
        return bool(self.flags.get("tools_unsupported"))

    @property
    def empty_content(self) -> bool:
        """模型返回了 200 但 content 为空（推理模型把预算全花在 reasoning 上）。

        注意：请求了工具调用时 content 本就为空（模型把话都放在 tool_calls 里），
        所以有 tool_calls 时不算"空内容"。
        """
        if self.tool_calls:
            return False
        return not (self.text or "").strip()

    @property
    def truncated(self) -> bool:
        """被 max_tokens 截断（推理模型的典型失败：思考没写完就到顶）。"""
        return self.finish_reason == "length"


class LLMProvider(Protocol):
    name: str
    model: str

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
    ) -> ProviderResult: ...


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def _is_reasoning_model(model: str) -> bool:
    """按模型名判断是否为「推理模型」（会先产出 thinking，再给 content）。

    覆盖常见家族：DeepSeek-R1 / QwQ / QVQ / *-thinking / *-reasoner / o1 / o3 / o4。
    本地 gguf 也可能**没有任何特征词**（本项目实测的 ``ornith`` 就是），
    所以这里只做「能识别就识别」，真正的兜底靠 :func:`classify_failure`。
    """
    m = (model or "").lower()
    return any(tag in m for tag in (
        "r1", "reasoner", "reasoning", "thinking", "qwq", "qvq",
        "/o1", "/o3", "/o4", "o1-", "o3-", "o4-",
    ))


def classify_failure(result: "ProviderResult") -> str | None:
    """给一次「HTTP 200 但结果不可用」归类，返回机器可读的失败码。

    D11-28：这是「配了 LLM 却总走模板」的核心诊断。旧实现只看到
    ``text == ""`` → 判 JSON 失败 → 降级模板，**把最关键的线索丢了**
    （模型其实答了，只是把预算花在 reasoning_content 上）。

    :return: ``None`` 表示可用；否则为下列之一

        - ``EMPTY_CONTENT``：content 为空（常见于推理模型预算不足）
        - ``TRUNCATED``：finish_reason=length，输出被截断
        - ``REASONING_ONLY``：content 空但 reasoning 有内容 —— 明确的推理模型
    """
    if not result.empty_content:
        return None
    if (result.reasoning_text or "").strip():
        return "REASONING_ONLY"
    if result.truncated:
        return "TRUNCATED"
    return "EMPTY_CONTENT"


def strip_code_fence(text: str) -> str:
    """去掉模型爱加的 ```json 围栏。"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = _FENCE.sub("", t)
    return t.strip()


class OpenAICompatibleProvider:
    """OpenAI 兼容 Chat Completions。

    ``base_url`` 可以写 ``https://api.deepseek.com``、``https://api.deepseek.com/v1``
    或完整的 ``.../chat/completions``；本类会自动补全。
    """

    name = "openai"

    def __init__(
        self, base_url: str, api_key: str, model: str, timeout: float = 20.0, *,
        http_client: Any | None = None,
    ) -> None:
        if not base_url:
            raise ProviderError("OpenAI 兼容 provider 需要 LLM_BASE_URL")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        # 可选的调用方共享 HTTP 客户端（云端 CLIProxyAPI 适配用它复用连接池；
        # 普通调用不传 → 保持原有「每请求一个 Client」的行为）。
        self._http_client = http_client

    def _endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _models_endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        return f"{base}/models"

    def list_models(self) -> list[dict]:
        """GET /models（OpenAI 兼容）：返回可用模型 id 列表。

        llama.cpp / vLLM / Ollama / DeepSeek / SiliconFlow 都实现了这个端点；
        个别网关没有该接口时抛 ``ProviderError``，由调用方提示手动填写。
        """
        import httpx

        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            with httpx.Client(timeout=min(self.timeout, 15.0)) as client:
                resp = client.get(self._models_endpoint(), headers=headers)
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.name} GET /models HTTP {exc.response.status_code}: {exc.response.text[:160]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} GET /models 网络错误: {exc}") from exc
        except ValueError as exc:
            raise ProviderError(f"{self.name} GET /models 返回非 JSON") from exc

        items = body.get("data") if isinstance(body, dict) else None
        if items is None and isinstance(body, dict):
            items = body.get("models")
        out: list[dict] = []
        for m in items or []:
            if isinstance(m, str):
                mid, owner = m, ""
            elif isinstance(m, dict):
                mid = m.get("id") or m.get("name") or m.get("model")
                owner = m.get("owned_by") or m.get("owner") or ""
            else:
                continue
            if mid:
                out.append({"id": str(mid), "owned_by": str(owner)})
        out.sort(key=lambda x: x["id"])
        return out

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
        tools: list[dict] | None = None,
        tool_choice: str | None = None,
    ) -> ProviderResult:
        import httpx

        use_model = model or self.model
        payload: dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        # tools 与 json_object 通常互斥：OpenAI 兼容端点在同时给两者时行为不一致
        # （有的报错、有的忽略 tools）。请求工具调用时就不强制 JSON 模式，
        # 由调用方在拿到最终文本后再抽取 JSON。
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        # D11-28：带 enable_thinking 的服务（Qwen3 / 部分 vLLM）支持直接关思考；
        # 推理模型写叙述根本不需要思考过程，关掉能省一个数量级的 token。
        if _is_reasoning_model(use_model):
            payload["enable_thinking"] = False

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        start = time.time()
        read_timeout = max(float(self.timeout or 20.0), 5.0)
        timeout_cfg = httpx.Timeout(read_timeout, connect=10.0)
        client = self._http_client
        owns_client = client is None
        if client is None:
            client = httpx.Client(timeout=timeout_cfg)
        # 共享 client 的默认 timeout 不是按请求配置的，需要在每次 post 上显式给；
        # 自有 client 仍走原来的构造时 timeout，保持测试里的简化 fake client 兼容。
        post_timeout: dict[str, Any] = {} if owns_client else {"timeout": timeout_cfg}
        try:
            # D11-28：**不再无条件把读超时抬到 90s**。
            # 旧实现 ``read_timeout = max(self.timeout, 90.0)`` 让「配置 20s」的
            # 用户实际等 90s，而慢模型仍然超时 —— 配置形同虚设，问题被掩盖。
            # 现在：读超时 = 配置值（下限 5s），连接超时固定 10s。
            resp = client.post(
                self._endpoint(), json=payload, headers=headers, **post_timeout
            )
            # 部分兼容实现不支持这些扩展参数 → 去掉后重试一次
            retryable = (
                resp.status_code == 400
                and (("response_format" in resp.text and json_mode)
                     or "enable_thinking" in resp.text)
            )
            if retryable:
                payload.pop("response_format", None)
                payload.pop("enable_thinking", None)
                resp = client.post(
                    self._endpoint(), json=payload, headers=headers, **post_timeout
                )

            # P2 降级：端点明确拒绝 tools / 函数调用。
            # 不把这次当成"模型失败"，而是降级成纯文本 JSON 模式再问一次——
            # 否则一个不支持 tools 的网关会让所有分析都降级到规则模板。
            flags: dict[str, Any] = {}
            if resp.status_code in (400, 404, 422, 501) and tools:
                low = resp.text.lower()
                if any(k in low for k in ("tool", "function", "unsupported", "not support")):
                    flags["tools_unsupported"] = True
                    payload.pop("tools", None)
                    payload.pop("tool_choice", None)
                    # 撤掉工具后恢复 JSON 模式（之前为了兼容 tools 主动关掉了它）
                    if json_mode:
                        payload["response_format"] = {"type": "json_object"}
                    resp = client.post(
                        self._endpoint(), json=payload, headers=headers, **post_timeout
                    )
            resp.raise_for_status()
            body = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"{self.name} 超时（{read_timeout:g}s）：模型未在预算内返回。"
                f"本地慢模型请调大 llm_request_timeout_s，或改用更快的模型"
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.name} HTTP {exc.response.status_code}: {exc.response.text[:200]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} 网络错误: {exc}") from exc
        except ValueError as exc:
            raise ProviderError(f"{self.name} 返回非 JSON") from exc
        finally:
            if owns_client:
                exit_fn = getattr(client, "__exit__", None)
                if callable(exit_fn):
                    exit_fn(None, None, None)
                else:
                    client.close()

        try:
            choice = body["choices"][0]
            message = choice["message"]
            text = message.get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} 响应结构异常: {str(body)[:200]}") from exc

        # 工具调用：模型可能要求执行函数而不是直接回答
        tool_calls: list[dict[str, Any]] = []
        for tc in (message.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            except json.JSONDecodeError:
                args = {}
            tool_calls.append({
                "id": str(tc.get("id") or ""),
                "name": str(fn.get("name") or ""),
                "arguments": args,
                "raw_arguments": raw_args if isinstance(raw_args, str) else "",
            })

        usage = body.get("usage") or {}
        # D11-28：把「思考过程 / 结束原因 / token 用量」原样带回去——
        # 调用方据此才能判断「是模型不行」还是「预算不够」。
        reasoning = (
            message.get("reasoning_content")
            or message.get("reasoning")
            or (choice.get("message") or {}).get("thinking")
            or ""
        )
        return ProviderResult(
            text=strip_code_fence(text or ""),
            model=str(body.get("model") or use_model),
            provider=self.name,
            latency_ms=int((time.time() - start) * 1000),
            raw={"usage": usage, "finish_reason": choice.get("finish_reason")},
            reasoning_text=str(reasoning or ""),
            finish_reason=str(choice.get("finish_reason") or ""),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            tool_calls=tool_calls,
            flags=flags,
        )


class GatewayProvider:
    """pi-ai streamProxy（SSE）适配。"""

    name = "gateway"

    def __init__(self, base_url: str, auth_token: str, model: str, timeout: float = 60.0) -> None:
        from kagent.llm.gateway import StreamProxyClient

        self._client = StreamProxyClient(base_url, auth_token, timeout)
        self.model = model

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
    ) -> ProviderResult:
        start = time.time()
        try:
            text = self._client.complete(
                model or self.model,
                messages,
                {"temperature": temperature, "max_tokens": max_tokens,
                 "response_format": {"type": "json_object"}} if json_mode else {"temperature": temperature},
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"gateway 调用失败: {exc}") from exc
        return ProviderResult(
            text=strip_code_fence(text),
            model=model or self.model,
            provider=self.name,
            latency_ms=int((time.time() - start) * 1000),
        )


    def list_models(self) -> list[dict]:
        raise ProviderError("gateway 暂不支持模型列表，请手动填写模型名")


class OfflineProvider:
    """离线：明确失败，让调用方走规则模板（不伪造 LLM 输出）。"""

    name = "offline"

    def __init__(self, model: str = "") -> None:
        self.model = model

    def complete(self, *args: Any, **kwargs: Any) -> ProviderResult:  # noqa: D401
        raise ProviderError("LLM_PROVIDER=offline：未配置模型，使用规则模板")

    def list_models(self) -> list[dict]:
        return []


def _build_provider_unmetered(cfg=None) -> LLMProvider:
    """按配置构建 provider。

    ``cfg`` 默认取全局 settings；测试可传任意带同名属性的对象。

    D11-28「硬核开关」：``llm_strict=True`` 时**绝不静默降级**——
    配置了模型就必须真的用上，任何「退回 offline」都直接抛 ``ProviderError``。
    旧行为是 ``except ProviderError: return OfflineProvider(model)``，
    于是 base_url 写错也只会安静地走模板，用户永远不知道发生了什么。
    """
    cfg = cfg or settings
    kind = (getattr(cfg, "llm_provider", "auto") or "auto").lower()
    model = getattr(cfg, "llm_model", "") or getattr(cfg, "llm_default_model", "") or "deepseek-chat"
    base = getattr(cfg, "llm_base_url", "") or ""
    key = getattr(cfg, "llm_api_key", "") or ""
    timeout = float(getattr(cfg, "llm_request_timeout_s", 20.0) or 20.0)
    strict = bool(getattr(cfg, "llm_strict", False))

    if kind == "auto":
        if key:
            kind = "openai"
        elif getattr(cfg, "llm_gateway_url", ""):
            kind = "gateway"
        else:
            kind = "offline"

    if kind == "openai":
        try:
            return OpenAICompatibleProvider(
                base, key, model, timeout,
                http_client=getattr(cfg, "llm_http_client", None),
            )
        except ProviderError as exc:
            if strict:
                raise ProviderError(
                    f"LLM 严格模式：provider 构建失败 → {exc}。"
                    f"检查 llm_base_url / llm_api_key，或关闭 llm_strict 以允许降级"
                ) from exc
            return OfflineProvider(model)
    if kind == "gateway":
        return GatewayProvider(getattr(cfg, "llm_gateway_url", ""),
                               getattr(cfg, "llm_gateway_auth_token", ""), model, timeout)
    if strict and kind == "offline":
        raise ProviderError(
            "LLM 严格模式：当前 provider=offline（未配置 base_url / api_key）。"
            "要么补全配置，要么关闭 llm_strict"
        )
    return OfflineProvider(model)


def build_provider(cfg=None) -> LLMProvider:
    """按配置构建 provider；云端请求上下文内再包一层 Token 计费代理。

    ``_build_provider_unmetered`` 是原来的实现。计费层只在有机器会话
    ContextVar 时才套上（:func:`kagent.cloud.metering.wrap_provider`），
    因此本地开发/单测看到的仍是原始 provider 类型。
    """
    provider = _build_provider_unmetered(cfg)
    try:
        from kagent.cloud.metering import wrap_provider

        return wrap_provider(provider)
    except Exception:  # noqa: BLE001 - 计费模块不可用不得阻断 LLM 调用
        return provider


def describe(provider: LLMProvider) -> dict:
    """前端/日志展示用的 provider 摘要（不含密钥）。"""
    return {
        "provider": provider.name,
        "model": getattr(provider, "model", ""),
        "base_url": getattr(provider, "base_url", "") or "",
        "configured": provider.name != "offline",
    }
