"""可选 LLM 反例层：只提出可证伪的挑战，不投票、不改动作/仓位。

这里的 ``authority`` 恒为 ``advisory``。生成结果写入独立 append-only
文件（``data/memory/decision_challenges.jsonl``），不进入判断卡、不进入
prediction ledger 的正确性判定，也不覆盖 Risk/Playbook。

生成必须由用户手动触发；不挂调度器，不因为“到点”自动消耗 token。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from kagent.paths import data_root
from kagent.llm.budget import resolve_output_budget

DEFAULT_PATH = data_root() / "memory" / "decision_challenges.jsonl"
PROMPT_ID = "P_CHALLENGE_01"
PROMPT_VERSION = "v1.0"
MAX_CHALLENGES = 4
_LOCK = threading.RLock()

SYSTEM_PROMPT = """你是交易复盘系统的“反例审查员”。
你只能提出反例、缺失证据或内部矛盾；不能改写规则结论，不能给出买卖指令，
不能决定仓位，不能声称自己已经改变系统决定。
只输出 JSON；数字必须来自事实表；无法给出有证据的挑战时输出空数组。"""

USER_TEMPLATE = """[事实表]
{facts}

[当前规则判断（只读，不得改写）]
{cards}

[任务]
找出最多 4 条可被下一交易日验证的质疑。每条必须引用 target_ref（来自上面的判断 id）、
challenge_type、claim、evidence_refs（字段名）、test_condition、severity。
没有把握就少写或不写，禁止为了“看起来像辩论”而凑数。

[输出 Schema]
{{"challenges":[{{"target_ref":"判断 id","challenge_type":"counterexample|missing_evidence|internal_conflict","claim":"string","evidence_refs":["字段名"],"test_condition":"string","severity":"low|medium|high"}}]}}"""

CHALLENGE_TYPES = {"counterexample", "missing_evidence", "internal_conflict"}
SEVERITIES = {"low", "medium", "high"}


def _path() -> Path:
    return Path(os.environ.get("KAGENT_CHALLENGES_PATH") or DEFAULT_PATH)


def _read_all() -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return []
    return out


def _append(row: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _latest_run(trade_date: str) -> dict | None:
    rows = [r for r in _read_all()
            if r.get("kind") == "run" and str(r.get("trade_date") or "") == trade_date]
    return rows[-1] if rows else None


def latest_for(trade_date: str) -> dict:
    """给 bootstrap 读：只站展示最近一次手动生成的反例，绝不触发 LLM。"""
    run = _latest_run(str(trade_date or ""))
    if not run:
        return {"available": False, "items": [], "run": None,
                "note": "尚未生成 AI 反例；需手动请求，不自动运行、无投票权"}
    items = list(run.get("challenges") or [])
    note = "AI 反例仅供参考；不改变 action/risk/仓位，也不进入调权样本"
    if not items and run.get("reason"):
        note = f"上次生成未产出有效反例：{run.get('reason')}"
    return {
        "available": bool(items),
        "items": items,
        "run": {k: run.get(k) for k in
                ("run_id", "trade_date", "at", "provider", "model",
                 "prompt_id", "prompt_version", "ok", "reason")},
        "note": note,
    }


def _target_ids(cards: list[dict]) -> set[str]:
    return {str(c.get("id")) for c in cards or [] if c.get("id")}


def _clean_items(data: Any, cards: list[dict], facts: list[str]) -> tuple[list[dict], list[str]]:
    """逐项校验；坏项隔离掉，不能让一条胡说带动整批通过。"""
    from kagent.live.narrator import (
        build_allowed_numbers, check_forbidden_words, check_numbers,
    )

    if not isinstance(data, dict) or not isinstance(data.get("challenges"), list):
        return [], ["challenges 不是数组"]
    targets = _target_ids(cards)
    allowed = build_allowed_numbers(facts)
    out: list[dict] = []
    rejected: list[str] = []
    for i, item in enumerate(data["challenges"]):
        if len(out) >= MAX_CHALLENGES:
            break
        if not isinstance(item, dict):
            rejected.append(f"#{i}: 非对象")
            continue
        target = str(item.get("target_ref") or "")
        typ = str(item.get("challenge_type") or "")
        claim = str(item.get("claim") or "").strip()
        cond = str(item.get("test_condition") or "").strip()
        sev = str(item.get("severity") or "medium")
        refs_raw = item.get("evidence_refs") or []
        refs = [str(x).strip()[:120] for x in refs_raw if str(x).strip()][:3] if isinstance(refs_raw, list) else []
        if target not in targets:
            rejected.append(f"#{i}: 未知 target_ref {target!r}")
            continue
        if typ not in CHALLENGE_TYPES:
            rejected.append(f"#{i}: challenge_type 非法")
            continue
        if sev not in SEVERITIES:
            sev = "medium"
        if not claim or not cond or len(claim) > 240 or len(cond) > 240:
            rejected.append(f"#{i}: claim/test_condition 为空或过长")
            continue
        ok_words, bad_words = check_forbidden_words(claim + " " + cond)
        if not ok_words:
            rejected.append(f"#{i}: 含禁止词 {bad_words[:2]}")
            continue
        ok_num, bad_num = check_numbers([claim, cond], allowed, facts=facts)
        if not ok_num:
            rejected.append(f"#{i}: 数字不在事实表 {bad_num[:3]}")
            continue
        cid = "CH-" + hashlib.sha1(
            (target + "|" + typ + "|" + claim + "|" + cond).encode("utf-8")
        ).hexdigest()[:12]
        out.append({
            "id": cid,
            "target_ref": target,
            "challenge_type": typ,
            "claim": claim,
            "evidence_refs": refs,
            "test_condition": cond,
            "severity": sev,
            "authority": "advisory",
            "simulated": False,
        })
    return out, rejected


def generate(snap: dict, cards: list[dict], *, provider=None) -> dict:
    """调用可选 LLM 生成反例。无模型/失败都返回*无副作用*的失败结果。"""
    meta: dict[str, Any] = {
        "ok": False, "challenges": [], "rejected": [],
        "provider": "", "model": "", "prompt_id": PROMPT_ID,
        "prompt_version": PROMPT_VERSION, "reason": "",
    }
    try:
        from kagent.llm import settings_store

        cfg = settings_store.effective()
        if provider is None:
            from kagent.llm.providers import build_provider

            provider = build_provider(cfg)
        meta["provider"] = str(getattr(provider, "name", "") or "")
        meta["model"] = str(getattr(provider, "model", "") or "")
        if meta["provider"] == "offline":
            meta["reason"] = "offline"
            return meta

        from kagent.live.narrator import _salvage_json, build_facts

        facts = build_facts(snap)
        slim_cards = [{
            "id": c.get("id"), "seq": c.get("seq"), "title": c.get("title"),
            "claim": c.get("claim"), "stance": c.get("stance"),
            "confidence": c.get("confidence"), "falsify": c.get("falsify"),
            "confirm": c.get("confirm"), "next_check": c.get("next_check"),
        } for c in cards or []]
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(
                facts="\n".join(facts),
                cards=json.dumps(slim_cards, ensure_ascii=False))},
        ]
        budget = resolve_output_budget(
            cfg, model=str(getattr(provider, "model", "") or ""), minimum=1200)
        res = provider.complete(messages, temperature=0.2, max_tokens=budget,
                                json_mode=True)
        text = str(getattr(res, "text", "") or "")
        raw = _salvage_json(text)
        if raw is None:
            meta["reason"] = "invalid_json"
            return meta
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            meta["reason"] = "invalid_json"
            return meta
        items, rejected = _clean_items(data, cards, facts)
        meta["challenges"] = items
        meta["rejected"] = rejected
        if not items:
            meta["reason"] = "no_valid_challenges"
            return meta
        meta["ok"] = True
        return meta
    except Exception as exc:  # noqa: BLE001 - 可选能力失败不影响主链
        meta["reason"] = f"{type(exc).__name__}: {exc}"[:400]
        return meta


def generate_and_save(snap: dict, cards: list[dict], *, provider=None) -> dict:
    """手动触发入口：生成 + 追加一次 run；永不抛异常。"""
    date = str(snap.get("as_of") or "")
    at = datetime.now().isoformat(timespec="seconds")
    res = generate(snap, cards, provider=provider)
    rec = {
        "kind": "run",
        "run_id": "CHR-" + hashlib.sha1((date + "|" + at).encode("utf-8")).hexdigest()[:12],
        "trade_date": date,
        "at": at,
        **res,
    }
    try:
        _append(rec)
    except OSError as exc:
        rec["reason"] = (str(rec.get("reason") or "") + f" | save:{exc}").strip(" |")
    return rec


__all__ = ["MAX_CHALLENGES", "generate", "generate_and_save", "latest_for"]
