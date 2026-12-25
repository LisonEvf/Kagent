"""决策审计流：把真实动作/验证/结果变成可追溯事件。

这是对旧 ``discussion.py`` 情景模板的替代。它**不生成对话**，也不制造
“谁说服了谁”：每条事件只描述系统实际做了什么、依据是什么、后来怎样。

* ``authority=decision``：规则引擎的当前判断（卡/规则）；
* ``authority=audit``：数据、验证、冻结预测、到期结果、复盘；
* ``authority=human``：人工留痕；
* ``authority=advisory`` 只用于独立的 LLM 反例（见 ``decision_challenge``）。

事件 ``at`` 只取实际输出中已有的时间（快照 collected_at、验证 status_since、
预测 issued_at/verified_at、人工决策 at、复盘 settled_at）。没有时间就留空，
绝不按“现在往前推”编造。
"""

from __future__ import annotations

import hashlib
from datetime import datetime


ROLE_BY_SEQ = {
    1: ("Playbook", "主线/剧本"),
    2: ("RiskOfficer", "情绪/风险"),
    3: ("DataSteward", "流动性"),
    4: ("Playbook", "风格/配置"),
    5: ("Playbook", "板块轮动"),
}

_EVENT_ORDER = {
    "data": 0, "forecast_freeze": 1, "judgement": 2, "verification": 3,
    "flip": 4, "forecast_result": 5, "human": 6, "review": 7,
}


def _refs_from_card(card: dict) -> list[dict]:
    out: list[dict] = []
    for m in (card.get("metrics") or [])[:3]:
        if isinstance(m, dict) and m.get("label"):
            out.append({"label": str(m.get("label")),
                        "value": str(m.get("value") or "—"),
                        "field": "card"})
    for ev in (card.get("evidence") or [])[:2]:
        if isinstance(ev, dict) and ev.get("field"):
            out.append({"label": str(ev.get("label") or ev.get("field")),
                        "value": str(ev.get("value") or ""),
                        "field": str(ev.get("field"))})
    return out[:3]


def _event(*, trade_date: str, at: str, actor: str, actor_kind: str,
           authority: str, event_type: str, text: str, title: str = "",
           target_ref: str = "", card_id: str | None = None,
           evidence_refs: list[dict] | None = None, tone: str = "normal",
           snapshot_id: str = "", trigger_ref: str = "",
           stable_key: str | None = None) -> dict:
    # 不用 snapshot_id/at 作为默认身份：同一状态下一次快照刷新不应生成
    # “新消息”。只有内容/状态变化（text 变）或显式 stable_key 才换 id。
    raw = "|".join((trade_date, stable_key or "", actor, authority,
                    event_type, target_ref, text))
    eid = "AUD-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return {
        "event_id": eid,
        "trade_date": trade_date,
        "at": at,
        "actor": actor,
        "actor_kind": actor_kind,
        "authority": authority,
        "event_type": event_type,
        "title": title,
        "text": text,
        "target_ref": target_ref,
        "card_id": card_id,
        "snapshot_id": snapshot_id,
        "trigger_ref": trigger_ref,
        "evidence_refs": evidence_refs or [],
        "tone": tone,
        "simulated": False,
    }


def build(snap: dict, cards: list[dict], *, limit: int = 80) -> dict:
    """从当前快照、判断卡、预测账本和留痕构造决策审计。永不抛异常。"""
    events: list[dict] = []
    as_of = str(snap.get("as_of") or "")
    collected = str(snap.get("collected_at") or "")
    snapshot_id = f"{as_of}:{collected}"

    # 1) 数据是其他一切的前提：只展示实际采集到的快照。
    try:
        b = snap.get("breadth") or {}
        st = (snap.get("structure") or {}).get("type") or "未知"
        liq = snap.get("liquidity") or {}
        q = str(snap.get("quality") or "unknown")
        text = (f"采集快照：结构 {st}；涨停 {b.get('limit_up', '—')} / "
                f"跌停 {b.get('limit_down', '—')}；上涨占比 "
                f"{(b.get('up_ratio') * 100):.1f}%" if isinstance(b.get("up_ratio"), (int, float))
                else f"采集快照：结构 {st}；涨停 {b.get('limit_up', '—')}")
        text += f"；量能 {liq.get('ratio', '—')}x；质量 {q}"
        events.append(_event(
            trade_date=as_of, at=collected, actor="DataSteward",
            actor_kind="rule", authority="audit", event_type="data",
            title="数据快照", text=text,
            target_ref="snapshot", snapshot_id=snapshot_id,
            trigger_ref="market_snapshot", tone=("warn" if q != "ok" else "normal"),
            evidence_refs=[
                {"label": "涨停家数", "value": str(b.get("limit_up", "—")),
                 "field": "breadth.limit_up"},
                {"label": "量能倍数", "value": str(liq.get("ratio", "—")),
                 "field": "liquidity.ratio"},
            ],
        ))
    except Exception as exc:  # noqa: BLE001 - 审计失败不拖垮首屏
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.snapshot", exc, kind="degraded")
        pass

    # 2) 判断卡是规则引擎的真实当前输出（不是 Agent 发言）。
    for c in cards or []:
        try:
            seq = int(c.get("seq") or 0)
            actor, role = ROLE_BY_SEQ.get(seq, ("Playbook", "判断"))
            title = str(c.get("title") or "未命名判断")
            conf = float(c.get("confidence") or 0.0)
            take = str(c.get("takeaway") or c.get("claim") or "")[:160]
            tone = ("ok" if c.get("stance") == "ATTACK"
                    else "warn" if c.get("stance") == "DEFEND" else "normal")
            events.append(_event(
                trade_date=as_of, at=collected,
                actor=actor, actor_kind="rule", authority="decision",
                event_type="judgement", title=f"{role}判断",
                text=(f"{title}。{take} 证据分 {conf:.2f}；"
                      f"待 {c.get('next_check') or '验证点'} 验证。"),
                target_ref=str(c.get("id") or ""),
                card_id=c.get("id"), snapshot_id=snapshot_id,
                trigger_ref="build_judgements", tone=tone,
                evidence_refs=_refs_from_card(c),
            ))
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record("live.decision_audit.card", exc, kind="degraded")
            continue

    # 3) 盘中验证状态：只认 VerificationEngine 写回的 status_since。
    for c in cards or []:
        try:
            status = str(c.get("status") or "")
            since = str(c.get("status_since") or "")
            if status not in ("CONFIRMED", "FALSIFIED") or not since:
                continue
            label = "已采信" if status == "CONFIRMED" else "已证伪"
            pts = [p for p in (c.get("verify_points") or [])
                   if p.get("result") == "hit"]
            texts = "；".join(str(p.get("text") or p.get("key") or "")[:80]
                             for p in pts[:2])
            events.append(_event(
                trade_date=as_of, at=since, actor="OutcomeAuditor",
                actor_kind="rule", authority="audit",
                event_type="verification", title="盘中验证",
                text=f"{c.get('title') or c.get('id')} → {label}。{texts}",
                target_ref=str(c.get("id") or ""), card_id=c.get("id"),
                snapshot_id=snapshot_id, trigger_ref="VerificationEngine",
                tone=("ok" if status == "CONFIRMED" else "warn"),
                evidence_refs=[{"label": p.get("key") or "验证点",
                                "value": str(p.get("actual") or ""),
                                "field": "verify_points"} for p in pts[:2]],
            ))
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record("live.decision_audit.verification", exc, kind="degraded")
            continue

    # 4) 不可变预测：日终冻结 + 到期结果（唯一进入学习的预测口径）。
    try:
        from kagent.live import prediction_ledger as pl

        preds, outs = pl._state()
        for pid, p in preds.items():
            try:
                if str(p.get("as_of") or "") != as_of:
                    continue
                checks = p.get("checks") or []
                events.append(_event(
                    trade_date=as_of, at=str(p.get("issued_at") or ""),
                    actor="OutcomeAuditor", actor_kind="rule",
                    authority="audit", event_type="forecast_freeze",
                    title="冻结日终预测",
                    text=(f"{p.get('title') or pid} 已冻结；到期 "
                          f"{p.get('due_date') or p.get('next_check') or '—'}，"
                          f"将按 {len(checks)} 条原始检查验证。"),
                    target_ref=pid, snapshot_id=snapshot_id,
                    trigger_ref="prediction_ledger.freeze_eod",
                    evidence_refs=[{"label": "到期日",
                                    "value": str(p.get("due_date") or ""),
                                    "field": "prediction.due_date"}],
                ))
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record("live.decision_audit.freeze_event", exc, kind="degraded")
                continue
        # 最近的结果（跨日）也留在审计流中，最多 8 条。
        recent = sorted(outs.values(),
                        key=lambda o: str(o.get("verified_at") or ""))[-8:]
        for o in recent:
            try:
                pid = str(o.get("prediction_id") or "")
                p = preds.get(pid) or {}
                oc = str(o.get("outcome") or "unknown")
                label = {"confirmed": "✅ 确认", "falsified": "❌ 证伪",
                         "expired": "⌛ 过期"}.get(oc, oc)
                events.append(_event(
                    trade_date=str(p.get("as_of") or ""),
                    at=str(o.get("verified_at") or ""),
                    actor="OutcomeAuditor", actor_kind="rule",
                    authority="audit", event_type="forecast_result",
                    title="到期验证",
                    text=f"{p.get('title') or pid} → {label}",
                    target_ref=pid, snapshot_id=snapshot_id,
                    trigger_ref="prediction_ledger.evaluate_due",
                    tone=("ok" if oc == "confirmed" else
                          "warn" if oc == "falsified" else "normal"),
                ))
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record("live.decision_audit.outcome_event", exc, kind="degraded")
                continue
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.predictions", exc, kind="degraded")
        pass

    # 5) 判断翻转（已经被验证引擎识别出来的事实）。
    try:
        from kagent.live import judgement_flips as jf

        for f in jf.history(limit=200):
            if str(f.get("as_of") or "") != as_of:
                continue
            events.append(_event(
                trade_date=as_of, at=str(f.get("falsified_at") or ""),
                actor="OutcomeAuditor", actor_kind="rule",
                authority="audit", event_type="flip", title="判断翻转",
                text=(f"{f.get('title') or f.get('card_id')}：先被采信、后被证伪"
                      f"（{f.get('cause_label') or f.get('cause') or '原因待核'}）"),
                target_ref=str(f.get("card_id") or ""),
                snapshot_id=snapshot_id, trigger_ref="judgement_flips",
                tone="warn",
            ))
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.flips", exc, kind="degraded")
        pass

    # 6) 人工留痕：只显示真实写下的操作；不把它们叫成交易指令。
    try:
        from kagent.live import decisions_store

        for d in decisions_store.all():
            at = str(d.get("at") or "")
            if as_of and at[:10] != as_of:
                continue
            code = str(d.get("code") or "")
            action = str(d.get("action") or "")
            events.append(_event(
                trade_date=as_of, at=at, actor="Human", actor_kind="human",
                authority="human", event_type="human", title="人工操作",
                text=(f"{d.get('target') or '目标'}"
                      + (f" {code}" if code else "")
                      + f"：{action}。{str(d.get('reason') or '')[:120]}"),
                target_ref=str(d.get("target") or ""),
                snapshot_id=snapshot_id, trigger_ref="human_decision",
                stable_key=str(d.get("id") or at),
            ))
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.human", exc, kind="degraded")
        pass

    # 7) 今日已结算的复盘结果（settled_at 是真实写盘时间）。
    try:
        from kagent.live import review_settlement as rs

        for d, row in rs.latest_settlements().items():
            at = str(row.get("settled_at") or "")
            if as_of and at[:10] != as_of:
                continue
            events.append(_event(
                trade_date=str(d), at=at, actor="OutcomeAuditor",
                actor_kind="rule", authority="audit", event_type="review",
                title="复盘结算",
                text=str(row.get("summary") or row.get("verdict") or "复盘已结算"),
                target_ref=str(d), snapshot_id=snapshot_id,
                trigger_ref="review_settlement",
                tone=("ok" if row.get("verdict") == "hit"
                      else "warn" if row.get("verdict") in ("miss", "changed") else "normal"),
            ))
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.settlement", exc, kind="degraded")
        pass

    # 无时间的事件排在最后；不要用 now 填口径。
    events.sort(key=lambda e: (
        str(e.get("at") or "9999"),
        _EVENT_ORDER.get(str(e.get("event_type") or ""), 50),
        str(e.get("event_id") or ""),
    ))
    if len(events) > limit:
        events = events[-limit:]

    counts: dict[str, int] = {}
    for e in events:
        counts[e["authority"]] = counts.get(e["authority"], 0) + 1

    challenges = {"available": False, "items": [], "run": None}
    try:
        from kagent.live import decision_challenge as dc

        challenges = dc.latest_for(as_of)
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.challenge", exc, kind="degraded")
        pass

    return {
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "decision_audit",
        "events": events,
        "counts": counts,
        "challenges": challenges,
        "note": "只展示真实规则/验证/结果/人工事件；LLM 反例在独立区，不改变动作与仓位。",
    }


def build_action_events(action_payload: dict, snap: dict) -> list[dict]:
    """从 /action 的真实规则输出追加 Playbook / 风控闸事件。

    只在 action 端点构建后调用，避免 bootstrap→action 的递归。时间取
    action 的实际 generated_at，不补造。
    """
    out: list[dict] = []
    try:
        as_of = str(action_payload.get("as_of") or snap.get("as_of") or "")
        at = str(action_payload.get("generated_at") or snap.get("collected_at") or "")
        sid = f"{as_of}:{snap.get('collected_at') or ''}"
        pb = action_payload.get("playbook") or {}
        if isinstance(pb, dict) and pb:
            label = str(pb.get("action_label") or pb.get("action") or "未知")
            why = "；".join(str(x) for x in (pb.get("why") or [])[:2])
            out.append(_event(
                trade_date=as_of, at=at, actor="Playbook", actor_kind="rule",
                authority="decision", event_type="playbook", title="规则剧本",
                text=(f"{label}；总仓上限 {pb.get('max_total', '—')}；"
                      f"可开新仓 {'是' if pb.get('can_open_new') else '否'}。{why}"),
                target_ref="action.playbook", snapshot_id=sid,
                trigger_ref="playbook", tone=("normal" if pb.get("can_open_new") else "warn"),
                evidence_refs=[
                    {"label": "剧本动作", "value": label, "field": "playbook.action"},
                    {"label": "总仓上限", "value": str(pb.get("max_total", "—")),
                     "field": "playbook.max_total"},
                ],
            ))
        guard = action_payload.get("method_guard") or {}
        if isinstance(guard, dict) and guard.get("active"):
            sup = guard.get("suppressed") or {}
            out.append(_event(
                trade_date=as_of, at=at, actor="RiskOfficer", actor_kind="rule",
                authority="decision", event_type="risk_guard",
                title="风控闸",
                text=(f"{guard.get('summary') or '风控闸生效'}。"
                      f"原动作 {sup.get('action_label') or sup.get('action') or '—'} "
                      f"→ 现动作 {pb.get('action_label') or pb.get('action') or '—'}。"),
                target_ref="action.method_guard", snapshot_id=sid,
                trigger_ref="method_switches.apply_playbook_guard",
                tone="block",
                evidence_refs=[
                    {"label": "原因", "value": str(guard.get("reason_code") or ""),
                     "field": "method_guard.reason_code"},
                ],
            ))
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record("live.decision_audit.action", exc, kind="degraded")
        pass
    return out


__all__ = ["build", "build_action_events"]
