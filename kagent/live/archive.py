"""历史记忆快照：每天把「当时的市场 + 判断 + 计划 + 策略」冻结成可回放档案。

## 为什么单独存快照

历史页要回答「那天系统说了什么」，而 `data/cache/live/market_snapshot.json` 只有
**最后一天**的数据（每次刷新覆盖）。没有每日快照，昨天的判断卡就成了「孤证」：
只有标题和置信度，没有当时的宽度、量能、结构、龙头——翻回去看等于看天书。

因此每次生成快照时（``LiveMarketService._build_snapshot`` 末尾）顺手落一份
``data/memory/daily/<YYYY-MM-DD>.json``：**盘前/盘中只写首份，收盘后可覆盖为终值**（D15-25），体积很小
（只留历史页要展示的字段，不是整份全 A 数据）。

## 与其它存储的分工

| 文件 | 内容 | 写入方 |
|---|---|---|
| `data/memory/daily/<date>.json` | 当日市场快照摘要（本模块） | 快照构建 |
| `data/memory/judgement_history.jsonl` | 判断卡逐条 + 盘中徽章 | `live/memory_mirror` |
| `data/memory/signal_ledger.jsonl` | 计划/判断/信号冻结行 + 回放依据 | `strategy/ledger` |
| `data/settings/fills.json` | 成交回单 | 用户导入 |

三者以 ``date`` 为键在历史页里合并，谁都不可覆盖谁。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from kagent.paths import data_root

# 绝对路径（P1-6）：相对 CWD 的路径在打包后会让归档散落到任意目录。
DIR = data_root() / "memory" / "daily"
_LOCK = threading.RLock()

#: 收盘线（分钟数）：>=15:00 的存档才算「当日终值」。
#: D15-25：此前 archive.save 是「同日只写一次」——而 service.market_snapshot()
#: 每次构建都会 save，于是**当天第一份**快照（常常是 08:53 盘前 / 10:41 盘中）
#: 被永久当成「收盘档案」→ review_settlement 拿它当「次日实际」去结算。
#: 现在：盘中不覆盖（保留首份）；收盘后允许覆盖（换成收盘终值）。
EOD_HHMM = 15 * 60


def _is_eod_time(t: datetime) -> bool:
    return t.hour * 60 + t.minute >= EOD_HHMM


def is_eod_snapshot(snap: dict) -> bool:
    """该日快照是不是**收盘后**写的（``saved_at`` 的时分 >=15:00）。"""
    try:
        return _is_eod_time(datetime.fromisoformat(str(snap.get("saved_at") or "")))
    except ValueError:
        return False


def _path(date: str) -> Path:
    return DIR / f"{date}.json"


def exists(date: str) -> bool:
    return _path(date).exists()


def save(date: str, snap: dict, cards: list[dict] | None = None, *,
         now: datetime | None = None) -> bool:
    """落盘当日快照摘要 + 判断卡标题（返回是否真的写入）。

    只保留历史页需要的字段：指数、宽度、量能、大小盘、结构、热概念、
    龙头前 3、涨停溢价、判断卡（标题/立场/置信度）。**不存全 A 行**。

    同日语义（D15-25）：
      - 盘中（<15:00）：已存在 → 不覆盖（保留首份）；
      - 收盘后（>=15:00）：允许覆盖 —— 把当日盘中存档换成收盘终值。
        （``first_saved_at`` 保留首次写入时间，``revision`` 自增。）
    """
    if not date:
        return False
    now = now or datetime.now()
    with _LOCK:
        old = load(date) if _path(date).exists() else None
        if old is not None:
            if not _is_eod_time(now):
                return False
            # 不用降级快照覆盖已有的好快照
            if old.get("quality") == "ok" and snap.get("quality") not in (None, "ok"):
                return False
        b = snap.get("breadth") or {}
        liq = snap.get("liquidity") or {}
        size = snap.get("size_bias") or {}
        payload = {
            "date": date,
            "saved_at": now.isoformat(timespec="seconds"),
            **({"first_saved_at": old.get("first_saved_at") or old.get("saved_at"),
                "revision": int(old.get("revision") or 1) + 1} if old is not None else {}),
            "source": snap.get("source"),
            "quality": snap.get("quality"),
            "indexes": [{k: x.get(k) for k in ("code", "name", "chg", "close", "dev_ma20")}
                        for x in (snap.get("indexes") or [])],
            "breadth": {k: b.get(k) for k in
                        ("n", "up", "down", "flat", "up_ratio", "limit_up", "limit_down",
                         "up_gt5", "down_lt5", "median", "mean", "amount_yi", "main_net_yi")},
            "liquidity": liq,
            "size_bias": size,
            "structure": snap.get("structure"),
            # W4：历史对比必须能看到同一份四维读数及其 unknown/缺失标记，
            # 不把旧 structure 标签当成唯一历史状态。
            "market_read": snap.get("market_read"),
            "legacy_breadth_label": snap.get("legacy_breadth_label"),
            "sentiment": snap.get("sentiment"),
            "hot_concepts": [{k: h.get(k) for k in ("name", "code", "limit_ups", "count")}
                             for h in (snap.get("hot_concepts") or [])[:6]],
            # leaders 是 deprecated 别名；正名见 active_amount_leaders。
            "leaders": [{k: x.get(k) for k in ("code", "name", "chg", "amount_yi", "main_net_yi")}
                        for x in (snap.get("active_amount_leaders")
                                  or snap.get("leaders") or [])[:3]],
            "active_amount_leaders": [
                {k: x.get(k) for k in ("code", "name", "chg", "amount_yi", "main_net_yi")}
                for x in (snap.get("active_amount_leaders") or snap.get("leaders") or [])[:3]
            ],
            "market_emotion_leaders": [
                {k: x.get(k) for k in
                 ("code", "name", "chg", "boards", "first_seal", "amount_yi", "role_reason")}
                for x in (snap.get("market_emotion_leaders") or [])[:5]
            ],
            "role_definition_version": snap.get("role_definition_version", "strength-roles-v1"),
            "limit_up_premium": snap.get("limit_up_premium"),
            "rotation": {"available": (snap.get("rotation") or {}).get("available"),
                         "note": (snap.get("rotation") or {}).get("note"),
                         "strong": [s.get("name") for s in ((snap.get("rotation") or {}).get("strong") or [])[:3]],
                         "weak": [s.get("name") for s in ((snap.get("rotation") or {}).get("weak") or [])[:3]]},
            "judgements": [{k: c.get(k) for k in
                            ("id", "title", "stance", "confidence",
                             "evidence_strength", "status")}
                           for c in (cards or [])],
        }
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = _path(date).with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_path(date))
        return True


def load(date: str) -> dict | None:
    p = _path(date)
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def load_all() -> dict[str, dict]:
    """全部每日快照，``{date: snapshot}``（历史页一次读齐）。"""
    if not DIR.exists():
        return {}
    out: dict[str, dict] = {}
    for p in sorted(DIR.glob("*.json")):
        d = p.stem
        if len(d) == 10 and d[4] == "-" and d[7] == "-":
            v = load(d)
            if v:
                out[d] = v
    return out


def dates() -> list[str]:
    return sorted(load_all().keys(), reverse=True)


def backfill(client, *, as_of: str, days: int = 12) -> int:
    """用指数日 K **补建**过去若干「没有快照」的交易日的市场段。

    只有指数涨跌与「是否普涨」（由指数口径粗判），宽度/量能/涨停家数一律留空并标
    ``source="bars_derived"``——历史页会把它们显示为"从指数反推"，不会冒充完整快照。

    幂等：已存在快照的日期跳过；返回补建数量。任何取数失败都不写文件。
    """
    if client is None or not as_of:
        return 0
    from kagent.live.service import MARKET, PERIOD

    bars: dict[str, list[dict]] = {}
    for key, code in (("sh", "000001"), ("cyb", "399006"), ("kc50", "000688"),
                      ("zz1000", "000852"), ("sz50", "000016")):
        try:
            kl = client.stock_kline(MARKET.SH, code, PERIOD.DAILY, start=0, count=days + 2)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.archive:139', exc, kind="degraded")
            continue
        ks = list(reversed(list(kl or [])))
        bars[key] = [{"d": str(k.get("datetime"))[:10], "c": float(k.get("close") or 0)}
                     for k in ks if k.get("close")]
    sh = bars.get("sh") or []
    if len(sh) < 2:
        return 0
    written = 0
    for b in sh[-days:]:
        d = b["d"]
        if d >= as_of or _path(d).exists():
            continue
        chgs: dict[str, float] = {}
        for key, series in bars.items():
            ds = [x["d"] for x in series]
            if d not in ds:
                continue
            i = ds.index(d)
            if i == 0 or series[i - 1]["c"] <= 0:
                continue
            chgs[key] = round((series[i]["c"] / series[i - 1]["c"] - 1) * 100, 2)
        if not chgs:
            continue
        up_idx = sum(1 for v in chgs.values() if v > 0)
        payload = {
            "date": d,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "source": "bars_derived",
            "quality": "derived",
            "indexes": [{"code": k, "name": k, "chg": v} for k, v in chgs.items()],
            "breadth": {"up": None, "down": None, "up_ratio": None,
                        "limit_up": None, "limit_down": None},
            "liquidity": {}, "size_bias": {},
            "structure": None, "hot_concepts": [], "leaders": [],
            "active_amount_leaders": [], "market_emotion_leaders": [],
            "rotation": {"available": False, "note": "补建日：无板块数据"},
            "judgements": [],
            "note": (f"无当日快照，市场段从指数日 K 反推：{up_idx}/{len(chgs)} 个主要指数收涨"
                     "（宽度/量能/涨停家数字段为空）"),
        }
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = _path(d).with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_path(d))
        written += 1
    return written
