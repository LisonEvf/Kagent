"""入场模板候选雷达（L1，只读观察层；不是买入建议）。

## 它是什么

``action.playbook.alternatives.setups`` 里的「中军蓄势 / 回踩确认」命中，是
按规则筛出的**入场模板候选**——它有买点区间、止损、目标、RR、score，但：

- 与左栏「观察池 / 自选观察」不是同一份名单（观察池看市场地位，自选是用户自己加的）；
- 当前剧本不允许开仓时（``watch_only``）全部只是观察，不能叫「可买」；
- 即使剧本允许，也要再走盘中 7 闸 / ``PLAN_ARMING`` → ``PLAN_ENTRY``，不在本模块里。

本模块只做候选的**状态雷达**：

- 记录每只候选的 ``zone_state``：买点区内 / 接近买点 / 高于买点区 / 低于买点区 /
  已跌破止损 / 不可成交；
- 跨脉冲比较：新进入模板、进入/离开买点区；
- 生成 ``CANDIDATE_NEW`` / ``CANDIDATE_ENTER_ZONE`` 的 **info 级、need_confirm=False**
  提示（不弹关注弹窗；不进入 allocations / 纸面 / 下单）；
- 所有状态都显式带 ``blocked``（剧本是否禁止开仓）与 ``blocked_reason``。

基线：进程启动/新交易日首轮只建立基线，不补发「31 只全是新进」的假事件；
之后新增的候选才产生 ``new`` 事件。状态在内存中，进程重启后重新建基线。
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

_LOCK = threading.RLock()
_EVENT_MAX = 60
_STATE: dict[str, Any] = {}


def reset() -> None:
    """清空内存状态（测试 / 新交易日手动重置用）。"""
    with _LOCK:
        _STATE.clear()


def _num(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
        return x if x == x else default  # NaN -> default
    except (TypeError, ValueError):
        return default


def _zone_of(raw: dict) -> tuple[float, float]:
    z = raw.get("entry_zone") or []
    try:
        if len(z) == 2:
            a, b = float(z[0]), float(z[1])
            return (min(a, b), max(a, b))
    except (TypeError, ValueError):
        pass
    e = _num(raw.get("entry"))
    return (e, e)


def _zone_state(raw: dict) -> tuple[str, str]:
    """返回 (zone_state, 中文标签)。"""
    close = _num(raw.get("close"))
    stop = _num(raw.get("stop"))
    lo, hi = _zone_of(raw)
    actionability = raw.get("actionability") or {}
    if close <= 0 or hi <= 0:
        return "unknown", "无报价"
    if not actionability.get("tradable", True) or actionability.get("entry_unreachable"):
        label = str(actionability.get("label") or "不可成交")
        return "untradable", f"不可成交（{label}）"
    if stop > 0 and close <= stop:
        return "below_stop", "已跌破计划止损"
    if close < lo:
        return "below_zone", "低于买点区"
    if close <= hi:
        return "in_zone", "买点区内"
    if close <= hi * 1.02:
        return "near_zone", "接近买点（≤2%）"
    return "above_zone", "高于买点区（等回踩）"


def _raw_items(payload: dict) -> list[dict]:
    pb = payload.get("playbook") or {}
    alt = pb.get("alternatives") or {}
    setups = alt.get("setups") or {}
    items = setups.get("items") or []
    return [x for x in items if isinstance(x, dict) and x.get("code")]


def _playbook_flags(payload: dict) -> tuple[bool, bool, dict, str]:
    pb = payload.get("playbook") or {}
    alt = pb.get("alternatives") or {}
    watch_only = bool(alt.get("watch_only"))
    max_total = _num(pb.get("max_total"))
    can_open = bool(pb.get("can_open_new"))
    blocked = bool(watch_only or not can_open or max_total <= 0)
    action_label = str(pb.get("action_label") or pb.get("action") or "—")
    if blocked and (pb.get("method_guard") or {}).get("active"):
        # W1：入场模板的 score 已被 H-007 拒绝，默认只是研究观察；
        # 不要把它写成「剧本暂时不允许」（市场今日不好）而丢掉证据原因。
        return watch_only, blocked, pb, "尚无独立 OOS 证据，仅研究观察（自动分配暂停）"
    if blocked:
        reason = f"剧本「{action_label}」"
        if max_total <= 0:
            reason += " · 总仓 0%"
        reason += " → 仅观察，不可买"
    else:
        reason = f"剧本「{action_label}」允许 → 仍需盘中 7 闸确认"
    return watch_only, blocked, pb, reason


def _item_view(raw: dict, *, first_seen: str, is_new_today: bool,
               blocked: bool, blocked_reason: str) -> dict:
    zone_state, zone_label = _zone_state(raw)
    lo, hi = _zone_of(raw)
    a = raw.get("actionability") or {}
    return {
        "code": str(raw.get("code") or ""),
        "name": str(raw.get("name") or ""),
        "kind": str(raw.get("kind") or ""),
        "score": round(_num(raw.get("score")), 1),
        "risk_reward": round(_num(raw.get("risk_reward")), 2),
        "chg": _num(raw.get("chg")),
        "close": _num(raw.get("close")),
        "entry": _num(raw.get("entry")),
        "entry_zone": [lo, hi],
        "stop": _num(raw.get("stop")),
        "target": _num(raw.get("target")),
        "zone_state": zone_state,
        "zone_label": zone_label,
        "tradable": bool(a.get("tradable")) and not bool(a.get("entry_unreachable")),
        "actionability_label": str(a.get("label") or ""),
        "blocked": blocked,
        "blocked_reason": blocked_reason,
        "allocated": False,
        "allocation_weight": 0.0,
        "first_seen": first_seen,
        "is_new_today": is_new_today,
        "reasons": list(raw.get("reasons") or [])[:3],
    }


def _decorate_allocations(payload: dict, items: list[dict]) -> list[dict]:
    """把 build_playbook 的真实 allocations 标到雷达条目上（仅 L2 允许开仓日可能有）。"""
    allocs = (payload.get("playbook") or {}).get("allocations") or []
    by = {str(a.get("code") or ""): _num(a.get("weight"))
          for a in allocs if isinstance(a, dict)}
    for x in items:
        w = by.get(str(x.get("code") or ""), 0.0)
        x["allocated"] = w > 0
        x["allocation_weight"] = round(w, 4)
    return items


def _summary(items: list[dict], *, blocked: bool, watch_only: bool, pb: dict) -> dict:
    n = len(items)
    n_in = sum(1 for x in items if x["zone_state"] == "in_zone")
    n_near = sum(1 for x in items if x["zone_state"] == "near_zone")
    n_new = sum(1 for x in items if x["is_new_today"])
    n_untradable = sum(1 for x in items if x["zone_state"] == "untradable")
    n_allocated = sum(1 for x in items if x.get("allocated"))
    allocated_weight = round(sum(float(x.get("allocation_weight") or 0.0) for x in items), 4)
    action_label = str(pb.get("action_label") or pb.get("action") or "—")
    if blocked:
        head = f"候选雷达：{n} 只模板候选 · {n_in} 只在买点区 · 剧本「{action_label}」→ 全部仅观察"
    else:
        head = f"候选雷达：{n} 只模板候选 · {n_in} 只在买点区 · 剧本「{action_label}」"
    return {
        "n": n,
        "n_in_zone": n_in,
        "n_near_zone": n_near,
        "n_new_today": n_new,
        "n_untradable": n_untradable,
        "n_allocated": n_allocated,
        "allocated_weight": allocated_weight,
        "blocked": blocked,
        "watch_only": watch_only,
        "playbook_action": str(pb.get("action") or ""),
        "action_label": action_label,
        "max_total": _num(pb.get("max_total")),
        "headline": head,
    }


def _pure_snapshot(payload: dict) -> dict:
    """不改变状态：给 action()/UI 的首屏或未观察时用。"""
    watch_only, blocked, pb, blocked_reason = _playbook_flags(payload)
    items = [
        _item_view(raw, first_seen="", is_new_today=False,
                   blocked=blocked, blocked_reason=blocked_reason)
        for raw in _raw_items(payload)
    ]
    _decorate_allocations(payload, items)
    return {
        "day": str(payload.get("as_of") or ""),
        "observed_at": "",
        "generated_at": str(payload.get("generated_at") or ""),
        "phase": str(payload.get("phase") or ""),
        "blocked": blocked,
        "watch_only": watch_only,
        "blocked_reason": blocked_reason,
        "summary": _summary(items, blocked=blocked, watch_only=watch_only, pb=pb),
        "items": items,
        "events": [],
        "baseline_only": True,
        "note": "只读候选雷达：不是买入建议；不改变 allocations / 纸面 / 下单。",
    }


def view(payload: dict) -> dict:
    """当前可见的雷达快照；若 pulse 已观察同一版 action 则带事件。"""
    with _LOCK:
        snap = _STATE.get("snapshot")
        if snap and snap.get("day") == str(payload.get("as_of") or "") \
                and snap.get("generated_at") == str(payload.get("generated_at") or ""):
            return snap
    return _pure_snapshot(payload)


def snapshot() -> dict:
    with _LOCK:
        return dict(_STATE.get("snapshot") or {})


def _alert_for_event(event: dict, raw: dict, *, day: str, blocked: bool,
                     blocked_reason: str) -> dict:
    from kagent.live.monitor import _mk

    kind = "CANDIDATE_NEW" if event["kind"] == "new" else "CANDIDATE_ENTER_ZONE"
    name = str(raw.get("name") or "")
    code = str(raw.get("code") or "")
    zone_state, zone_label = _zone_state(raw)
    lo, hi = _zone_of(raw)
    close = _num(raw.get("close"))
    rr = _num(raw.get("risk_reward"))
    item_kind = str(raw.get("kind") or "")
    if kind == "CANDIDATE_NEW":
        title = f"候选雷达：{name} 新进入{item_kind}模板"
    else:
        title = f"候选雷达：{name} 进入买点区间（{item_kind}）"
    subtitle = f"现价 {close:.2f} · 买点 {lo:.2f}–{hi:.2f} · RR {rr:.2f}"
    why = [
        *[str(x) for x in (raw.get("reasons") or [])[:2]],
        blocked_reason,
        "只读候选雷达：不改变 allocations / 纸面，不是买入指令。",
    ]
    alert = _mk(
        kind, "info", code, name, title, subtitle, why,
        0.5, need_confirm=False,
        dedup_key=f"{kind}:{day}:{code}",
    )
    alert["actions"] = [
        "只读提示：仅观察，不产生交易指令",
        "可打开个股核验；不进入采纳 / 仓位流程",
    ]
    return alert


def observe(payload: dict) -> tuple[dict, list[dict]]:
    """观察一轮 action；返回 (snapshot, 新产生的 info 告警)。

    首轮/新交易日只建立基线，不产生 ``new`` 事件；之后的脉冲才比较。
    """
    day = str(payload.get("as_of") or datetime.now().strftime("%Y-%m-%d"))
    now = datetime.now()
    ts = now.strftime("%H:%M:%S")
    observed_at = now.isoformat(timespec="seconds")
    watch_only, blocked, pb, blocked_reason = _playbook_flags(payload)
    raw_items = _raw_items(payload)

    with _LOCK:
        if _STATE.get("day") != day or not _STATE.get("initialized"):
            # 新交易日 / 重启后的首轮：静默建立基线
            if _STATE.get("day") != day:
                _STATE.clear()
            baseline_at = ts
            baseline_codes = {str(x.get("code") or "") for x in raw_items}
            first_seen = {c: ts for c in baseline_codes if c}
            items: list[dict] = []
            for raw in raw_items:
                code = str(raw.get("code") or "")
                items.append(_item_view(
                    raw, first_seen=first_seen.get(code, ts),
                    is_new_today=False, blocked=blocked, blocked_reason=blocked_reason))
            _decorate_allocations(payload, items)
            snapshot = {
                "day": day,
                "observed_at": observed_at,
                "generated_at": str(payload.get("generated_at") or ""),
                "phase": str(payload.get("phase") or ""),
                "blocked": blocked,
                "watch_only": watch_only,
                "blocked_reason": blocked_reason,
                "summary": _summary(items, blocked=blocked, watch_only=watch_only, pb=pb),
                "items": items,
                "events": [],
                "baseline_only": True,
                "note": "只读候选雷达：不是买入建议；不改变 allocations / 纸面 / 下单。",
            }
            _STATE.update({
                "day": day, "initialized": True, "baseline_at": baseline_at,
                "baseline_codes": baseline_codes, "first_seen": first_seen,
                "items": {str(x.get("code") or ""): x for x in items},
                "events": [], "snapshot": snapshot,
            })
            return snapshot, []

        prev_items: dict[str, dict] = dict(_STATE.get("items") or {})
        baseline_codes = set(_STATE.get("baseline_codes") or set())
        first_seen_map: dict[str, str] = dict(_STATE.get("first_seen") or {})
        events: list[dict] = list(_STATE.get("events") or [])
        new_items: list[dict] = []
        alerts: list[dict] = []

        def _emit(evt_kind: str, raw: dict, view_item: dict, message: str) -> None:
            evt = {
                "at": ts,
                "kind": evt_kind,
                "code": view_item["code"],
                "name": view_item["name"],
                "item_kind": view_item["kind"],
                "zone_state": view_item["zone_state"],
                "zone_label": view_item["zone_label"],
                "close": view_item["close"],
                "blocked": blocked,
                "message": message,
            }
            events.append(evt)
            if evt_kind in ("new", "entered_zone"):
                alerts.append(_alert_for_event(
                    evt, raw, day=day, blocked=blocked, blocked_reason=blocked_reason))

        for raw in raw_items:
            code = str(raw.get("code") or "")
            if not code:
                continue
            zstate, _ = _zone_state(raw)
            if code not in first_seen_map:
                first_seen_map[code] = ts
            view_item = _item_view(
                raw,
                first_seen=first_seen_map[code],
                is_new_today=code not in baseline_codes,
                blocked=blocked, blocked_reason=blocked_reason,
            )
            prev = prev_items.get(code)
            if prev is None:
                _emit("new", raw, view_item, f"新进入模板命中（{view_item['zone_label']}）")
            else:
                old_state = prev.get("zone_state")
                if old_state != zstate:
                    if zstate == "in_zone":
                        _emit("entered_zone", raw, view_item,
                              f"进入买点区间（{view_item['zone_label']}）")
                    elif old_state == "in_zone":
                        _emit("left_zone", raw, view_item, f"离开买点区（{view_item['zone_label']}）")
            new_items.append(view_item)

        # 从当前候选池消失的：如果之前在买点区，记录「离开」事件（不产生告警）
        for code, prev in prev_items.items():
            if code not in {x["code"] for x in new_items} and prev.get("zone_state") == "in_zone":
                events.append({
                    "at": ts, "kind": "left_zone", "code": code,
                    "name": prev.get("name") or "", "item_kind": prev.get("kind") or "",
                    "zone_state": "removed", "zone_label": "移出候选池",
                    "close": _num(prev.get("close")), "blocked": blocked,
                    "message": "离开候选池",
                })

        events = events[-_EVENT_MAX:]
        item_map = {x["code"]: x for x in new_items}
        _decorate_allocations(payload, new_items)
        snapshot = {
            "day": day,
            "observed_at": observed_at,
            "generated_at": str(payload.get("generated_at") or ""),
            "phase": str(payload.get("phase") or ""),
            "blocked": blocked,
            "watch_only": watch_only,
            "blocked_reason": blocked_reason,
            "summary": _summary(new_items, blocked=blocked, watch_only=watch_only, pb=pb),
            "items": new_items,
            "events": events,
            "baseline_only": False,
            "note": "只读候选雷达：不是买入建议；不改变 allocations / 纸面 / 下单。",
        }
        _STATE.update({
            "first_seen": first_seen_map,
            "items": item_map,
            "events": events,
            "snapshot": snapshot,
        })
        return snapshot, alerts


__all__ = ["observe", "view", "snapshot", "reset"]
