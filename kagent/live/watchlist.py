"""自选持续观察（watchlist）：把单票分析从「点一次看一次」变成「持续盯着」。

## 为什么不用 ``FastTicker``

``live/fast.py`` 只刷新「指数 + 龙头 + 持仓」，1s 节奏。让自选票也进那个循环，
请求数会跟着自选数量线性放大，而数据源对频率敏感（``fast.py`` 注释里已有交代）。

**做法：复用脉冲已经拿到的全 A 快照**。每次 ``_run_monitor`` 里都有 ``snap["_rows"]``
（全市场逐行行情，含 code/close/chg/vol_ratio/main_net/is_limit_up…），
自选票直接在里面 O(1) 查到，**零额外取数**，30s 粒度对"观察"完全够。

## 两层节奏（关键设计）

| 层 | 频率 | 调 LLM | 做什么 |
|---|---|---|---|
| 数据观察 ``observe`` | 跟随脉冲 20–30s | ❌ | 纯规则判定"该不该重新分析" |
| 结论复算 ``due`` | ≥300s 且触发命中 | ✅ | 交给 ``StockAnalyst`` |

两层解耦的理由：如果每次观察都调 LLM，30s 一次会把预算打爆；
如果只在定时器上复算，又会漏掉"突然跌破止损"这种必须马上重新判断的事件。
所以是「高频看、低频想」。

## 边界

- 观察只产出 ``ObserveHit``（事实 + 理由），**不做交易判断**；
- 复算在独立单线程里跑，不占脉冲线程（LLM 慢会拖垮告警与纸面账户）；
- 队列满了丢最旧并记 ``faults``——宁可漏一次，不能让线程崩。
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from kagent.rules.thresholds import threshold_config

from kagent.paths import data_root
DEFAULT_PATH = data_root() / "settings" / "watchlist.json"

_LOCK = threading.RLock()


def _path() -> Path:
    return Path(os.environ.get("KAGENT_WATCHLIST_PATH") or DEFAULT_PATH)


# ---------------------------------------------------------------- 存取


def list_items() -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if len(code) != 6 or not code.isdigit():
            continue
        out.append({
            "code": code,
            "name": str(item.get("name") or ""),
            "added_at": str(item.get("added_at") or ""),
            "note": str(item.get("note") or ""),
            "last_analysis_id": str(item.get("last_analysis_id") or ""),
            "last_action": str(item.get("last_action") or ""),
            "last_confidence": float(item.get("last_confidence") or 0.0),
            "last_at": str(item.get("last_at") or ""),
            "next_due_ms": int(item.get("next_due_ms") or 0),
        })
    return out


def _write(items: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    # 原子写：先写临时文件再替换，避免进程被杀时留下半个 JSON
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def codes() -> list[str]:
    return [it["code"] for it in list_items()]


def get(code: str) -> dict | None:
    code = str(code or "").strip()
    return next((it for it in list_items() if it["code"] == code), None)


def add(code: str, name: str = "", note: str = "") -> list[dict]:
    """加入自选。超过上限抛 ``ValueError``（由 API 转 400）。"""
    code = str(code or "").strip()
    if len(code) != 6 or not code.isdigit():
        raise ValueError("code 必须是 6 位数字代码")
    limit = int(threshold_config("stock_analysis.watch_max_items", 20) or 20)
    with _LOCK:
        items = list_items()
        if any(it["code"] == code for it in items):
            return items                      # 幂等：已在自选里就原样返回
        if len(items) >= limit:
            raise ValueError(f"自选已达上限 {limit} 只，请先移出部分标的")
        items.append({
            "code": code, "name": name.strip(), "note": note.strip(),
            "added_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "last_analysis_id": "", "last_action": "", "last_confidence": 0.0,
            "last_at": "", "next_due_ms": 0,
        })
        _write(items)
        return items


def remove(code: str) -> list[dict]:
    code = str(code or "").strip()
    with _LOCK:
        items = [it for it in list_items() if it["code"] != code]
        _write(items)
        return items


def update_after_analysis(code: str, analysis: Any) -> None:
    """分析完成回调：把结论摘要写回自选条目（列表页不必回读 JSONL）。"""
    code = str(code or "").strip()
    gap_s = float(threshold_config("stock_analysis.watch_min_interval_s", 300) or 300)
    with _LOCK:
        items = list_items()
        hit = next((it for it in items if it["code"] == code), None)
        if hit is None:
            return
        data = analysis.to_dict() if hasattr(analysis, "to_dict") else dict(analysis)
        hit.update({
            "last_analysis_id": str(data.get("id") or ""),
            "last_action": str(data.get("action") or ""),
            "last_confidence": float(data.get("confidence") or 0.0),
            "last_at": str(data.get("at") or ""),
            "next_due_ms": int((time.time() + gap_s) * 1000),
        })
        _write(items)


def clear() -> None:
    with _LOCK:
        p = _path()
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- 数据观察


@dataclass
class ObserveHit:
    """一次观察命中：为什么这只票需要重新分析。"""

    code: str
    name: str
    kind: str                 # limit_up / limit_down / ma20_break / flow_flip / structure_change / due
    reason: str
    urgency: str = "info"     # info | warn | danger
    trigger: str = "watch"

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name, "kind": self.kind,
            "reason": self.reason, "urgency": self.urgency, "trigger": self.trigger,
        }


@dataclass
class WatchSession:
    """观察会话：跨脉冲保留「上一次看到的行情」，用于判定变化（而非阈值）。"""

    prev: dict[str, dict] = field(default_factory=dict)
    last_structure: str = ""

    def roll(self) -> None:
        """交易日切换时清空（结构类型与金额口径跨日不可比）。"""
        self.prev.clear()
        self.last_structure = ""


def observe(snap: dict, items: list[dict] | None = None,
            session: WatchSession | None = None) -> list[ObserveHit]:
    """纯函数：根据全 A 快照判定哪些自选票需要重新分析。

    **不调 LLM、不写任何文件**，可以单独跑、单独测。
    """
    items = items if items is not None else list_items()
    if not items or not snap:
        return []
    session = session or WatchSession()

    rows = {str(r.get("code")): r for r in (snap.get("_rows") or [])}
    structure = str((snap.get("structure") or {}).get("type") or "")
    structure_changed = bool(session.last_structure) and structure != session.last_structure
    flow_floor = float(threshold_config("stock_analysis.flow_flip_yi", 0.3) or 0.3) * 1e8

    hits: list[ObserveHit] = []
    for it in items:
        code = it["code"]
        row = rows.get(code)
        if not row:
            # 停牌/退市：快照里没有这只票
            continue
        name = str(row.get("name") or it.get("name") or code)
        close = float(row.get("close") or 0)
        pre = float(row.get("pre_close") or 0)
        main_net = float(row.get("main_net") or 0)
        prev = session.prev.get(code) or {}

        # 1) 涨跌停：最硬的事件
        if row.get("is_limit_up"):
            hits.append(ObserveHit(code, name, "limit_up",
                                   f"当日封涨停（{close:.2f}），结构与资金可能变化",
                                   "warn", "pulse_alert"))
            continue
        if row.get("is_limit_down"):
            hits.append(ObserveHit(code, name, "limit_down",
                                   f"当日跌停（{close:.2f}），须重新评估",
                                   "danger", "pulse_alert"))
            continue

        # 2) 跌破 MA20（关键位，取自快照行不可得 → 用近价与昨日比对行情的简单代理）
        ma20 = row.get("ma20") or row.get("_ma20")
        if ma20:
            ma20 = float(ma20)
            pma = prev.get("ma20")
            if close < ma20 and (pma is None or float(pma) >= ma20):
                hits.append(ObserveHit(code, name, "ma20_break",
                                       f"现价 {close:.2f} 跌破 MA20 {ma20:.2f}",
                                       "warn", "pulse_alert"))
                continue

        # 3) 主力净额由正转负（资金意图反转 = 结构可能失真）
        pmain = prev.get("main_net")
        if pmain is not None and abs(main_net) >= flow_floor:
            if float(pmain) > 0 >= main_net:
                hits.append(ObserveHit(code, name, "flow_flip",
                                       f"主力净额由正转负（{float(pmain) / 1e8:+.2f} → "
                                       f"{main_net / 1e8:+.2f} 亿）",
                                       "warn", "pulse_alert"))
                continue

        # 4) 市场结构变化：全体自选都该重新看一眼（但只入队最高置信的几个，见 flush）
        if structure_changed:
            hits.append(ObserveHit(code, name, "structure_change",
                                   f"市场结构由「{session.last_structure}」变为「{structure}」",
                                   "info", "watch"))

    # 更新会话基线（无论是否命中都要更新，否则"变化"永远检不出来）
    for it in items:
        row = rows.get(it["code"])
        if not row:
            continue
        session.prev[it["code"]] = {
            "close": float(row.get("close") or 0),
            "main_net": float(row.get("main_net") or 0),
            "ma20": row.get("ma20") or row.get("_ma20"),
        }
    if structure:
        session.last_structure = structure
    return hits


def due(items: list[dict] | None = None, now_ms: int | None = None) -> list[str]:
    """定时兜底：到点该复算的自选票（``next_due_ms`` 已过）。"""
    items = items if items is not None else list_items()
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    return [it["code"] for it in items if int(it.get("next_due_ms") or 0) <= now_ms]


# ---------------------------------------------------------------- 复算队列


class WatchRunner:
    """独立单线程消费复算任务。**绝不能跑在脉冲线程里。**"""

    def __init__(self, analyze_fn: Callable[[str, str], Any] | None = None,
                 on_result: Callable[[str, Any], None] | None = None,
                 on_alert: Callable[[dict], None] | None = None) -> None:
        self._analyze = analyze_fn
        self._on_result = on_result
        self._on_alert = on_alert
        size = int(threshold_config("stock_analysis.watch_queue_size", 8) or 8)
        self._q: queue.Queue[ObserveHit] = queue.Queue(maxsize=max(1, size))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.dropped = 0
        self.done = 0

    def submit(self, hit: ObserveHit) -> bool:
        """入队。队列满 → 丢最旧的一条（宁可漏一次，不能阻塞脉冲）。"""
        try:
            self._q.put_nowait(hit)
            return True
        except queue.Full:
            try:
                dropped = self._q.get_nowait()
                self.dropped += 1
                from kagent.runtime import faults

                faults.record("watch.analysis.drop",
                              RuntimeError(f"队列满，丢弃 {dropped.code}({dropped.kind})"),
                              kind="degraded")
            except queue.Empty:
                pass
            try:
                self._q.put_nowait(hit)
            except queue.Full:
                self.dropped += 1
            return False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="watch-analyst", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                hit = self._q.get(timeout=1.0)
            except queue.Empty:
                continue
            self._handle(hit)      # _handle 自带异常屏障，线程不会死

    def _handle(self, hit: ObserveHit) -> None:
        """处理一个复算任务。**自身吞掉所有异常**——不能只靠外层循环兜。

        理由：``_loop`` 里那段 try 只覆盖 ``_q.get`` 之后的调用，
        一旦 ``_handle`` 被别处（测试、手动补算）直接调用就没有屏障了。
        屏障下沉到这里，才真正做到"任何调用路径都不会把异常抛出去"。
        """
        if self._analyze is None:
            return
        try:
            analysis = self._analyze(hit.code, hit.trigger)
        except Exception as exc:  # noqa: BLE001 - 后台线程不能死
            from kagent.runtime import faults

            faults.record("watch.analysis.run", exc)
            return
        self.done += 1
        try:
            if self._on_result is not None:
                self._on_result(hit.code, analysis)
            alert = build_change_alert(hit, analysis)
            if alert is not None and self._on_alert is not None:
                self._on_alert(alert)
        except Exception as exc:  # noqa: BLE001 - 回调失败同样不能扩散
            from kagent.runtime import faults

            faults.record("watch.analysis.callback", exc)


# ---------------------------------------------------------------- 结论变更 → 告警


def build_change_alert(hit: ObserveHit, analysis: Any) -> dict | None:
    """把「分析结论变了」变成一条标准告警（喂给 ``AlertHub.push``）。

    只有三种情况值得打扰用户：
    1. ``action`` 变了；
    2. 置信度变化 ≥ 阈值（``confidence_delta_alert``）；
    3. 首次分析（没有上一条）。

    低置信度一律不推（``min_confidence_alert``）。
    """
    if analysis is None:
        return None
    data = analysis.to_dict() if hasattr(analysis, "to_dict") else dict(analysis)
    confidence = float(data.get("confidence") or 0.0)
    min_conf = float(threshold_config("stock_analysis.min_confidence_alert", 0.6) or 0.6)
    if confidence < min_conf:
        return None

    try:
        from kagent.live import stock_memory

        prev = stock_memory.previous(str(data.get("code") or ""), str(data.get("id") or ""))
    except Exception:  # noqa: BLE001
        prev = None

    action = str(data.get("action") or "watch")
    prev_action = str((prev or {}).get("action") or "")
    delta = confidence - float((prev or {}).get("confidence") or 0.0)

    if prev_action and prev_action == action:
        gap = float(threshold_config("stock_analysis.confidence_delta_alert", 0.2) or 0.2)
        if abs(delta) < gap:
            return None
        headline = f"置信度 {float(prev.get('confidence') or 0):.2f} → {confidence:.2f}"
    elif prev_action:
        headline = f"结论由「{prev_action}」变为「{action}」"
    else:
        headline = f"首次分析：{action}（置信 {confidence:.2f}）"

    from kagent.contracts.stock_analysis import ACTION_LABEL, ACTION_URGENCY

    advisory_only = data.get("source") == "llm"
    # LLM 单票分析是研究观点，不是可执行的交易建议：不能把它的
    # buy/sell 变成“待确认成交”。真正可执行的意图必须由规则 playbook +
    # RiskAgent 生成。这里只提示看图/忽略。
    level = "info" if advisory_only else ACTION_URGENCY.get(action, "info")
    falsify = "；".join(str(x) for x in (data.get("falsify") or [])[:2])
    return {
        "id": f"LA-STOCK_ANALYSIS-{data.get('code')}-{int(time.time())}",
        "level": level,
        "kind": "STOCK_ANALYSIS",
        "code": str(data.get("code") or ""),
        "name": str(data.get("name") or ""),
        "title": (f"{data.get('name') or data.get('code')} AI 研判（非规则）："
                  f"{ACTION_LABEL.get(action, action)}")
        if advisory_only else
        f"{data.get('name') or data.get('code')} 分析：{ACTION_LABEL.get(action, action)}",
        "subtitle": f"{headline} · {hit.reason}",
        "why": [
            headline,
            f"触发：{hit.reason}",
            f"理由：{str(data.get('reason') or '')[:120]}",
            f"证伪条件：{falsify}" if falsify else "",
        ],
        "judgement_id": None,
        "confidence": round(confidence, 2),
        "need_confirm": (not advisory_only) and action in ("buy", "sell"),
        "created_at": time.strftime("%Y-%m-%d %H:%M"),
        "actions": ["open_chart", "ignore"] if advisory_only else ["open_chart", "accept", "ignore"],
        "source": "llm" if data.get("source") == "llm" else "rules",
        "advisory_only": bool(advisory_only),
    }


__all__ = [
    "ObserveHit",
    "WatchRunner",
    "WatchSession",
    "add",
    "build_change_alert",
    "clear",
    "codes",
    "due",
    "get",
    "list_items",
    "observe",
    "remove",
    "update_after_analysis",
]
