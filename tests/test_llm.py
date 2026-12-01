"""LLM 客户端：缓存 / 校验 / fallback / 禁止词（plan §16.10 / §16.5 / §16.12）。

离线 provider 兜底，不依赖真实 pi-ai 网关。
"""

from __future__ import annotations

import json

from kagent.llm.client import LLMClient
from kagent.llm.validation import (
    check_forbidden_words, check_format_guess, check_field_refs, validate,
)
from kagent.contracts.llm import LLMValidation


def test_fallback_provider_offline():
    """gateway_url 为空 → 构建 FallbackLLMProvider（Phase 0 离线）。"""
    client = LLMClient(gateway_url="")
    from kagent.llm.gateway import FallbackLLMProvider
    assert isinstance(client._provider, FallbackLLMProvider)


def test_invoke_returns_record():
    client = LLMClient(gateway_url="")
    rec = client.invoke(
        prompt_id="P_REVIEW_01", prompt_version="v1.0",
        context=[{"role": "user", "content": "复盘 2026-11-25"}],
    )
    assert rec.prompt_id == "P_REVIEW_01"
    assert rec.parsed_output is not None
    assert rec.validation is not None


def test_invoke_caches_second_call():
    client = LLMClient(gateway_url="")
    first = client.invoke(
        prompt_id="P_REVIEW_01", prompt_version="v1.0",
        context=[{"role": "user", "content": "复盘"}],
    )
    second = client.invoke(
        prompt_id="P_REVIEW_01", prompt_version="v1.0",
        context=[{"role": "user", "content": "复盘"}],
    )
    assert first.cached is False
    assert second.cached is True


def test_forbidden_words_detection():
    ok, msg = check_forbidden_words("若放量突破则延续，否则减仓")
    assert ok is False
    assert "减仓" in msg


def test_guess_format_ok():
    ok, msg = check_format_guess("若放量突破前高则趋势延续，否则震荡")
    assert ok is True, msg


def test_guess_format_bad():
    ok, msg = check_format_guess("直接买入")
    assert ok is False
    assert "格式" in msg


def test_field_refs_rejects_unlisted():
    ok, msg = check_field_refs(["close", "unlisted_field"], ["close"])
    assert ok is False
    assert "未白名单" in msg
    ok2, _ = check_field_refs(["close"], ["close"])
    assert ok2 is True


def test_validate_passes_clean():
    raw = json.dumps({"note": "ok", "reasoning_chain": []})
    v = validate(
        raw_response=raw, parsed_output={"note": "ok"}, schema_valid=True,
        input_fields=[], allowed_inputs=[], consistency=True,
    )
    assert isinstance(v, LLMValidation)
    assert v.passed is True
    assert v.errors == []


def test_validate_forbidden_triggers_fallback():
    """含禁止词 → 校验失败 → 客户端走 fallback 并标记 fallback_used。"""
    raw = json.dumps({"note": "若放量则买入，否则卖出"}, ensure_ascii=False)  # 含禁止词
    v = validate(
        raw_response=raw, parsed_output={"note": "..."}, schema_valid=True,
        input_fields=[], allowed_inputs=[], consistency=True,
    )
    assert v.passed is False
    assert not v.forbidden_words


def test_invoke_fallback_on_forbidden(monkeypatch):
    """注入含禁止词的 provider 输出 → invoke 走 fallback（fallback_used=True）。"""
    client = LLMClient(gateway_url="")
    monkeypatch.setattr(
        client._provider, "complete",
        lambda *a, **k: json.dumps({"note": "若放量则买入，否则卖出"}, ensure_ascii=False),
    )
    rec = client.invoke(
        prompt_id="P_REVIEW_01", prompt_version="v1.0",
        context=[{"role": "user", "content": "复盘"}],
    )
    assert rec.fallback_used is True
    assert "降级" in rec.raw_response


# ---------------- Area 6：严格 schema 校验 + 一致性接线 ----------------

def _valid_review_output() -> str:
    return json.dumps({
        "guess": "若放量突破前高则趋势延续，否则震荡",
        "reasoning_chain": [
            {"step": 1, "input_field": "limit_up", "rule": "R_STRUCT_01", "conclusion": "x"},
        ],
    })


def test_strict_schema_passes_valid(monkeypatch):
    """输出符合注册 schema → schema_valid=True，不降级。"""
    client = LLMClient(gateway_url="")
    monkeypatch.setattr(client._provider, "complete", lambda *a, **k: _valid_review_output())
    rec = client.invoke(prompt_id="P_REVIEW_01", prompt_version="v1.0",
                        context=[{"role": "user", "content": "复盘"}])
    assert rec.validation.schema_valid is True
    assert rec.fallback_used is False


def test_strict_schema_missing_field_falls_back(monkeypatch):
    """缺必填字段 guess → schema_valid=False → fallback。"""
    client = LLMClient(gateway_url="")
    monkeypatch.setattr(
        client._provider, "complete",
        lambda *a, **k: json.dumps({"reasoning_chain": []}),
    )
    rec = client.invoke(prompt_id="P_REVIEW_01", prompt_version="v1.0",
                        context=[{"role": "user", "content": "复盘"}])
    assert rec.fallback_used is True
    assert any("缺必填字段" in e for e in rec.validation.errors)


def test_strict_schema_type_mismatch_falls_back(monkeypatch):
    """字段类型不符（step 应为 int 却给字符串）→ fallback。"""
    client = LLMClient(gateway_url="")
    monkeypatch.setattr(
        client._provider, "complete",
        lambda *a, **k: json.dumps({
            "guess": "若放量则延续，否则震荡",
            "reasoning_chain": [{"step": "1", "input_field": "limit_up",
                                  "rule": "R", "conclusion": "x"}],
        }),
    )
    rec = client.invoke(prompt_id="P_REVIEW_01", prompt_version="v1.0",
                        context=[{"role": "user", "content": "复盘"}])
    assert rec.fallback_used is True
    assert any("类型" in e for e in rec.validation.errors)


def test_structure_conflict_marks_consistency(monkeypatch):
    """LLM 输出结构类型与规则判定冲突 → consistency 失败 → fallback。"""
    client = LLMClient(gateway_url="")
    monkeypatch.setattr(
        client._provider, "complete",
        lambda *a, **k: json.dumps({
            "guess": "若放量则延续，否则转向混沌",
            "reasoning_chain": [],
            "structure_type": "chaos",  # 规则实判普涨
        }),
    )
    rec = client.invoke(prompt_id="P_REVIEW_01", prompt_version="v1.0",
                        context=[{"role": "user", "content": "复盘"}],
                        expected_structure="puzhang")
    assert rec.validation.consistency is False
    assert rec.fallback_used is True


def test_field_refs_extracted_from_chain():
    """field_refs 正确提取 reasoning_chain 的 input_field（原实现提取整条 dict）。"""
    from kagent.llm.validation import check_field_refs
    # 客户端已把 dict 列表压成 input_field 字符串列表再传入
    ok, _ = check_field_refs(["limit_up", "fail_limit"], ["limit_up", "fail_limit"])
    assert ok is True
    bad, _ = check_field_refs(["limit_up", "fail_limit"], ["limit_up"])
    assert bad is False
