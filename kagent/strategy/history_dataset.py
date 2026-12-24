"""历史数据集 → 回测输入（D11-24 / 评析 C1 的另一半）。

## 分工

- `scripts/build_history_dataset.py`：构建原始日 K 落盘（2026-12-24 起默认 **tdxview
  canonical 仓库** `data/warehouse/2026_12_parquet` 的 `md.bar` → 725 天 qfq 日线 +
  旧数据集 12-21..12-23 尾部；`--source opentdx` 仍保留为回退/对照）；
- 本模块：把落盘的日 K **重建**成 `backtest.run_backtest(days)` 能吃的结构。

关键原则：**breadth / 涨停数 / 连板高度全部从原始日 K 现算**，而不是另存一份派生指标。
否则数据口径会和实盘分叉——回测里判涨停用的是「涨幅 ≥9.5%」这种近似，
而实盘用的是 `limit_rules.is_limit_up()` 的**分板涨停价 + 一致性护栏**。这里必须同源。

## 产出结构

`build_days()` 返回升序的 ``days`` 列表，每项::

    {
      "date": "2026-11-25",
      "breadth": {n, up, down, flat, limit_up, limit_down, fail_limit,
                  up_ratio, limit_up_ratio, amount_yi},
      "total_count": 5500,
      "streak_max": 3,           # 涨停池最高连板（regime 因子）
      "prev_limit_up": 62,       # 上一交易日涨停家数
      "plans": [...],            # 由 limit-up 池推出的「次日关注标的」
      "bars": {code: [...]},     # 兑现判定用的日线（含未来）
    }

`plans` 是**回测的标的来源**：真实系统里标的来自复盘复盘选股，历史数据里没有这份人工判断，
所以这里用一条**显式、可复现**的规则代理：当日涨停且不是一字板的票 → 次日按买点区间观察。
这是代理口径，必须写在结论旁边，不能假装是原系统的选股。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from kagent.paths import data_root
DEFAULT_DIR = data_root() / "history"

# 涨停池里连板高度上限（防止异常数据把 streak 撑爆）
MAX_BOARDS = 20


def _is_empty_bar(bar: dict) -> bool:
    """是否空 bar（成交量为 0 / 成交额为 0）。

    2026-12-15 08:50 开盘前抓到的历史数据集里，5,582/5,585 个文件的最后一根
    当日 bar 是 ``v=0, amount=0, o=h=l=c`` 的占位值；它没有成交、不是一天的有效
    K 线，进入 breadth / 涨停统计会凭空多出一整天的「平盘样本」。

    只剔除**显式**为零/负的字段；老夹具里没有 ``v``/``amount`` 的极简 bar 保持
    原样（见 ``test_dataset_fingerprint``），避免把「缺字段」误当「零成交」。
    """
    for key in ("v", "amount"):
        raw = bar.get(key)
        if raw is None:
            continue
        try:
            if float(raw) <= 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


@dataclass
class Dataset:
    """一份加载进内存的历史数据集。"""

    klines: dict[str, list[dict]]                 # code -> 升序日 K
    boards: dict[str, list[dict]] = field(default_factory=dict)   # code -> 板块归属
    names: dict[str, str] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    #: code -> 流通股本（股）。来自 ``shares.json``（P0-1b）。
    #: 空 = 没有股本快照 → 派生市值一律 ``None``，**不填 0**。
    shares: dict[str, dict] = field(default_factory=dict)
    # 预计算索引：code -> {date: (chg_pct, amount)}。首次访问时构建。
    _index: dict[str, dict[str, tuple[float, float]]] | None = None
    # code -> [date, ...]（与 klines[code] 一一对应，供二分查找）
    _dates: dict[str, list[str]] | None = None
    #: D15-16：数据集指纹（全部输入文件的 sha256 前 16 位）。见 :func:`fingerprint`。
    fingerprint: str = ""
    #: 数据集目录。设了且存在 ``board_kline.json`` 时，persistence 用官方概念指数
    #: 历史（与 live 的官方板块指数日 K 同源），否则回退到旧等权成员代理。
    source_dir: str = ""
    #: 载入时剔除的空 bar 统计（``v<=0`` / ``amount<=0``，常见于开盘前抓到的当日占位 bar）。
    #: ``{"count": int, "by_date": {date: n}}``；没有此类记录时为空。
    data_quality: dict = field(default_factory=dict)

    def dates_of(self, code: str) -> list[str]:
        """该股的日期数组（惰性缓存，避免在循环里反复重建）。"""
        if self._dates is None:
            self._dates = {c: [b["d"] for b in bars] for c, bars in self.klines.items()}
        return self._dates.get(code) or []

    def index(self) -> dict[str, dict[str, tuple[float, float]]]:
        """``{code: {date: (chg_pct, amount)}}``（惰性构建，一次遍历全量日 K）。"""
        if self._index is not None:
            return self._index
        idx: dict[str, dict[str, tuple[float, float]]] = {}
        for code, bars in self.klines.items():
            per: dict[str, tuple[float, float]] = {}
            prev_close = 0.0
            for b in bars:
                chg = (b["c"] / prev_close - 1) * 100 if prev_close > 0 else 0.0
                per[b["d"]] = (chg, float(b.get("amount") or 0))
                prev_close = b["c"]
            idx[code] = per
        self._index = idx
        return idx

    @property
    def trading_days(self) -> list[str]:
        days: set[str] = set()
        for bars in self.klines.values():
            days.update(b["d"] for b in bars)
        return sorted(days)

    def bars_upto(self, code: str, date: str) -> list[dict]:
        return [b for b in self.klines.get(code, []) if b["d"] <= date]

    def bar_on(self, code: str, date: str) -> dict | None:
        for b in self.klines.get(code, ()):
            if b["d"] == date:
                return b
        return None

    def prev_bar(self, code: str, date: str) -> dict | None:
        """该股在 ``date`` 之前的最后一根日 K。"""
        cands = [b for b in self.klines.get(code, ()) if b["d"] < date]
        return cands[-1] if cands else None

    # ---------------------------------------------------------- 市值派生（P0-1b）

    def float_mv_yi(self, code: str, date: str) -> float | None:
        """**按日**流通市值（亿元）= 当前流通股本 × 当日收盘价。

        为什么是"股本固定、股价变动"（D15-08）：

        - 用当前**市值**回填历史 → 幸存者偏差（今天的市值已含未来涨幅）；
        - 用当前**股本** × 当日**股价** → 只有送转/增发处失真，
          这类事件在 250 日窗口里是少数，且可以由价格跳变检测出来量化。

        股本缺失或当日无价格 → ``None``（**不是 0**）：下游据此区分
        「市值真的小」与「没有数据」，这正是 D15-05 那类坑的正解。
        """
        sh = (self.shares or {}).get(code) or {}
        fs = sh.get("float")
        if not fs:
            return None
        bar = self.bar_on(code, date)
        if bar is None or float(bar.get("c") or 0) <= 0:
            return None
        return round(float(fs) * float(bar["c"]) / 1e8, 2)

    def split_suspects(self, *, ratio: float = 0.15, max_codes: int = 50) -> list[dict]:
        """窗口内出现「超过涨跌停的跳变」的股票（≈ 送转/除权），量化股本失真的范围。

        股本快照是**当前**值；若某股在窗口内发生过送转，那么它在送转前的
        市值会被高估/低估。这里只做**检测与计数**，不做修正——
        修正需要真实的股本变迁表（P0-1b 的可选加分项）。
        """
        out: list[dict] = []
        for code, bars in self.klines.items():
            jumps = []
            for i in range(1, len(bars)):
                p0 = float(bars[i - 1].get("c") or 0)
                p1 = float(bars[i].get("c") or 0)
                if p0 > 0 and abs(p1 / p0 - 1) > ratio:
                    jumps.append((bars[i]["d"], round(p1 / p0, 4)))
            if jumps:
                out.append({"code": code, "n": len(jumps), "first": jumps[0]})
            if len(out) >= max_codes:
                break
        return out


# ---------------------------------------------------------------- 加载


def load(data_dir: Path | str | None = None) -> Dataset:
    """从数据集目录加载（``kline/*.jsonl`` + ``boards.json`` + ``meta.json``）。

    :raises FileNotFoundError: 目录或 kline 子目录不存在（提示先跑抓取脚本）。
    """
    base = Path(data_dir) if data_dir else DEFAULT_DIR
    kdir = base / "kline"
    if not kdir.exists():
        raise FileNotFoundError(
            f"没有历史数据集：{kdir}\n"
            f"先运行：python -m scripts.build_history_dataset --days 250 --with-boards")

    klines: dict[str, list[dict]] = {}
    dropped_empty: dict[str, int] = {}
    for p in sorted(kdir.glob("*.jsonl")):
        rows = []
        try:
            with p.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        bar = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if _is_empty_bar(bar):
                        d = str(bar.get("d") or "")
                        dropped_empty[d] = dropped_empty.get(d, 0) + 1
                        continue
                    rows.append(bar)
        except OSError:
            continue
        if rows:
            rows.sort(key=lambda r: r["d"])
            klines[p.stem] = rows

    boards: dict[str, list[dict]] = {}
    bp = base / "boards.json"
    if bp.exists():
        try:
            boards = json.loads(bp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            boards = {}

    names: dict[str, str] = {}
    np_ = base / "names.json"
    if np_.exists():
        try:
            names = json.loads(np_.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            names = {}

    meta: dict = {}
    mp = base / "meta.json"
    if mp.exists():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}

    # 股本快照（P0-1b）：可选。没有它就派生不出市值 —— 那要**如实**体现为
    # 「缺市值」，而不是让下游按 0 处理（D4/D15-05）。
    shares: dict[str, dict] = {}
    sp = base / "shares.json"
    if sp.exists():
        try:
            shares = json.loads(sp.read_text(encoding="utf-8")).get("shares") or {}
        except (OSError, json.JSONDecodeError, AttributeError):
            shares = {}
    if shares:
        meta = {**meta, "shares_n": len(shares)}

    return Dataset(klines=klines, boards=boards, names=names, meta=meta,
                   shares=shares, fingerprint=fingerprint(base),
                   source_dir=str(base.resolve()),
                   data_quality={
                       "zero_volume_bars_dropped": sum(dropped_empty.values()),
                       "zero_volume_days": dropped_empty,
                   })


def fingerprint(data_dir: Path | str | None = None) -> str:
    """数据集的 sha256 指纹（前 16 位）。

    D15-16：此前 ``meta.json`` 写 ``trading_days=290`` 而实际 K 线里是 325 天 ——
    连「这份数字是哪份数据算的」都说不清。任何回测报告必须带这个指纹：
    同一份数据 → 同一个指纹；换一天数据 → 指纹变。

    覆盖：``kline/*.jsonl``（按文件名排序）+ boards/names/shares/meta
    + ``board_kline.json``（若有，W2 的 persistence 同源数据）。
    """
    base = Path(data_dir) if data_dir else DEFAULT_DIR
    h = hashlib.sha256()
    for name in ("boards.json", "names.json", "shares.json", "meta.json",
                 "board_kline.json"):
        p = base / name
        if p.exists():
            h.update(name.encode("utf-8"))
            h.update(p.read_bytes())
    for p in sorted((base / "kline").glob("*.jsonl")):
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- 逐日重建


def _limit_pct(code: str, name: str = "") -> float:
    """该股的涨停幅（小数），与实盘同一张表。"""
    from kagent.data.limit_rules import LIMIT_PCT, board_of, is_st

    if is_st(name):
        return LIMIT_PCT["ST"]
    return LIMIT_PCT.get(board_of(code), LIMIT_PCT["MAIN"])


def _is_limit_up(code: str, name: str, pre: float, close: float, chg: float) -> bool:
    """用**实盘的判定函数**判涨停（分板涨停价 + 涨跌幅护栏）。"""
    from kagent.data.limit_rules import is_limit_up

    return is_limit_up(code, name, chg, pre_close=pre, close=close)


def _is_one_word(bar: dict) -> bool:
    """一字板：开=高=低=收。"""
    return (abs(bar["o"] - bar["c"]) < 1e-6 and abs(bar["h"] - bar["c"]) < 1e-6
            and abs(bar["l"] - bar["c"]) < 1e-6)


def boards_of(ds: Dataset, code: str, date: str, bars: list[dict]) -> int:
    """截止 ``date`` 的连板数（连续涨停天数）。"""
    n = 0
    idx = {b["d"]: i for i, b in enumerate(bars)}
    if date not in idx:
        return 0
    i = idx[date]
    name = ds.names.get(code, "")
    while i > 0:
        cur, prev = bars[i], bars[i - 1]
        pre = prev["c"]
        chg = (cur["c"] / pre - 1) * 100 if pre else 0.0
        if not _is_limit_up(code, name, pre, cur["c"], chg):
            break
        n += 1
        i -= 1
    return min(n, MAX_BOARDS)


def day_stats(ds: Dataset, date: str) -> dict:
    """重建某交易日的盘面宽度（**全部由日 K 现算**）。

    D11-25：改为走 ``ds.index()`` 的预计算索引（一次遍历全量日 K），
    避免在 5500 只 × 250 日的循环里反复做线性查找（那是 O(n²)）。
    """
    n = up = down = flat = 0
    limit_up = limit_down = fail_limit = 0
    amount = 0.0
    for code, bars in ds.klines.items():
        # 定位当日与上一根（用二分：日 K 已按日期升序）
        import bisect

        days = ds.dates_of(code)
        i = bisect.bisect_left(days, date)
        if i >= len(days) or days[i] != date or i == 0:
            continue                      # 停牌 / 首根
        cur, pre = bars[i], bars[i - 1]
        if pre["c"] <= 0:
            continue
        chg = (cur["c"] / pre["c"] - 1) * 100
        n += 1
        if chg > 0:
            up += 1
        elif chg < 0:
            down += 1
        else:
            flat += 1
        amount += float(cur.get("amount") or 0)
        name = ds.names.get(code, "")
        if _is_limit_up(code, name, pre["c"], cur["c"], chg):
            limit_up += 1
        elif chg >= _limit_pct(code, name) * 100 - 3.0:
            fail_limit += 1     # 触板未封（炸板近似：接近涨停但没收在涨停价）
        if chg <= -_limit_pct(code, name) * 100 + 1e-6:
            limit_down += 1

    denom = limit_up + fail_limit
    return {
        "n": n, "up": up, "down": down, "flat": flat,
        "limit_up": limit_up, "limit_down": limit_down, "fail_limit": fail_limit,
        "up_ratio": round(up / n, 4) if n else 0.0,
        "limit_up_ratio": round(fail_limit / denom, 4) if denom else 0.0,
        "amount_yi": round(amount / 1e8, 2),
    }


def streak_max(ds: Dataset, date: str, limit_up_codes: list[str]) -> int:
    """当日涨停池的最高连板数（regime 的 ``streak_max`` 因子）。"""
    from kagent.strategy.regime_measure import trailing_limit_up_count

    best = 0
    for code in limit_up_codes:
        bars = ds.klines.get(code) or []
        # 只算到 date 为止，避免未来函数
        upto = [b for b in bars if b["d"] <= date]
        if not upto or upto[-1]["d"] != date:
            continue
        name = ds.names.get(code, "")
        closes = [float(b["c"]) for b in upto]

        def _is_here(prev: float, cur: float) -> bool:
            chg = (cur / prev - 1) * 100 if prev else 0.0
            return _is_limit_up(code, name, prev, cur, chg)

        n = trailing_limit_up_count(closes, _is_here, cap=MAX_BOARDS)
        best = max(best, n)
    return best


def limit_up_pool(ds: Dataset, date: str) -> list[dict]:
    """当日涨停池 ``[{code, name, chg, close, boards, one_word, sealed, amount_yi}]``。

    ``sealed`` = 收盘就停在当日最高价（封死）。它是**次日 gap 最强的单点预测因子**
    （2026-12-14 实测 21,372 个样本：封死 → 次日高开率 62.7%、gap 均值 +1.90%；
    未封死 → 高开率 29.9%、gap 均值 **−0.77%**）。

    注意：能进这张表的都是「收盘价 = 涨停价」的票，所以这里的 ``sealed`` 实际是
    「一字封死 / 顶格封死，盘中没打开过」——盘中开过板但尾盘重新封上的，
    收盘价同样在涨停价，``h == c`` 也成立。要区分「开过板」需要分时，
    本数据集（日 K）拿不到，**如实只给日线能做到的那一档**。
    """
    out = []
    for code, bars in ds.klines.items():
        idx = None
        for i, b in enumerate(bars):
            if b["d"] == date:
                idx = i
                break
        if idx is None or idx == 0:
            continue
        cur, prev = bars[idx], bars[idx - 1]
        pre = prev["c"]
        if pre <= 0:
            continue
        chg = (cur["c"] / pre - 1) * 100
        name = ds.names.get(code, "")
        if not _is_limit_up(code, name, pre, cur["c"], chg):
            continue
        out.append({
            "code": code, "name": name, "chg": round(chg, 2),
            "close": cur["c"], "pre_close": pre,
            "boards": streak_of(ds, code, date),
            "one_word": _is_one_word(cur),
            # 收盘 = 当日最高 → 封死（跳空/顶格封板）；否则视为尾盘拉回、封得不实
            "sealed": bool(abs(float(cur["c"]) - float(cur.get("h") or 0)) < 1e-6),
            "amount_yi": round(float(cur.get("amount") or 0) / 1e8, 2),
        })
    return out


def streak_of(ds: Dataset, code: str, date: str) -> int:
    """单只股票截止 ``date`` 的连续涨停天数。"""
    return boards_of(ds, code, date, [b for b in (ds.klines.get(code) or []) if b["d"] <= date])


def concentration(ds: Dataset, pool: list[dict]) -> float | None:
    """涨停落在「同一批概念并集」内的比例（regime 的 ``concentration`` 因子）。

    没有板块归属数据 → 返回 ``None``（该因子不参与，不猜 0）。
    """
    if not ds.boards or not pool:
        return None
    # 取当日涨停最多的前 8 个板块名称，作为「当日主线概念集」
    hit: dict[str, int] = {}
    for s in pool:
        for b in ds.boards.get(s["code"], ())[:6]:
            nm = b.get("board_name") or ""
            if nm:
                hit[nm] = hit.get(nm, 0) + 1
    if not hit:
        return None
    top = [nm for nm, _ in sorted(hit.items(), key=lambda kv: -kv[1])[:8]]
    covered = 0
    for s in pool:
        names = {b.get("board_name") or "" for b in ds.boards.get(s["code"], ())}
        if names & set(top):
            covered += 1
    return round(covered / len(pool), 4)


# ---------------------------------------------------------------- 板块序列（regime 因子用）
# D11-25：`persist_ratio` 与 `dominance` 原先在历史重建里恒为 None，导致 regime 的
# 加权只剩 streak + concentration 两项且都是强正项 → 综合分永不低于 0.44 →
# **ROTATION 一次都没出现过**。这两个因子必须从数据里补出来。

_MIN_BOARD_MEMBERS = 5      # 板块至少要有这么多只样本，避免 1~2 只票合成出假板块


def official_board_series(ds: Dataset) -> dict[str, list[tuple[str, float]]]:
    """官方**概念指数**日收益序列（与 live 的 ``snap.concepts`` 同源）。

    读 ``<source_dir>/board_kline.json``（由 ``scripts.build_board_index_history``
    从 opentdx ``BOARD_TYPE.GN`` 的 ``stock_kline`` 拉取）。只有数据集目录里
    确实带了这份文件才走这里；否则返回空 dict，调用方回退旧等权代理。

    日涨幅按官方指数收盘价逐日算，并四舍五入到 2 位，与 live
    ``board_rows`` 的 ``(price/pre_close-1)*100`` 完全一致。
    """
    if not ds.source_dir:
        return {}
    path = Path(ds.source_dir) / "board_kline.json"
    if not path.exists():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    boards = doc.get("boards") if isinstance(doc, dict) else doc
    if not isinstance(boards, dict):
        return {}
    out: dict[str, list[tuple[str, float]]] = {}
    for sym, payload in boards.items():
        bars = (payload or {}).get("bars") if isinstance(payload, dict) else payload
        if not isinstance(bars, list) or len(bars) < 2:
            continue
        pts: list[tuple[str, float]] = []
        for i in range(1, len(bars)):
            try:
                prev = float(bars[i - 1][1])
                cur = float(bars[i][1])
                day = str(bars[i][0])[:10]
            except (TypeError, ValueError, IndexError):
                continue
            if prev > 0 and cur > 0:
                pts.append((day, round((cur / prev - 1) * 100, 2)))
        if pts:
            out[str(sym)] = pts
    return out


def board_series(ds: Dataset) -> dict[str, list[tuple[str, float]]]:
    """板块日收益序列：优先官方概念指数历史，没有才回退成分股等权代理。

    :return: ``{board_symbol: [(date, chg_pct), ...]}``，按日期升序
    """
    official = official_board_series(ds)
    if official:
        return official
    if not ds.boards:
        return {}
    # board_symbol -> {date: [chgs]}
    acc: dict[str, dict[str, list[float]]] = {}
    for code, bl in ds.boards.items():
        bars = ds.klines.get(code) or []
        if len(bars) < 2:
            continue
        for i in range(1, len(bars)):
            pre = bars[i - 1]["c"]
            if pre <= 0:
                continue
            chg = (bars[i]["c"] / pre - 1) * 100
            for b in bl[:8]:
                sym = str(b.get("board_symbol") or "")
                if not sym:
                    continue
                acc.setdefault(sym, {}).setdefault(bars[i]["d"], []).append(chg)
    out: dict[str, list[tuple[str, float]]] = {}
    for sym, by_day in acc.items():
        if len(by_day) < 20:                 # 有效天数太少 → 丢弃
            continue
        # 成分股数量检查：取中位数（个别日子缺数据不该让整块板块消失）
        counts = sorted(len(v) for v in by_day.values())
        if counts[len(counts) // 2] < _MIN_BOARD_MEMBERS:
            continue
        out[sym] = [(d, round(sum(v) / len(v), 4)) for d, v in sorted(by_day.items())]
    return out


def board_names(ds: Dataset) -> dict[str, str]:
    """board_symbol → 板块中文名。"""
    names: dict[str, str] = {}
    for bl in ds.boards.values():
        for b in bl:
            sym = str(b.get("board_symbol") or "")
            nm = str(b.get("board_name") or "")
            if sym and nm and sym not in names:
                names[sym] = nm
    return names


def persist_ratio(series: dict[str, list[tuple[str, float]]], date: str,
                  top_n: int = 8, days: int = 5, top_pct: float = 0.2,
                  sample: int = 40) -> float | None:
    """概念持续度：今日前 ``top_n`` 强板块，在过去 ``days`` 个交易日的「强度命中率」。

    W2 与 ``live/regime_factors.concept_persistence`` **同一抽样口径**：先取今日
    涨幅前 ``sample`` 个板块（live 为 top40，默认值相同），再在这批样本里按
    每个历史交易日的涨幅取前 ``top_pct`` 记「强」；只统计 `date` 之前
    ``days`` 个交易日（不含 date），避免当日收益泄漏。

    :return: 0~1；样本不足（可用板块 < 10 或历史天数 < 3）→ ``None``，不猜。
    """
    syms = [s for s, v in series.items() if any(d == date for d, _ in v)]
    if len(syms) < 10:
        return None
    # 建立 "日期 -> {sym: chg}" 的索引
    by_date: dict[str, dict[str, float]] = {}
    for sym in syms:
        for d, chg in series[sym]:
            by_date.setdefault(d, {})[sym] = chg
    all_dates = sorted(by_date)
    if date not in by_date:
        return None
    i = all_dates.index(date)
    hist = all_dates[max(0, i - days): i]          # 过去 days 日（不含当日）
    if len(hist) < 3:
        return None

    today_all = sorted(by_date[date].items(), key=lambda kv: (-kv[1], kv[0]))
    raw_today = today_all[:sample]
    # live 要求 as_of 之前至少有 days+1 根 K（含 base 日）才够算 days 个收益；
    # history 的 series 只有相邻收盘算出的「收益点」，等价条件是有 >=days 个收益点。
    # 否则「分母」会多算边角（真实全历史曾差3天）。
    eligible = {s for s, _ in raw_today
                if sum(1 for d, _ in series[s] if d < date) >= days}
    sampled = {s for s, _ in raw_today if s in eligible}
    if len(sampled) < 10:
        return None
    # live 的 ``_concepts_all`` 也只取今日涨幅前 40；样本外概念不再参与排名。
    # 但 today_top 仍从原始 top40 里取前 N（与 live 一样）；短历史票在下面逐日 skip。
    today_top = {s for s, _ in raw_today[:top_n]}

    hits = total = 0
    for d in hist:
        row = by_date[d]
        row_sample = [(s, v) for s, v in row.items() if s in sampled]
        if not row_sample:
            continue
        ranked = sorted(row_sample, key=lambda kv: (-kv[1], kv[0]))
        cut = max(1, int(len(ranked) * top_pct))
        strong = {s for s, _ in ranked[:cut]}
        for sym in today_top:
            if sym not in sampled or sym not in row:
                continue
            total += 1
            if sym in strong:
                hits += 1
    return round(hits / total, 4) if total else None


def dominance(ds: Dataset, pool: list[dict], date: str, top: int = 3) -> float | None:
    """龙头集中度：成交额前 ``top`` 名占候选池的比例（regime 的 ``dominance`` 因子）。

    候选池 = 当日涨停池 ∪ 当日涨幅前 50；与 live ``regime_factors.dominance``
    共用 ``regime_measure.dominance_from_rows``（W2，不再用全 A 成交额分母）。
    候选池太小（< 5）→ ``None``。
    """
    from kagent.strategy.regime_measure import dominance_from_rows

    rows = []
    for code, bars in ds.klines.items():
        b = None
        for x in bars:
            if x["d"] == date:
                b = x
                break
        if b is None:
            continue
        prev = ds.prev_bar(code, date)
        if not prev or prev["c"] <= 0:
            continue
        chg = (b["c"] / prev["c"] - 1) * 100
        rows.append({"code": code, "chg": chg, "amount": float(b.get("amount") or 0)})
    if len(rows) < 5:
        return None
    limit_codes = {s["code"] for s in pool}
    for r in rows:
        r["is_limit_up"] = r["code"] in limit_codes
    return dominance_from_rows(rows, top=top)


def proxy_plans(pool: list[dict], ds: Dataset, date: str, *, top_n: int = 3,
                min_boards: int = 1, require_sealed: bool = True,
                entry_style: str = "pullback") -> list[dict]:
    """由涨停池推出「次日关注标的」（**代理口径**，见模块文档）。

    规则（全部可复现，且**只读 D0 及以前的信息**）：
    1. 排除一字板（买不到，实盘口径同 `actionability.ONE_WORD`）；
    2. **只有封死且连板 ≥ ``min_boards`` 的票才挂单**（A 方案，第 7 轮）：
       实测封死→次日高开率 62.7%，未封死→29.9%；连板越高 gap 越大；
    3. 按连板数降序、成交额降序取前 ``top_n``；
    4. 买点：``entry_style="open"`` → 次日**开盘价**买入（区间放宽到开盘价附近）；
       ``entry_style="pullback"`` → 旧口径，当日收盘价 [−6%, −2%] 回踩买入。
    5. 止损取分板上限 ``MAX_STOP_PCT``，不另外发明。

    ## 为什么要改（为什么不是调参）

    2026-12-14 实测：现行「回踩挂单」只在次日 gap ≤ 0 时成交，而 gap ≤ 0 那一档
    的 T+1 收益是 **−2.125%**（35% 胜率），gap > 6% 那一档是 **+6.130%**（80% 胜率）。
    也就是说，回踩入场**系统性地只买进唯一亏钱的那些样本**。
    """
    from kagent.data.limit_rules import max_stop_pct

    cands = [s for s in pool if not s.get("one_word")]
    if require_sealed:
        # 缺失 ``sealed`` 一律**不放行**：这一条件是用来挡「次日大概率低开」的，
        # 拿不准就不挂单。上游 limit_up_pool 现在一定会给这个字段。
        cands = [s for s in cands if s.get("sealed") is True]
    if min_boards and min_boards > 1:
        cands = [s for s in cands if int(s.get("boards") or 0) >= min_boards]
    cands.sort(key=lambda s: (-s.get("boards", 0), -float(s.get("amount_yi") or 0)))
    plans = []
    for s in cands[:top_n]:
        stop_pct = -max_stop_pct(s["code"], s["name"])
        close = float(s["close"])
        plan = {
            "code": s["code"], "name": s["name"],
            "close": close,
            "stop": {"price": round(close * (1 + stop_pct / 100), 2), "pct": stop_pct},
            "stance": "ATTACK",
            "boards": s.get("boards", 0),
            "sealed": bool(s.get("sealed", True)),
        }
        if entry_style == "open":
            # 开盘价买入：区间给的是「开盘价附近可接受的范围」，判定由 ledger 的
            # entry_mode="open" 负责，这里的上沿仅用于展示。
            plan["entry"] = {"zone": [round(close * 0.90, 2), round(close * 1.10, 2)]}
            plan["entry_mode"] = "open"
        else:
            plan["entry"] = {"zone": [round(close * 0.94, 2), round(close * 0.98, 2)]}
            plan["entry_mode"] = "limit"
        plans.append(plan)
    return plans


def build_days(ds: Dataset, *, start: str = "", end: str = "",
               plan_kwargs: dict | None = None,
               plan_source=None) -> list[dict]:
    """把数据集重建为 ``run_backtest(days)`` 的输入。

    :param start/end: 只取这段区间内的交易日（含端点）。
    :param plan_kwargs: 透传给 :func:`proxy_plans` 的参数（A 方案对比用），
        例如 ``{"min_boards": 2, "require_sealed": True, "entry_style": "open"}``。
        缺省 = 旧口径（回踩挂单、不过滤）。**仅在未给 ``plan_source`` 时生效**。
    :param plan_source: 标的来源（``kagent.strategy.plan_source.PlanSource``）。
        缺省 = :class:`~kagent.strategy.plan_source.ProxySource`（涨停池代理口径，
        **语义与历史版本完全一致**）。

        为什么要这个参数（D15-01）：此前 ``plans`` 只能来自 ``proxy_plans()``，
        于是回测的标注变成了「涨停池」，**Kagent 自己的判断从未被回测过**。
        现在口径是一条显式的轴，每一天的结果都会带上 ``source`` 与 ``source_label``。
    """
    # 延迟 import：proxy 口径（缺省）不该为此多加载一个模块
    if plan_source is None:
        from kagent.strategy.plan_source import ProxySource

        plan_source = ProxySource(kwargs=dict(plan_kwargs or {}))

    days_all = [d for d in ds.trading_days if (not start or d >= start) and (not end or d <= end)]
    series = board_series(ds)          # 板块日收益序列（persist_ratio 用）
    out: list[dict] = []
    prev_limit_up: int | None = None
    for date in days_all:
        breadth = day_stats(ds, date)
        if breadth["n"] < 100:          # 样本太薄（早期日期覆盖率低）→ 跳过并说明
            continue
        pool = limit_up_pool(ds, date)
        conc = concentration(ds, pool)
        st_max = streak_max(ds, date, [s["code"] for s in pool])
        persist = persist_ratio(series, date) if series else None
        dom = dominance(ds, pool, date)
        # 标的来源现在由 plan_source 决定（缺省 proxy，语义不变）
        plans = plan_source(ds, date, limit_up_pool=pool, breadth=breadth)
        # ⚠️ D11-25 修：bars 必须覆盖**每一个计划标的**，且用**完整**日线（含未来）
        # 供兑现判定。早期版本只放「涨停池前 6 只」，导致 563 笔信号因
        # 「找不到 T+1 日线」全部 pending —— 那是数据裁剪造成的假象，不是
        # 「未来不可知」。决策期只用 date 及以前的数据由 backtest 侧保证。
        bars = {p["code"]: ds.klines.get(p["code"], []) for p in plans}
        out.append({
            "date": date,
            "breadth": breadth,
            "total_count": breadth["n"],
            "concentration": conc,
            "streak_max": st_max,
            "persist_ratio": persist,
            "dominance": dom,
            "prev_limit_up": prev_limit_up,
            "limit_up_pool": pool,
            "plans": plans,
            "bars": bars,
            # 口径随日透传：报告可以逐日回答「这天的标的是谁选的」
            "source": getattr(plan_source, "kind", "proxy"),
            "source_label": getattr(plan_source, "label", ""),
        })
        prev_limit_up = breadth["limit_up"]
    return out


def describe(ds: Dataset) -> dict:
    """数据集自检摘要（给 CLI 与文档用）。"""
    days = ds.trading_days
    stale_days = None
    if days:
        try:
            from datetime import date

            from kagent.data.calendar import prev_trading_day, trading_days_between

            ref = prev_trading_day(date.today())
            stale_days = 0 if days[-1] >= ref else max(
                0, trading_days_between(days[-1], ref) - 1)
        except Exception:  # noqa: BLE001 - 日历缺失只影响提示，不影响数据
            stale_days = None
    return {
        "meta": ds.meta,
        "stocks": len(ds.klines),
        "trading_days": len(days),
        "first": days[0] if days else "",
        "last": days[-1] if days else "",
        # 数据集落后最近一个已收盘交易日的交易日数（0 = 最新；None = 无法判断）
        "stale_trading_days": stale_days,
        "data_quality": ds.data_quality,
        "avg_bars": round(sum(len(v) for v in ds.klines.values()) / max(len(ds.klines), 1), 1),
        "with_boards": bool(ds.boards),
        "stocks_without_bars": 0,
        "fingerprint": ds.fingerprint,
    }
