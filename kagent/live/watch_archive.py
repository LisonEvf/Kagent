"""阶段关注档案（Watch Archive）：时间段的「关注标的」冻结 + 进出场原因留痕。

## 它解决什么

看板的「现在盯这些标的」（时段报告）、「当前时段 · 具体判断」（建仓观察 / 建仓建议）、
「入场模板候选 · 雷达」都是从 ``action.plans`` / ``action.holdings`` /
``candidate_radar`` **实时算**出来的——下一秒又换一批。于是：

- 上午 09:34 系统让我盯的是哪几只？现在点回那个时段，看到的是**此刻**的名单；
- 某只票昨天被列为建仓观察，后来不见了——它为什么被纳入、又为什么退出？
- 想拿历史关注名单做反思/调权，却没有一份「当时的账本」。

本模块把这件事落成**只追加语义**的档案：

1. **分时段冻结**：按时间轴的时间段（盘前 / 竞价 / 开盘 30 分 / 盘中 / 尾盘 / 收盘），
   每个时段记下当时的关注名单；时段结束后**冻结**（``state="frozen"``），
   之后的任何新观察都不能改写它。
2. **进出留痕**：每只曾经进过关注名单的票，记下「为什么纳入」（计划立场/可买性/
   模板理由/观察池角色）和「为什么退出」（离开买点区 / 移出计划 / 不再命中模板…）。
3. **可供回看与反思**：``day(date)`` 返回当日全部时段的冻结快照 + 当日曾关注名单 +
   汇总（进入/退出/仍在/退出原因分布）。

## 什么算「关注标的」

统一成一份按 ``code`` 去重的名单，来源四类（``kind``）：

| kind | 来源 | 例子 |
|---|---|---|
| ``plan`` | ``action.plans`` | 「建仓观察 · 只做竞价确认」／「建仓建议」 |
| ``hold`` | ``action.holdings`` | 持仓处置 |
| ``candidate`` | ``candidate_radar.items`` | 入场模板候选 · 中军蓄势 |
| ``pool`` | ``watchlist.L2`` + ``market.leaders`` | 观察池 · 龙头／先锋 |

同一只票同时出现在多类里时合并成一条：``kinds`` 列出全部来源，``label`` 取
优先级最高（plan > hold > candidate > pool）的那个，``why`` 汇总所有来源的理由。

## 不做什么

- **不改任何判定**：纯记录层，只读 ``action()`` / ``bootstrap()`` 的产物，
  不参与评分、徽章、风险闸门、纸面账户。
- **不臆测退出原因**：原因只能来自当时能观测到的事实（雷达事件 message、
  名单里消失）。没有直接依据时如实写「不再在名单中」并标 ``reason_code="dropped"``。
- **不把「没跑」说成「没关注」**：某时段若从未被观察过，``slots`` 里没有它
  （读接口用 ``slot_status`` 列出 observed/frozen/unobserved 三态）。

## 存储

``data/memory/watch_archive/<YYYY-MM-DD>.json``（可用 ``KAGENT_WATCH_ARCHIVE_DIR``
覆盖，测试用）。写入走 tmp → replace 原子替换；读过期时段会自动补冻结
（进程中途停掉也能在下次读时落定）。
"""

from __future__ import annotations

import copy
import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()

# ------------------------------------------------------------------ 时间段定义
#
# 与 ``api._timeline`` 的节点 id 一一对应（盘前/竞价/开盘30/盘中/尾盘/收盘）。
# ``session`` 来自 ``session_phase()``；时间段是否结束按 ``end``（分钟数）判断。
# 「三档预案」节点（timeline 的 plan）没有对应的会话阶段/pulse，故不在此列。

SLOTS: tuple[dict, ...] = (
    {"id": "premarket", "label": "盘前归因", "time": "08:30–09:15",
     "start": 8 * 60 + 30, "end": 9 * 60 + 15, "session": "PREMARKET"},
    {"id": "auction", "label": "竞价验证", "time": "09:15–09:30",
     "start": 9 * 60 + 15, "end": 9 * 60 + 30, "session": "AUCTION"},
    {"id": "open30", "label": "开盘 30 分钟", "time": "09:30–10:00",
     "start": 9 * 60 + 30, "end": 10 * 60, "session": "OPEN_VERIFY"},
    {"id": "intraday", "label": "盘中监控", "time": "10:00–14:00",
     "start": 10 * 60, "end": 14 * 60, "session": "INTRADAY_MONITOR"},
    {"id": "t_window", "label": "尾盘", "time": "14:00–15:00",
     "start": 14 * 60, "end": 15 * 60, "session": "T_WINDOW"},
    {"id": "close", "label": "收盘复盘", "time": "15:00–17:00",
     "start": 15 * 60, "end": 17 * 60, "session": "CLOSE_JOURNAL"},
)
SLOT_IDS: tuple[str, ...] = tuple(s["id"] for s in SLOTS)
_BY_ID: dict[str, dict] = {s["id"]: s for s in SLOTS}
_BY_SESSION: dict[str, str] = {s["session"]: s["id"] for s in SLOTS}

# kind 的展示优先级：同一只票既是计划又是候选时，主标签用计划
_KIND_PRIORITY = ("plan", "hold", "candidate", "pool")

_EVENT_MAX = 2000          # 单日事件上限（防无限增长）
_RADAR_EVENT_WINDOW_S = 180  # 雷达「离开」事件与退出时刻的匹配窗口（秒）


# ------------------------------------------------------------------ 路径 / 基础


def _dir() -> Path:
    env = os.environ.get("KAGENT_WATCH_ARCHIVE_DIR")
    if env:
        return Path(env)
    from kagent.paths import data_root

    return data_root() / "memory" / "watch_archive"


def _path(date: str) -> Path:
    return _dir() / f"{date}.json"


def _iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _hm(now: datetime) -> str:
    return now.strftime("%H:%M:%S")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _num(v: Any) -> float:
    try:
        x = float(v)
        return x if x == x else 0.0
    except (TypeError, ValueError):
        return 0.0


# ------------------------------------------------------------------ 时间段判定


def slot_of(now: datetime | None = None) -> str | None:
    """当前时刻属于哪个关注档案时段；无（午休仍属盘中；收盘后/周末 → None）。

    与 ``session_phase()`` 同一口径：**不再自己写边界**（踩过"前端说竞价中、
    后端说盘前"的坑）。``IDLE`` → ``None``。
    """
    from kagent.live.service import session_phase

    now = now or datetime.now()
    try:
        phase = session_phase(now)[0]
    except Exception:  # noqa: BLE001 - 取不到就当作无时段
        return None
    return _BY_SESSION.get(phase)


def _slot_meta(slot_id: str) -> dict:
    return _BY_ID.get(str(slot_id)) or {
        "id": str(slot_id), "label": str(slot_id), "time": "", "start": 0, "end": 0,
    }


def _slot_end_dt(date: str, slot_id: str) -> datetime | None:
    """该日期该时段的结束时刻（本地时间）；日期非法返回 None。"""
    meta = _BY_ID.get(slot_id)
    if not meta:
        return None
    try:
        y, m, d = (int(x) for x in str(date).split("-"))
        return datetime(y, m, d, meta["end"] // 60, meta["end"] % 60)
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------ 关注项构造


def _plan_label(p: dict, can_open: bool) -> str:
    act = p.get("actionability") or {}
    tradable = bool(act.get("tradable", True)) and not bool(act.get("entry_unreachable"))
    return "建仓建议" if (can_open and tradable) else "建仓观察"


def _plan_why(p: dict, can_open: bool) -> list[str]:
    act = p.get("actionability") if isinstance(p.get("actionability"), dict) else {}
    tradable = bool(act.get("tradable", True)) and not bool(act.get("entry_unreachable"))
    stance = str(p.get("stance") or "").strip()
    why: list[str] = []
    if stance or p.get("stance_reason"):
        why.append("计划：" + (f"{stance} — {p.get('stance_reason') or ''}".strip(" —")))
    if not tradable:
        why.append("不可成交：" + str(act.get("label") or "不可成交"))
        for r in (act.get("reasons") or [])[:2]:
            why.append(f"不可成交依据：{r}")
    else:
        why.append("可成交：" + str(act.get("label") or "可成交"))
    entry = p.get("entry") if isinstance(p.get("entry"), dict) else {}
    stop_obj = p.get("stop") if isinstance(p.get("stop"), dict) else {}
    target_obj = p.get("target") if isinstance(p.get("target"), dict) else {}
    size_obj = p.get("size") if isinstance(p.get("size"), dict) else {}
    ez = entry.get("zone") if isinstance(entry.get("zone"), (list, tuple)) else []
    stop = stop_obj.get("price")
    tgt = target_obj.get("t1")
    bits = []
    if len(ez) == 2:
        bits.append(f"买点 {_num(ez[0]):g}–{_num(ez[1]):g}")
    if stop is not None:
        bits.append(f"止损 {_num(stop):g}")
    if tgt is not None:
        bits.append(f"目标 {_num(tgt):g}")
    if p.get("rr") is not None:
        bits.append(f"RR {_num(p.get('rr')):g}")
    if size_obj.get("pct") is not None:
        bits.append(f"仓位 {_num(size_obj['pct']) * 100:.0f}%")
    if bits:
        why.append("窗口 " + str(p.get("window") or "—") + " · " + " · ".join(bits))
    return why[:5]


def _plan_facts(p: dict, can_open: bool) -> dict:
    act = p.get("actionability") or {}
    ez = (p.get("entry") or {}).get("zone") or [None, None]
    return {
        "close": _num(p.get("close")),
        "chg": _num(p.get("chg")),
        "stop": _num((p.get("stop") or {}).get("price")),
        "target_t1": _num((p.get("target") or {}).get("t1")),
        "target_t2": _num((p.get("target") or {}).get("t2")),
        "entry_zone": [_num(x) for x in ez] if len(ez) == 2 else [],
        "rr": _num(p.get("rr")),
        "size_pct": _num((p.get("size") or {}).get("pct")),
        "window": str(p.get("window") or ""),
        "stance": str(p.get("stance") or ""),
        "stance_reason": str(p.get("stance_reason") or ""),
        "tradable": bool(act.get("tradable", True)) and not bool(act.get("entry_unreachable")),
        "actionability_label": str(act.get("label") or ""),
    }


def _hold_why(h: dict) -> list[str]:
    why: list[str] = []
    action = str(h.get("action") or "")
    reason = str(h.get("reason") or "")
    if action or reason:
        why.append("持仓：" + (f"{action} — {reason}".strip(" —")))
    bits = []
    for k, label in (("cost", "成本"), ("close", "现价"),
                     ("stop", "止损"), ("ma20", "MA20")):
        v = h.get(k)
        if v is not None:
            bits.append(f"{label} {_num(v):g}")
    if h.get("pnl_pct") is not None:
        bits.append(f"盈亏 {_num(h.get('pnl_pct')):+.2f}%")
    if bits:
        why.append("持仓关键位：" + " · ".join(bits))
    return why[:4]


def _hold_facts(h: dict) -> dict:
    return {
        "close": _num(h.get("close")), "cost": _num(h.get("cost")),
        "pnl_pct": _num(h.get("pnl_pct")), "stop": _num(h.get("stop")),
        "ma20": _num(h.get("ma20")), "shares": int(_num(h.get("shares"))),
        "action": str(h.get("action") or ""),
    }


def _candidate_why(c: dict) -> list[str]:
    why: list[str] = []
    kind = str(c.get("kind") or "")
    if kind:
        why.append(f"模板候选：{kind}")
    for r in (c.get("reasons") or [])[:2]:
        why.append(f"模板理由：{r}")
    zl = str(c.get("zone_label") or "")
    if zl:
        why.append(f"买点状态：{zl}（买点 {_num(_first(c.get('entry_zone'))):g}–"
                   f"{_num(_second(c.get('entry_zone'))):g}）"
                   if c.get("entry_zone") else f"买点状态：{zl}")
    br = str(c.get("blocked_reason") or "")
    if br:
        why.append(f"可买性：{br}")
    return why[:6]


def _first(x: Any) -> Any:
    return (list(x) + [None])[0] if isinstance(x, (list, tuple)) else None


def _second(x: Any) -> Any:
    return (list(x) + [None, None])[1] if isinstance(x, (list, tuple)) else None


def _candidate_facts(c: dict) -> dict:
    ez = c.get("entry_zone") or []
    return {
        "kind": str(c.get("kind") or ""),
        "score": _num(c.get("score")),
        "risk_reward": _num(c.get("risk_reward")),
        "close": _num(c.get("close")),
        "chg": _num(c.get("chg")),
        "entry_zone": [_num(x) for x in ez] if len(ez) == 2 else [],
        "stop": _num(c.get("stop")),
        "target": _num(c.get("target")),
        "zone_state": str(c.get("zone_state") or ""),
        "zone_label": str(c.get("zone_label") or ""),
        "tradable": bool(c.get("tradable", True)),
        "blocked": bool(c.get("blocked")),
        "blocked_reason": str(c.get("blocked_reason") or ""),
    }


def _pool_why(x: dict) -> list[str]:
    role = str(x.get("role") or "")
    why: list[str] = []
    if role:
        why.append(f"观察池：{role}" + (f" — {x.get('role_reason')}" if x.get("role_reason") else ""))
    if x.get("sector"):
        why.append(f"所属板块：{x['sector']}")
    if x.get("reason"):
        why.append(str(x["reason"]))
    return why[:4]


def _pool_facts(x: dict) -> dict:
    return {
        "role": str(x.get("role") or ""),
        "role_reason": str(x.get("role_reason") or ""),
        "sector": str(x.get("sector") or ""),
        "chg": _num(x.get("chg")),
        "amount_yi": _num(x.get("amount_yi")),
        "main_net_yi": _num(x.get("main_net_yi")),
        "boards": int(_num(x.get("boards"))),
    }


def _merge_item(dst: dict, *, kind: str, label: str, why: list[str], facts: dict) -> None:
    """把一类来源合并进同一 code 的条目。"""
    dst["kinds"].append(kind)
    dst["labels"][kind] = label
    for w in why:
        if w and w not in dst["why"]:
            dst["why"].append(w)
    dst["facts_by_kind"][kind] = facts


def build_watch_items(payload: dict, bootstrap: dict | None = None) -> list[dict]:
    """从 action payload（+ 可选 bootstrap）提炼「当前关注标的」统一名单。

    入参允许是任何同形 dict；缺字段不抛（空 = 没有关注标的）。
    """
    payload = payload or {}
    bootstrap = bootstrap or {}
    by_code: dict[str, dict] = {}

    def _get(code: str, name: str) -> dict:
        it = by_code.get(code)
        if it is None:
            it = {"code": code, "name": name or code, "kind": "", "kinds": [],
                  "label": "", "labels": {}, "why": [], "facts": {},
                  "facts_by_kind": {}, "state": ""}
            by_code[code] = it
        elif not it["name"] and name:
            it["name"] = name
        return it

    pb = payload.get("playbook") or {}
    can_open = bool(pb.get("can_open_new", True)) and _num(pb.get("max_total") or 0) > 0

    # 1) 计划（建仓观察 / 建仓建议）
    for p in (payload.get("plans") or []):
        code = str((p or {}).get("code") or "")
        if not code:
            continue
        it = _get(code, str(p.get("name") or ""))
        _merge_item(it, kind="plan", label=_plan_label(p, can_open),
                    why=_plan_why(p, can_open), facts=_plan_facts(p, can_open))

    # 2) 持仓（持仓处置）
    for h in (payload.get("holdings") or []):
        code = str((h or {}).get("code") or "")
        if not code:
            continue
        it = _get(code, str(h.get("name") or ""))
        _merge_item(it, kind="hold", label="持仓", why=_hold_why(h), facts=_hold_facts(h))

    # 3) 入场模板候选（候选雷达）
    radar = payload.get("candidate_radar") or {}
    for c in (radar.get("items") or []):
        code = str((c or {}).get("code") or "")
        if not code:
            continue
        it = _get(code, str(c.get("name") or ""))
        _merge_item(it, kind="candidate", label=str(c.get("kind") or "模板候选"),
                    why=_candidate_why(c), facts=_candidate_facts(c))

    # 4) 观察池（L2 角色）+ 市场龙头（bootstrap 的 watchlist / market.leaders）
    wl = (bootstrap or {}).get("watchlist") or {}
    for x in (wl.get("L2") or []):
        code = str((x or {}).get("code") or "")
        if not code:
            continue
        it = _get(code, str(x.get("name") or ""))
        _merge_item(it, kind="pool", label=str(x.get("role") or "观察池"),
                    why=_pool_why(x), facts=_pool_facts(x))
    for x in (((bootstrap or {}).get("market") or {}).get("leaders") or []):
        code = str((x or {}).get("code") or "")
        if not code:
            continue
        if code in by_code and "pool" in by_code[code]["kinds"]:
            continue          # 已在 L2 里，别重复
        it = _get(code, str(x.get("name") or ""))
        _merge_item(it, kind="pool", label="龙头",
                    why=_pool_why({"role": "龙头", "role_reason": x.get("role_reason") or "",
                                   "sector": x.get("sector") or ""}),
                    facts=_pool_facts(x))

    # 主 kind / label / facts（按优先级选）
    # 聚焦观察（focus_watch.build_focus 的产物）随 bootstrap 一起传来；
    # 命中「加速上涨 / 题材线引领」的条目打上 focus 标记，供档案回看时排序/筛选。
    # 没有 focus 字段（旧调用方 / 未提供 bootstrap）时一律 focus=False。
    focus_map = {
        str(x.get("code") or ""): x
        for x in (((bootstrap or {}).get("focus") or {}).get("items") or [])
        if isinstance(x, dict) and x.get("code")
    }
    out: list[dict] = []
    for code, it in by_code.items():
        kinds = it["kinds"]
        primary = next((k for k in _KIND_PRIORITY if k in kinds), kinds[0] if kinds else "")
        it["kind"] = primary
        it["label"] = it["labels"].get(primary) or primary
        it["facts"] = it["facts_by_kind"].get(primary) or {}
        fi = focus_map.get(code)
        it["focus"] = bool(fi)
        if fi:
            it["focus_signals"] = list(fi.get("signals") or [])
            it["focus_why"] = list(fi.get("why") or [])
            it["focus_score"] = fi.get("score")
        # 状态签名：用于「同一 code 的关注状态发生变化」时留一行 change 事件
        f = it["facts"]
        sig = "|".join([
            primary, it["label"],
            str(f.get("zone_state") or ""),
            str(f.get("tradable")),
            str(f.get("blocked")),
            str(f.get("stance") or ""),
            "focus" if fi else "watch",
        ])
        it["state"] = sig
        it.pop("facts_by_kind", None)   # 快照里不必存双份；状态变化看 state
        out.append(it)
    return out


# 「为什么退出」的 reason_code 常量（也是 reflect 汇总的键）
EXIT_LEFT_ZONE = "left_zone"            # 离开买点区（雷达事件 message）
EXIT_LEFT_RADAR = "removed_from_radar"  # 移出候选池 / 不再命中模板
EXIT_DROPPED_PLAN = "dropped_from_plan"
EXIT_DROPPED_HOLDING = "dropped_from_holding"
EXIT_DROPPED_POOL = "dropped_from_pool"
EXIT_DROPPED = "dropped"                # 不再在关注名单中（无更细依据）

EXIT_LABEL = {
    EXIT_LEFT_ZONE: "离开买点区",
    EXIT_LEFT_RADAR: "移出候选池",
    EXIT_DROPPED_PLAN: "移出计划名单",
    EXIT_DROPPED_HOLDING: "移出持仓",
    EXIT_DROPPED_POOL: "移出观察池",
    EXIT_DROPPED: "不再关注",
}


def _radar_leave_message(code: str, radar_events: list | None,
                         now: datetime | None = None) -> str:
    """从候选雷达事件里找该 code 最近的『离开买点区』消息（没有则空串）。"""
    if not radar_events:
        return ""
    for ev in reversed(list(radar_events)):
        if not isinstance(ev, dict):
            continue
        if str(ev.get("code") or "") != code:
            continue
        if ev.get("kind") not in ("left_zone", "removed"):
            continue
        msg = str(ev.get("message") or "")
        # 事件自带 at=HH:MM:SS：与当前时刻相差太远的忽略（事件环里可能有旧记录）
        at = str(ev.get("at") or "")
        if at and now is not None:
            parts = at.split(":")
            if len(parts) == 3 and all(x.isdigit() for x in parts):
                ev_dt = now.replace(hour=int(parts[0]), minute=int(parts[1]),
                                    second=int(parts[2]), microsecond=0)
                if abs((now - ev_dt).total_seconds()) > _RADAR_EVENT_WINDOW_S:
                    continue
        return msg
    return ""


def _exit_info(prev: dict, radar_events: list | None, now: datetime | None) -> dict:
    """给「退出关注」找一个当时能观测到的直接原因（不臆测）。"""
    code = str(prev.get("code") or "")
    kinds = list(prev.get("kinds") or ([prev.get("kind")] if prev.get("kind") else []))
    msg = _radar_leave_message(code, radar_events, now)
    if msg and ("candidate" in kinds or not kinds):
        return {"reason_code": EXIT_LEFT_ZONE, "reason": msg,
                "reason_basis": "候选雷达事件 left_zone"}
    if "candidate" in kinds:
        return {"reason_code": EXIT_LEFT_RADAR, "reason": "移出候选池：不再命中入场模板",
                "reason_basis": "candidate_radar.items 中消失"}
    if "plan" in kinds:
        return {"reason_code": EXIT_DROPPED_PLAN,
                "reason": "移出计划名单：不再在 action.plans 中",
                "reason_basis": "action.plans 中消失"}
    if "hold" in kinds:
        return {"reason_code": EXIT_DROPPED_HOLDING, "reason": "已不在持仓列表",
                "reason_basis": "action.holdings 中消失"}
    if "pool" in kinds:
        return {"reason_code": EXIT_DROPPED_POOL, "reason": "不再在观察池（角色规则不再命中）",
                "reason_basis": "watchlist.L2 / leaders 中消失"}
    return {"reason_code": EXIT_DROPPED, "reason": "不再出现在当前关注名单中",
            "reason_basis": "最新观察中消失"}


# ------------------------------------------------------------------ 文档读写


def _new_doc(date: str, now: datetime) -> dict:
    return {
        "date": date,
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "current_slot": None,
        "last_slot": None,
        "slots": {},
        "items": {},
        "events": [],
        "observations": 0,
        "last_items": [],
    }


def _read_doc(date: str) -> dict | None:
    p = _path(date)
    if not p.exists():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("slots"), dict):
            return doc
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _save_doc(doc: dict) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    p = _path(str(doc.get("date") or ""))
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _summary(items: list[dict]) -> dict:
    by_kind: dict[str, int] = {}
    for it in items or []:
        for k in (it.get("kinds") or [it.get("kind") or ""]):
            by_kind[str(k)] = by_kind.get(str(k), 0) + 1
    labels: dict[str, int] = {}
    for it in items or []:
        lb = str(it.get("label") or "")
        labels[lb] = labels.get(lb, 0) + 1
    n_focus = sum(1 for it in (items or []) if it.get("focus"))
    return {"n": len(items or []), "by_kind": by_kind, "by_label": labels,
            "n_focus": n_focus}


def _freeze_slot(doc: dict, slot_id: str, *, now: datetime, reason: str) -> bool:
    """冻结某时段：只改 state / frozen_at，不改 items。已冻结的返回 False。"""
    rec = (doc.get("slots") or {}).get(slot_id)
    if not rec or rec.get("state") == "frozen":
        return False
    rec["state"] = "frozen"
    rec["frozen_at"] = _iso(now)
    rec["frozen_reason"] = reason
    rec["summary"] = _summary(rec.get("items") or [])
    return True


def _expire_doc(doc: dict, now: datetime | None = None) -> bool:
    """把已过期但仍为 live 的时段补冻结（读时自愈）。"""
    now = now or datetime.now()
    changed = False
    for sid in list((doc.get("slots") or {}).keys()):
        rec = doc["slots"][sid]
        if rec.get("state") != "live":
            continue
        end = _slot_end_dt(str(doc.get("date") or ""), sid)
        if end is not None and now >= end:
            if _freeze_slot(doc, sid, now=now, reason="slot_expired"):
                changed = True
    if changed and doc.get("current_slot"):
        cur = doc["slots"].get(doc["current_slot"])
        if cur and cur.get("state") == "frozen":
            doc["current_slot"] = None
    return changed


def _load_for_write(date: str, now: datetime) -> dict:
    doc = _read_doc(date)
    if doc is None:
        return _new_doc(date, now)
    _expire_doc(doc, now)
    return doc


# ------------------------------------------------------------------ 观察 / 冻结


def observe(
    date: str,
    slot: str,
    items: list[dict],
    *,
    now: datetime | None = None,
    radar_events: list | None = None,
) -> dict:
    """记录一次观察：更新 live 时段、记录进入/退出事件、必要时冻结上一时段。

    :returns: 本轮增量：``{"slot":..., "entered":[...], "exited":[...], "changed":[...],
              "frozen":[...], "ignored": bool}``
    """
    now = now or datetime.now()
    date = str(date or _today())
    if slot not in _BY_ID:
        return {"slot": slot, "entered": [], "exited": [], "changed": [],
                "frozen": [], "ignored": True, "note": "未知时段"}
    with _LOCK:
        doc = _read_doc(date)
        frozen_now: list[str] = []
        if doc is None:
            doc = _new_doc(date, now)
        else:
            # 上一个时段若已到点（还没被观察触发切换），读时先补冻结；
            # 把这次自动冻结的时段也报进本轮增量的 frozen 里。
            before_live = {sid for sid, rec in (doc.get("slots") or {}).items()
                           if rec.get("state") == "live"}
            if _expire_doc(doc, now):
                frozen_now = [sid for sid in before_live
                              if (doc["slots"].get(sid) or {}).get("state") == "frozen"]

        cur = doc.get("current_slot")
        if cur and cur != slot:
            # 时段切换 → 冻结上一时段（这是「时段过了就固定」的核心动作）
            if _freeze_slot(doc, cur, now=now, reason="slot_changed"):
                frozen_now.append(cur)
            doc["current_slot"] = None

        existing = doc["slots"].get(slot)
        if existing and existing.get("state") == "frozen":
            # 已冻结的时段不许再改：迟到的观察直接忽略（保留当时那份名单）
            return {"slot": slot, "entered": [], "exited": [], "changed": [],
                    "frozen": [], "ignored": True, "note": "时段已冻结，观察被忽略"}

        if existing is None:
            meta = _slot_meta(slot)
            existing = {
                "id": slot, "label": meta["label"], "time": meta["time"],
                "state": "live", "opened_at": _iso(now),
                "first_observed_at": _iso(now), "last_observed_at": _iso(now),
                "frozen_at": None, "frozen_reason": None,
                "observations": 0, "items": [], "summary": _summary([]),
            }
            doc["slots"][slot] = existing

        # ---- 与上一次观察做差：进入 / 退出 / 状态变化 ----
        prev_items = {str(x.get("code") or ""): x for x in (doc.get("last_items") or [])}
        new_items = {str(x.get("code") or ""): x for x in (items or []) if x.get("code")}

        entered: list[str] = []
        exited: list[dict] = []
        changed: list[dict] = []

        events: list[dict] = list(doc.get("events") or [])
        ledger: dict = doc.setdefault("items", {})

        def _push_event(kind: str, code: str, it: dict, **extra) -> None:
            ev = {"at": _iso(now), "slot": slot, "kind": kind, "code": code,
                  "name": str(it.get("name") or ""), "label": str(it.get("label") or ""),
                  **extra}
            events.append(ev)

        for code, it in new_items.items():
            rec = ledger.get(code)
            fresh = rec is None
            if rec is None:
                rec = {"code": code, "name": it.get("name") or "",
                       "first_seen_at": _iso(now), "first_slot": slot,
                       "last_seen_at": _iso(now), "last_slot": slot,
                       # 新建的记录还没走过「进入」分支 → 先记 False，
                       # 由下面统一开 episode 并置 True（曾踩过：预置 True
                       # 会让首次进入的事件/episode 全被跳过）。
                       "still_watched": False, "episodes": [],
                       "slots": [slot]}
                ledger[code] = rec
            if not fresh and rec.get("still_watched"):
                # 已在关注中：检测状态变化（不改 episode）
                prev_it = prev_items.get(code)
                if prev_it is not None and prev_it.get("state") != it.get("state"):
                    changed.append({"code": code, "from": prev_it.get("state"),
                                    "to": it.get("state"), "label": it.get("label")})
                    _push_event("change", code, it,
                                from_state=prev_it.get("state"), to_state=it.get("state"))
                rec["last_seen_at"] = _iso(now)
                rec["last_slot"] = slot
                rec["name"] = it.get("name") or rec.get("name") or ""
                if slot not in (rec.get("slots") or []):
                    rec.setdefault("slots", []).append(slot)
                continue

            # 新进入（或曾退出后重新进入）→ 开新 episode
            ep = {
                "entered_at": _iso(now), "entered_slot": slot,
                "entered_label": it.get("label") or "",
                "entered_why": list(it.get("why") or []),
                "entered_facts": copy.deepcopy(it.get("facts") or {}),
                "exited_at": None, "exited_slot": None,
                "exit_reason": None, "exit_reason_code": None,
            }
            rec.setdefault("episodes", []).append(ep)
            rec["still_watched"] = True
            rec["last_seen_at"] = _iso(now)
            rec["last_slot"] = slot
            rec["name"] = it.get("name") or rec.get("name") or ""
            if slot not in (rec.get("slots") or []):
                rec.setdefault("slots", []).append(slot)
            entered.append(code)
            _push_event("enter", code, it, why=list(it.get("why") or [])[:3])

        for code, prev in prev_items.items():
            if code in new_items:
                continue
            rec = ledger.get(code)
            if rec is None or not rec.get("still_watched"):
                continue
            ex = _exit_info(prev, radar_events, now)
            exits = rec.get("episodes") or []
            if exits:
                ep = exits[-1]
                ep["exited_at"] = _iso(now)
                ep["exited_slot"] = slot
                ep["exit_reason"] = ex["reason"]
                ep["exit_reason_code"] = ex["reason_code"]
                ep["exit_reason_basis"] = ex["reason_basis"]
                ep["last_label"] = prev.get("label") or ""
                ep["last_state"] = prev.get("state") or ""
            rec["still_watched"] = False
            rec["last_seen_at"] = _iso(now)
            rec["last_slot"] = slot
            exited.append({"code": code, "name": prev.get("name") or "",
                           "label": prev.get("label") or "", **ex})
            _push_event("exit", code, prev, **ex)

        # ---- 写回此时段的快照（live，可被下一次观察替换）----
        existing["items"] = copy.deepcopy(items or [])
        existing["state"] = "live"
        existing["last_observed_at"] = _iso(now)
        existing["observations"] = int(existing.get("observations") or 0) + 1
        existing["summary"] = _summary(existing["items"])

        doc["current_slot"] = slot
        doc["last_slot"] = slot
        doc["last_items"] = copy.deepcopy(items or [])
        doc["observations"] = int(doc.get("observations") or 0) + 1
        doc["updated_at"] = _iso(now)
        if len(events) > _EVENT_MAX:
            events = events[-_EVENT_MAX:]
        doc["events"] = events

        _save_doc(doc)
        return {"slot": slot, "entered": entered, "exited": exited,
                "changed": changed, "frozen": frozen_now, "ignored": False}


def observe_from_payload(
    payload: dict,
    bootstrap: dict | None = None,
    *,
    date: str | None = None,
    slot: str | None = None,
    now: datetime | None = None,
) -> dict:
    """从 action payload（+ bootstrap）提炼关注名单并观察一次。

    ``slot`` 缺省用 ``slot_of(now)``；取不到（收盘后 / 周末）则什么都不做。
    """
    now = now or datetime.now()
    date = str(date or (payload or {}).get("as_of") or _today())
    slot = slot or slot_of(now)
    if not slot:
        return {"slot": None, "ignored": True, "note": "当前不在任何关注时段内"}
    items = build_watch_items(payload or {}, bootstrap or {})
    radar_events = ((payload or {}).get("candidate_radar") or {}).get("events") or []
    return observe(date, slot, items, now=now, radar_events=radar_events)


def freeze(date: str | None = None, slot: str | None = None, *,
           reason: str = "manual", now: datetime | None = None) -> dict:
    """显式冻结：``slot`` 给定 → 只冻该时段；缺省 → 冻结当日所有 live 时段。"""
    now = now or datetime.now()
    date = str(date or _today())
    with _LOCK:
        doc = _read_doc(date)
        if doc is None:
            return {"date": date, "frozen": []}
        targets = [slot] if slot else [
            sid for sid, rec in (doc.get("slots") or {}).items()
            if rec.get("state") == "live"]
        frozen = [sid for sid in targets if _freeze_slot(doc, sid, now=now, reason=reason)]
        if frozen:
            if doc.get("current_slot") in frozen:
                doc["current_slot"] = None
            doc["updated_at"] = _iso(now)
            _save_doc(doc)
        return {"date": date, "frozen": frozen}


# ------------------------------------------------------------------ 读接口


def _public_doc(doc: dict) -> dict:
    """给 API 的视图：补 slot 状态列表 + reflection 汇总（不暴露写路径字段）。"""
    from copy import deepcopy as _dc

    out = _dc(doc)
    out.pop("last_items", None)
    slots = out.get("slots") or {}
    order = {s["id"]: i for i, s in enumerate(SLOTS)}
    slot_list = []
    for sid, rec in sorted(slots.items(), key=lambda kv: order.get(kv[0], 99)):
        rec = _dc(rec)
        slot_list.append(rec)
    out["slots"] = slots
    out["slot_list"] = slot_list
    out["slot_status"] = [
        {"id": s["id"], "label": s["label"], "time": s["time"],
         "state": (slots.get(s["id"]) or {}).get("state") or "unobserved",
         "n": len((slots.get(s["id"]) or {}).get("items") or [])}
        for s in SLOTS
    ]
    out["summary"] = _reflect(doc)
    return out


def _reflect(doc: dict) -> dict:
    """当日关注档案的汇总（供回看/反思/调权消费）。"""
    items = doc.get("items") or {}
    episodes = [ep for rec in items.values() for ep in (rec.get("episodes") or [])]
    exited = [ep for ep in episodes if ep.get("exited_at")]
    still = [rec for rec in items.values() if rec.get("still_watched")]
    exit_reasons: dict[str, int] = {}
    for ep in exited:
        rc = str(ep.get("exit_reason_code") or "unknown")
        exit_reasons[rc] = exit_reasons.get(rc, 0) + 1
    kinds: dict[str, int] = {}
    for rec in items.values():
        for ep in (rec.get("episodes") or []):
            pass
    for ep in episodes:
        # entered label -> kind can't be known directly; count by label
        lb = str(ep.get("entered_label") or "")
        kinds[lb] = kinds.get(lb, 0) + 1
    return {
        "date": doc.get("date"),
        "n_items": len(items),
        "n_episodes": len(episodes),
        "n_exited": len(exited),
        "n_still_watched": len(still),
        "n_slots_observed": sum(1 for r in (doc.get("slots") or {}).values()
                                if r.get("state") in ("live", "frozen")),
        "n_slots_frozen": sum(1 for r in (doc.get("slots") or {}).values()
                              if r.get("state") == "frozen"),
        "exit_reason_counts": exit_reasons,
        "by_entered_label": kinds,
        "note": ("关注档案汇总：只统计「当时说过要盯谁」及其进出，不代表买入建议。"
                 "退出原因来自当时可观测事实（雷达事件/名单消失），不臆测。"),
    }


def day(date: str | None = None, *, now: datetime | None = None) -> dict:
    """某日的关注档案视图（默认今天）。没有档案时返回空结构（不是 404）。"""
    now = now or datetime.now()
    date = str(date or _today())
    with _LOCK:
        doc = _read_doc(date)
        if doc is None:
            return {"date": date, "exists": False, "slots": {}, "slot_list": [],
                    "slot_status": [{"id": s["id"], "label": s["label"], "time": s["time"],
                                     "state": "unobserved", "n": 0} for s in SLOTS],
                    "items": {}, "events": [], "summary": _reflect({}), "exists_today": False}
        if _expire_doc(doc, now):
            _save_doc(doc)
        out = _public_doc(doc)
        out["exists"] = True
        return out


def dates(limit: int = 30) -> list[str]:
    """有档案的日期（最近优先）。"""
    d = _dir()
    if not d.exists():
        return []
    out: list[str] = []
    for p in d.glob("*.json"):
        stem = p.stem
        if len(stem) == 10 and stem[4] == "-" and stem[7] == "-":
            out.append(stem)
    out.sort(reverse=True)
    return out[:limit]


def latest_date() -> str | None:
    ds = dates(limit=1)
    return ds[0] if ds else None


def reset_for_tests() -> None:
    """清空本模块所有日期档案（**仅测试调用**；生产绝不调用）。"""
    import shutil

    d = _dir()
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


__all__ = [
    "SLOTS", "SLOT_IDS", "slot_of", "build_watch_items", "observe",
    "observe_from_payload", "freeze", "day", "dates", "latest_date",
    "reset_for_tests",
]
