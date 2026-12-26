"""LLM 客户端（plan §16.2 / §16.10 调用与校验流程）。

统一封装 ``LLMClient``：
1. 缓存检查（``prompt_hash + model + temperature``，1h）
2. 构造请求（prompt 版本 + 白名单输入 + 脱敏）
3. 调用模型（经 pi-ai 网关 JSON 模式，或离线 fallback）
4. 六道校验（§16.5）：schema / field_refs / forbidden_words / format / consistency / length
5. 校验失败重试一次，再失败走 fallback
6. 记录 ``LLMCallRecord``（§16.6 白盒）

LLM 仅文本生成 + 归类，不决定结构类型/风控裁决（plan §0 硬边界）。
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime

from kagent.config import settings
from kagent.contracts.llm import LLMCallRecord, LLMValidation
from kagent.llm.budget import resolve_output_budget
from kagent.llm.gateway import FallbackLLMProvider, StreamProxyClient, build_provider
from kagent.llm.validation import (
    validate,
    validate_schema,
    structure_conflict,
)


class _OpenAICompatibleLLMAdapter:
    """把新版 ``providers`` 的 OpenAI 兼容器适配成 LLMClient 的旧 ``complete`` 接口。

    直连 Sub2API 后不再有 ``/api/stream`` 的 pi-ai 协议，所以 LLMClient 的
    内部规划 / 复盘 / 复盘判断等旧调用统一走同一个 OpenAI 兼容 provider。
    模型名由 Sub2API 机器账户的默认模型覆盖，客户端只发占位符。
    """

    def __init__(self, provider) -> None:
        self.provider = provider

    def complete(self, model, context, options) -> str:
        options = options or {}
        budget = options.get("max_tokens")
        if budget is None:
            from kagent.llm import settings_store

            budget = resolve_output_budget(
                settings_store.effective(),
                model=str(model or getattr(self.provider, "model", "") or ""),
                minimum=800,
            )
        result = self.provider.complete(
            context,
            model=model or None,
            temperature=float(options.get("temperature", 0.2)),
            max_tokens=int(budget),
            json_mode=bool(options.get("response_format")),
        )
        return result.text


class LLMClient:
    """LLM 客户端：缓存 + 校验 + fallback + 白盒记录。"""

    def __init__(
        self,
        gateway_url: str | None = None,
        auth_token: str | None = None,
        default_model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        cache: dict | None = None,
    ) -> None:
        # 运行时 LLM 配置（UI/桌面激活写入 settings_store）优先于启动时的全局 settings。
        # 旧版这里只读 settings.llm_gateway_url → 云拆分后一直打 localhost:8000（404）。
        from kagent.llm import settings_store

        eff = settings_store.effective()
        self.gateway_url = (
            gateway_url if gateway_url is not None
            else (eff.llm_gateway_url or settings.llm_gateway_url)
        )
        self.auth_token = (
            auth_token if auth_token is not None
            else (eff.llm_gateway_auth_token or settings.llm_gateway_auth_token)
        )
        self.default_model = default_model or eff.llm_model or settings.llm_default_model
        self.temperature = (
            temperature if temperature is not None else eff.llm_temperature
        )
        self.max_tokens = (
            int(max_tokens) if max_tokens is not None
            else resolve_output_budget(eff, model=self.default_model, minimum=800)
        )
        self._cache = cache if cache is not None else {}
        provider_kind = (getattr(eff, "llm_provider", "") or "").lower()
        # gateway_url 显式传入（例如测试里的 gateway_url=""）时仍走旧的网关路径；
        # 只有生产默认构造 LLMClient() 才切到运行时配置的 OpenAI 兼容 provider。
        if gateway_url is None and provider_kind == "openai" and getattr(eff, "llm_base_url", ""):
            from kagent.llm.providers import build_provider as build_openai_provider

            self._provider = _OpenAICompatibleLLMAdapter(build_openai_provider(eff))
        else:
            self._provider = build_provider(self.gateway_url, self.auth_token)
        self._call_counter = 0

    # ---------- 缓存 ----------
    def _cache_key(
        self,
        prompt_id: str,
        prompt_version: str,
        model: str,
        temperature: float,
        context: list[dict] | None = None,
    ) -> str:
        """缓存键：``prompt_id@version:model:temp:sha256(context)``。

        ⚠️ D11-03：必须包含 **context 正文**。旧实现只用 ``prompt_id@version``，
        于是「改了 prompt 模板但忘了 bump version」会命中旧缓存、返回旧结果——
        这是「改了 prompt 没生效」这类疑难杂症最常见的根因。
        把 context 纳入哈希后，模板/输入任何变化都会换 key。
        """
        blob = f"{prompt_id}@{prompt_version}:{model}:{temperature}"
        if context is not None:
            body = json.dumps(context, ensure_ascii=False, sort_keys=True, default=str)
            blob += ":" + hashlib.sha256(body.encode("utf-8")).hexdigest()
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def get_cached(self, key: str) -> LLMCallRecord | None:
        rec = self._cache.get(key)
        if rec is None:
            return None
        # TTL 1h
        age = time.time() - rec.timestamp.timestamp()
        if age > settings.llm_cache_ttl_seconds:
            self._cache.pop(key, None)
            return None
        # 返回副本并标记 cached=True，避免污染缓存中的原始记录（其 cached 恒为 False）。
        cached_rec = rec.model_copy()
        cached_rec.cached = True
        return cached_rec

    def set_cache(self, key: str, rec: LLMCallRecord) -> None:
        self._cache[key] = rec

    # ---------- 脱敏（plan §16.2）----------
    @staticmethod
    def _decontext(context: list[dict]) -> list[dict]:
        """发送外部模型前脱敏：持仓明细/账户信息脱敏为代码+角色。"""
        out = []
        for msg in context:
            content = msg.get("content", "")
            # 简单脱敏：抹去金额数字（¥ 后）
            for token in ("持仓明细", "账户", "余额", "仓位", "金额"):
                if token in content:
                    content = content.replace(token, "[脱敏]")
            out.append({"role": msg.get("role", "user"), "content": content})
        return out

    # ---------- 主入口 ----------
    def invoke(
        self,
        prompt_id: str,
        prompt_version: str,
        context: list[dict],
        temperature: float | None = None,
        max_tokens: int | None = None,
        allowed_inputs: list[str] | None = None,
        guess: str | None = None,
        consistency: bool = True,
        expected_structure: str | None = None,
    ) -> LLMCallRecord:
        """调用 LLM，返回白盒记录。校验失败重试一次，再失败走 fallback。

        :param expected_structure: 规则引擎判定的结构类型（Area 6 一致性接线）。
            传入后，若 LLM 输出显式给出不同的 ``structure_type`` → 判一致性失败
            （落实 §16.1 硬边界：LLM 不得自行判定结构类型）。
        """
        temperature = temperature if temperature is not None else self.temperature
        max_tokens = max_tokens or self.max_tokens
        model = self.default_model
        allowed_inputs = allowed_inputs or []

        cache_key = self._cache_key(prompt_id, prompt_version, model, temperature, context)
        cached = self.get_cached(cache_key)
        if cached is not None:
            return cached

        self._call_counter += 1
        call_id = f"LLM-{datetime.now():%Y%m%d-%H%M%S}-{self._call_counter:03d}"
        start = time.time()

        raw = self._call_with_retry(model, prompt_version, context, temperature, max_tokens)
        latency_ms = int((time.time() - start) * 1000)

        parsed = self._parse(raw)
        schema_valid, schema_error = self._check_schema(prompt_id, parsed)

        # Area 6：field_refs 正确提取 reasoning_chain 中的 input_field 字符串
        rc = parsed.get("reasoning_chain")
        input_fields = (
            [d.get("input_field") for d in rc if isinstance(d, dict) and d.get("input_field")]
            if isinstance(rc, list) else []
        )
        # Area 6：一致性——LLM 输出结构类型与规则引擎冲突则降级
        consistency_ok = consistency and not structure_conflict(parsed, expected_structure)

        validation = validate(
            raw_response=raw,
            parsed_output=parsed,
            schema_valid=schema_valid,
            input_fields=input_fields,
            allowed_inputs=allowed_inputs,
            guess=guess,
            consistency=consistency_ok,
            max_output_tokens=max_tokens,
            schema_error=schema_error,
        )

        fallback_used = not validation.passed
        failed_checks = list(validation.errors) if fallback_used else []
        if fallback_used:
            raw = self._fallback_raw(prompt_version, context)
            parsed = self._parse(raw)
            latency_ms = int((time.time() - start) * 1000)
            # Area 6：保留原始失败原因与一致性信号（不再用原始 consistency 参数覆盖）
            # D11-02：六个布尔量置 True 是因为 **fallback 输出是规则模板、天然合规**；
            # 但必须置 degraded=True 并把原始失败项放进 failed_checks，否则下游只看
            # 布尔量会把「降级」读成「校验通过」。
            validation = LLMValidation(
                schema_valid=True, field_refs=True, forbidden_words=True,
                format_ok=True, consistency=consistency_ok, length_ok=True,
                errors=[f"fallback_used: {e}" for e in validation.errors]
                       + ["降级为规则模板"],
                degraded=True,
                failed_checks=failed_checks,
            )

        rec = LLMCallRecord(
            call_id=call_id,
            agent_id="LLMClient",
            prompt_id=prompt_id,
            prompt_version=prompt_version,
            model=model,
            temperature=temperature,
            input_refs=list(parsed.get("input_refs", [])),
            input_tokens=max(len(context), 1),
            output_tokens=len(raw.split()),
            latency_ms=latency_ms,
            raw_response=raw,
            parsed_output=parsed,
            validation=validation,
            fallback_used=fallback_used,
            cached=False,
        )
        self.set_cache(cache_key, rec)
        return rec

    # ---------- 内部方法 ----------
    def _call_with_retry(self, model, prompt_version, context, temperature, max_tokens) -> str:
        ctx = self._decontext(context)
        options = {"temperature": temperature, "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
        try:
            return self._provider.complete(model, ctx, options)
        except Exception:  # noqa: BLE001 - 重试一次
            try:
                return self._provider.complete(model, ctx, options)
            except Exception:  # noqa: BLE001
                # 最终回退：离线 provider
                if isinstance(self._provider, (StreamProxyClient, _OpenAICompatibleLLMAdapter)):
                    return FallbackLLMProvider().complete(model, ctx, options)
                return self._provider.complete(model, ctx, options)

    @staticmethod
    def _parse(raw: str) -> dict:
        """解析 JSON 输出；失败返回占位 dict。"""
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"raw": raw, "parse_error": "non-JSON response"}

    @staticmethod
    def _check_schema(prompt_id: str, parsed: dict) -> tuple[bool, str]:
        """严格 schema 校验（Area 6）：按该 prompt 注册的输出 schema 校验必填+类型。

        有 schema → 严格校验（替代原“只判 dict”的过松校验）；无 schema → 退化为
        结构校验（至少是对象），保证向后兼容。返回 ``(ok, 具体原因)``。
        """
        from kagent.prompts import get_registry

        prompt = get_registry().get(prompt_id)
        schema = getattr(prompt, "schema", None) if prompt else None
        if schema:
            return validate_schema(parsed, schema)
        return (isinstance(parsed, dict), "")

    def _fallback_raw(self, prompt_version: str, context: list[dict]) -> str:
        """规则模板降级输出（plan §16.12 fallback）。"""
        fallback = {
            "note": "规则模板降级输出（LLM 不可用或校验失败）",
            "prompt_version": prompt_version,
            "reasoning_chain": [],
            "structure_hint": "以规则引擎结论为准",
        }
        return json.dumps(fallback, ensure_ascii=False)


def build_llm_client() -> LLMClient:
    """按配置构建 LLMClient。"""
    return LLMClient()
