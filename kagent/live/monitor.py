"""盘中实时告警：把「计划里的阈值」变成会自己响的事件。

两层：
- ``evaluate``：纯函数，输入快照/判断卡/持仓/个股行情，输出告警列表（可单测）；
- ``AlertHub``：进程内告警环 + 后台轮询（仅交易时段），配合 ``/api/v2/stream`` SSE 推给前端。

规则（全部来自 action/judgement 里已经公示过的阈值，不新增判断）：
1. 持仓跌破止损 → danger ``HOLDING_STOP``
2. 持仓跌破 MA20 → warn ``HOLDING_MA20``
3. 分时偏离 ≥5% 且量能衰减 → warn ``T_OVERHEAT``（反T 机会）
4. 分时偏离 ≤−5% 且量能衰减 → warn ``T_OVERSOLD``（正T 机会）
5. 上涨占比 <30% → danger ``BREADTH_COLLAPSE``
6. 创业板单日 ≤−2% → warn ``INDEX_DROP``

去重：同 ``kind + code`` 30 分钟内只推一次（plan §5.1 防轰炸）。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from kagent.live.auction import intraday_t
from kagent.live.service import session_phase

DEDUP_S = 30 * 60


def _mk(kind: str, level: str, code: str, name: str, title: str, subtitle: str,
        why: list[str], confidence: float, need_confirm: bool = True) -> dict:
    return {
        "id": f"LA-{kind}-{code or 'MKT'}-{int(time.time())}",
        "level": level,
        "kind": kind,
        "code": code,
        "name": name,
        "title": title,
        "subtitle": subtitle,
        "why": why,
        "judgement_id": None,
        "confidence": round(confidence, 2),
        "need_confirm": need_confirm,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "actions": ["open_chart", "accept", "ignore"] if code else ["accept", "ignore"],
    }


def evaluate(snap: dict, cards: list[dict], holdings: list[dict], stock_fn,
             auction_t: dict[str, dict] | None = None) -> list[dict]:
    """返回当前时点的告警列表（纯函数，不写任何全局状态）。"""
    out: list[dict] = []
    b = snap["breadth"]

    # 5) 宽度崩塌
    if b.get("up_ratio", 1.0) < 0.30:
        out.append(_mk(
            "BREADTH_COLLAPSE", "danger", "", "全市场",
            f"宽度转弱：上涨占比仅 {b['up_ratio']:.0%}",
            f"上涨 {b['up']} / 下跌 {b['down']} · 涨停 {b['limit_up']} 家",
            [f"上涨占比 {b['up_ratio']:.1%} < 30%", "规则 R_STRUCT_04（撤退特征）"],
            0.8, need_confirm=False,
        ))

    # 6) 指数回撤
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    cyb = idx.get("399006", {})
    if cyb.get("chg", 0) <= -2.0:
        out.append(_mk(
            "INDEX_DROP", "warn", "", "创业板指",
            f"创业板指 {cyb.get('chg', 0):+.2f}%，跌幅扩大",
            f"现价 {cyb.get('close', 0):.2f}",
            [f"创业板 {cyb.get('chg', 0):+.2f}% ≤ -2%", "持仓先减半、不开新仓"],
            0.65, need_confirm=False,
        ))

    # 1/2/3/4) 持仓相关
    for h in holdings:
        code = h["code"]
        try:
            stock = stock_fn(code)
        except Exception:  # noqa: BLE001
            continue
        q = stock["quote"]
        bars = stock.get("kline") or []
        closes = [x["c"] for x in bars]
        lows = [x["l"] for x in bars]
        ma20 = sum(closes[-20:]) / len(closes[-20:]) if len(closes) >= 20 else 0.0
        prev_low5 = min(lows[-6:-1]) if len(lows) >= 6 else q["close"] * 0.95
        cost = float(h.get("cost") or 0)
        stop = max(cost * 0.94, prev_low5 * 0.995)
        name = h.get("name") or stock.get("name") or code

        if q["close"] <= stop:
            out.append(_mk(
                "HOLDING_STOP", "danger", code, name,
                f"{name} 跌破止损 {stop:.2f}",
                f"现价 {q['close']:.2f}（{q['chg']:+.2f}%）· 成本 {cost:.2f}",
                [f"止损位 {stop:.2f}（成本×0.94 与 5 日低点取高者）",
                 "按纪律执行，不找理由"],
                0.9,
            ))
        elif ma20 and q["close"] < ma20:
            out.append(_mk(
                "HOLDING_MA20", "warn", code, name,
                f"{name} 跌破 MA20 {ma20:.2f}",
                f"现价 {q['close']:.2f} · 浮盈 {(q['close'] / cost - 1) * 100:+.1f}%",
                [f"跌破 MA20 {ma20:.2f}", "趋势转弱但未到止损 → 减半观察"],
                0.7,
            ))

        t = (auction_t or {}).get(code) or intraday_t(stock.get("intraday") or [],
                                                      q.get("pre_close", 0))
        dev = t.get("deviation_pct", 0.0)
        vr = t.get("vol_ratio", 1.0)
        if dev >= 5 and vr < 1:
            out.append(_mk(
                "T_OVERHEAT", "warn", code, name,
                f"{name} 分时偏离 {dev:+.2f}%，量能 {vr:.2f}x",
                f"现价 {q['close']:.2f} · 均价 {t.get('avg', 0):.2f}",
                [f"偏离 +{dev:.2f}% ≥5%，后 5 分钟量能 {vr:.2f}x <1",
                 "考虑反 T（先卖后接），当日了结、仓位≤1/3"],
                0.7,
            ))
        elif dev <= -5 and vr < 1:
            out.append(_mk(
                "T_OVERSOLD", "warn", code, name,
                f"{name} 分时偏离 {dev:+.2f}%，量能 {vr:.2f}x",
                f"现价 {q['close']:.2f} · 均价 {t.get('avg', 0):.2f}",
                [f"偏离 {dev:.2f}% ≤-5%，后 5 分钟量能 {vr:.2f}x <1",
                 "考虑正 T（先接后卖），当日了结"],
                0.7,
            ))

    return out


class AlertHub:
    """告警环 + 后台轮询（交易时段才跑）。"""

    def __init__(self, maxlen: int = 60) -> None:
        self.alerts: list[dict] = []
        self._seen: dict[str, float] = {}
        self._lock = threading.RLock()
        self._maxlen = maxlen
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._seq = 0

    # ---- 存取 ----
    def push(self, alerts: list[dict]) -> list[dict]:
        """去重后入环，返回真正新增的告警。"""
        fresh: list[dict] = []
        now = time.time()
        with self._lock:
            for a in alerts:
                key = f"{a['kind']}:{a.get('code') or 'MKT'}"
                if now - self._seen.get(key, 0) < DEDUP_S:
                    continue
                self._seen[key] = now
                self._seq += 1
                a = {**a, "seq": self._seq}
                self.alerts.append(a)
                fresh.append(a)
            if len(self.alerts) > self._maxlen:
                self.alerts = self.alerts[-self._maxlen:]
        return fresh

    def force(self, alert: dict) -> list[dict]:
        """绕过去重（演示/测试用）。"""
        with self._lock:
            self._seq += 1
            alert = {**alert, "seq": self._seq}
            self.alerts.append(alert)
            if len(self.alerts) > self._maxlen:
                self.alerts = self.alerts[-self._maxlen:]
            return [alert]

    def since(self, seq: int) -> list[dict]:
        with self._lock:
            return [a for a in self.alerts if a.get("seq", 0) > seq]

    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def list(self) -> list[dict]:
        with self._lock:
            return list(self.alerts)

    def clear(self) -> None:
        with self._lock:
            self.alerts.clear()
            self._seen.clear()
            self._seq = 0

    # ---- 后台轮询 ----
    def start(self, runner) -> None:
        """runner() -> list[alert]；仅在交易时段调用。"""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(60):
                try:
                    if session_phase()[0] not in ("AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR", "T_WINDOW"):
                        continue
                    self.push(runner())
                except Exception:  # noqa: BLE001 - 后台线程不能死
                    continue

        self._thread = threading.Thread(target=loop, name="alert-hub", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
