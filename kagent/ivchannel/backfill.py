"""静默回补历史分时（融合方案 B2 / G1 / 硬约束 C5）。

**静默的含义**（逐条对应验收）：

1. **不阻塞启动**：调用方异步启动，启动路径不等它；
2. **不弹窗、不刷 SSE**：只写一行日志 + 更新内存里的 :class:`BackfillStatus`；
3. **断点续补**：已有文件里已有的标的跳过，中断重启不重头拉；
4. **限速**：单连接，默认 ≤ ``IV_BACKFILL_QPS``（15 QPS），避免把 opentdx
   打爆影响 Kagent 主链路的行情取数；
5. **只在非交易时段跑**：盘中启动不发起回补（避免抢行情连接的带宽），
   等收盘后由调用方再次触发。

数据写入：``{IV_INTRADAY_DIR}/{hday}.parquet``，列为
``symbol_key / time / price / vol / avg``（与 scanner research 脚本的读法一致）。
**已有文件做合并**，不覆盖——这样断点续补天然成立。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from kagent.contracts.iv import BackfillStatus, CoverageReport
from kagent.ivchannel.coverage import (
    DEFAULT_HDAYS_REQUIRED,
    DEFAULT_MIN_SYMBOLS,
    check_coverage,
    expected_hdays,
    intraday_dir,
)

log = logging.getLogger(__name__)

DEFAULT_QPS = float(os.environ.get("IV_BACKFILL_QPS", "15"))
# 盘中不发起回补（把连接让给主链路）；可用 IV_BACKFILL_ALWAYS=1 强制
ALWAYS = os.environ.get("IV_BACKFILL_ALWAYS", "0") == "1"


# 数仓 ``db/data/intraday`` 的实际列（2026-10-19 实测）。回补必须与之同构，
# 否则下游按列名/类型读取时会分成两套数据。
_WAREHOUSE_COLUMNS = [
    "time", "price", "avg", "vol", "momentum", "datetime", "symbol_key", "source", "dt", "_rn",
]


def _norm_hms(v) -> str:
    """``"9:5"`` / ``"09:30"`` / ``"09:30:00"`` → ``"HH:MM:SS"``。"""
    parts = str(v).strip().split(":")
    h = int(parts[0]) if parts and parts[0] != "" else 0
    m = int(parts[1]) if len(parts) > 1 and parts[1] != "" else 0
    s = int(parts[2]) if len(parts) > 2 and parts[2] != "" else 0
    return f"{h:02d}:{m:02d}:{s:02d}"


def _today_str() -> str:
    """当日交易日字符串（回补完成后，快照以「下一个要扫描的日期」命名）。"""
    from datetime import datetime as _dt

    return _dt.now().strftime("%Y-%m-%d")


def _align_schema(df, hday: str):
    """把回补数据对齐成数仓 schema（列顺序 + 类型 + 派生列）。

    ⚠️ 实现要点：派生列一律用 **concat/assign 一次性生成**，不用 `df[c] = ...` 原地赋值。
    原地赋值在「已存在同名列且 dtype 冲突」时会抛
    ``Shape of new values must be compatible with manager shape``
    （回补中途崩溃的真凶：existing 经多次 concat 后列 dtype 被降级为 object）。

    - ``vol`` → int64（数仓是 int64；接口给的是 float）
    - ``momentum`` 补 0.0（数仓存 0.0，本系统不用，保持同构）
    - ``datetime = dt + time``、``dt = hday``、``source = "backfill"``、``_rn`` 序号
    """
    import pandas as pd

    df = df.copy()
    df["vol"] = pd.to_numeric(df["vol"], errors="coerce").fillna(0).astype("int64")
    df["symbol_key"] = df["symbol_key"].astype(str)

    # time 混合类型（time 对象 + 字符串）→ 逐值规范化成 datetime.time
    def _to_time(v):
        if isinstance(v, str):
            from datetime import time as _t

            h, m, sec = (int(x) for x in _norm_hms(v).split(":"))
            return _t(h, m, sec)
        return v

    df["time"] = df["time"].map(_to_time)

    # 用 assign 一次性生成派生列（不做逐列原地赋值）
    d = pd.Timestamp(hday)
    times = df["time"].tolist()
    n = len(df)
    derived = pd.DataFrame({
        "dt": pd.Series([d.date()] * n, index=df.index, dtype="object"),
        "datetime": pd.Series(
            [pd.Timestamp.combine(d.date(), t) for t in times], index=df.index
        ),
        "momentum": pd.Series([0.0] * n, index=df.index, dtype="float64"),
        "source": pd.Series(["backfill"] * n, index=df.index, dtype="object"),
        "_rn": df.groupby("symbol_key").cumcount().add(1).astype("int64"),
    })
    # 丢掉旧的派生列再拼，避免 concat 产生重复列
    base_cols = ["time", "price", "avg", "vol", "symbol_key"]
    base = df[[c for c in base_cols if c in df.columns]].copy()
    out = pd.concat([base, derived], axis=1)
    for c in _WAREHOUSE_COLUMNS:
        if c not in out:
            out[c] = pd.Series([None] * len(out), index=out.index, dtype="object")
    return out[_WAREHOUSE_COLUMNS]


def to_warehouse_table(df):
    """把对齐后的 DataFrame 写成**与数仓完全同构**的 Arrow 表。

    pandas 默认把字符串写成 ``large_string``（数仓是 ``string``），
    先转 Arrow 再 cast，才能让两套数据的 pyarrow 类型逐字段相等。
    """
    import pyarrow as pa

    schema = pa.schema([
        ("time", pa.time64("us")), ("price", pa.float64()), ("avg", pa.float64()),
        ("vol", pa.int64()), ("momentum", pa.float64()),
        ("datetime", pa.timestamp("us")), ("symbol_key", pa.string()),
        ("source", pa.string()), ("dt", pa.date32()), ("_rn", pa.int64()),
    ])
    tbl = pa.Table.from_pandas(df[_WAREHOUSE_COLUMNS], preserve_index=False)
    tbl = tbl.select(_WAREHOUSE_COLUMNS).cast(schema)
    return tbl


def _is_trading_hours(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    hm = now.hour * 60 + now.minute
    morning = 9 * 60 + 15 <= hm < 11 * 60 + 35
    afternoon = 12 * 60 + 55 <= hm < 15 * 60 + 10
    return morning or afternoon


class BackfillWorker:
    """单例后台回补线程。线程安全：``status()`` 可被任意线程读取。"""

    def __init__(self, qps: float = DEFAULT_QPS) -> None:
        self._qps = max(1.0, qps)
        self._min_interval = 1.0 / self._qps
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._status = BackfillStatus()
        self._stop = threading.Event()

    # ── 对外 ────────────────────────────────────────────────
    @property
    def running(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    def status(self) -> BackfillStatus:
        with self._lock:
            st = self._status.model_copy()
        return st.model_copy(update={"running": self.running})

    def start_if_needed(
        self, rep: CoverageReport | None = None, *, force: bool = False
    ) -> bool:
        """覆盖不足则启动后台回补。返回 True = 本次启动了线程。

        **不阻塞**：立刻返回。``rep`` 传入已有的自检结果，避免重复扫文件。
        """
        if self.running:
            return False
        if os.environ.get("KAGENT_API_TEST_MODE") == "1":
            # 与 app lifespan 同一隔离纪律：测试模式不启动会读生产 canonical
            # 的静默回补线程，否则 pytest 退出前会留下巨大的后台快照重建。
            log.info("[iv] 测试模式：不启动真实回补线程")
            return False
        rep = rep or check_coverage()
        if rep.sufficient and not force:
            return False
        if not force and not ALWAYS and _is_trading_hours():
            log.info("[iv] 分时覆盖 %d/%d 日，盘中暂不回补（收盘后自动补）",
                     rep.hdays_available, rep.hdays_required)
            return False
        with self._lock:
            self._status = BackfillStatus(
                running=True,
                started_at=datetime.now().isoformat(timespec="seconds"),
                target_hdays=list(rep.missing_hdays),
                total_symbols=0,
            )
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(list(rep.missing_hdays),), name="iv-backfill", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    # ── 主循环 ──────────────────────────────────────────────
    def _run(self, hdays: list[str]) -> None:
        base = intraday_dir()
        base.mkdir(parents=True, exist_ok=True)
        try:
            symbols = self._symbols()
        except Exception as exc:  # noqa: BLE001 - 标的发现失败也必须收口状态
            log.warning("[iv] 回补异常退出：%s", exc)
            with self._lock:
                self._status.last_error = str(exc)
                self._status.finished_at = datetime.now().isoformat(timespec="seconds")
                self._status.current = None
            return
        with self._lock:
            self._status.total_symbols = len(symbols)
        if not symbols:
            # 没有标的清单 → 一天也补不了。**不能**让 ``_backfill_one`` 的
            # ``missing == []`` 把 20 天全部标成 done（2026-12-15 假完成）。
            # 直接在 try/finally 之前返回：不能因为“空清单”走进 finally 的
            # “回补完成 → 重建基线/分钟复盘”，那会在测试里读生产库，
            # 也会在生产里白跑一次全量重建（实测 2.7GB、3 分钟不返回）。
            with self._lock:
                self._status.last_error = "标的清单为空：无法回补（未抓取任何分时）"
                self._status.finished_at = datetime.now().isoformat(timespec="seconds")
                self._status.current = None
            log.warning("[iv] 回补跳过：标的清单为空（不写 done_hdays）")
            return
        try:
            # 单日失败（如 Windows 杀软/索引器短暂锁住 parquet，导致 tmp.replace
            # 报 WinError 5）不应中断全部回补：记下失败日，全部跑完后再试一轮。
            pending = list(hdays)
            for attempt in range(2):
                failed: list[str] = []
                for hday in pending:
                    if self._stop.is_set():
                        break
                    try:
                        self._backfill_one(hday, symbols, base)
                    except Exception as exc:  # noqa: BLE001 - 单日失败继续下一日
                        log.warning("[iv] 回补 %s 失败（第 %d 轮）：%s", hday, attempt + 1, exc)
                        failed.append(hday)
                        with self._lock:
                            self._status.last_error = f"{hday}: {exc}"
                pending = failed
                if not pending or self._stop.is_set():
                    break
                if attempt == 0:
                    log.info("[iv] 回补重试 %d 个失败日：%s", len(pending), ",".join(pending))
        except Exception as exc:  # noqa: BLE001 - 回补失败绝不允许影响主进程
            log.warning("[iv] 回补异常退出：%s", exc)
            with self._lock:
                self._status.last_error = str(exc)
        finally:
            with self._lock:
                self._status.finished_at = datetime.now().isoformat(timespec="seconds")
                self._status.current = None
            rep = check_coverage()
            log.info("[iv] 分时覆盖 %d/%d 日%s",
                     rep.hdays_available, rep.hdays_required,
                     "，回补完成" if rep.sufficient else "，回补结束仍有缺口")
            if rep.sufficient and self._stop.is_set():
                # stop() 后旧实现仍会继续跑 20 天全市场矩阵重建；停止即退出。
                log.info("[iv] 回补已停止，跳过基线快照/分钟复盘重建")
                return
            # 回补完成 → 立刻建基线快照：下次启动读快照只要 0.03s，
            # 而不是花 200s 重建 20 天矩阵（实测 247MB → 2.66MB）。
            if rep.sufficient:
                try:
                    from kagent.ivchannel.snapshot import build_snapshot

                    info = build_snapshot(_today_str())
                    log.info("[iv] 基线快照已生成：%s（%.2f MB, %d 只 × %d 区间）",
                             info["path"], info["size_mb"], info["n_symbols"],
                             len(info["iv_codes"]))
                except Exception as exc:  # noqa: BLE001 - 快照失败不影响回补结果
                    log.info("[iv] 基线快照生成失败（不影响扫描）：%s", exc)
                # 回补完成 → 顺手把最近一个已收盘交易日的分钟复盘中间件建出来。
                # 只建「已经走完的那一天」；当天盘中不碰（分时还在变化）。
                try:
                    from datetime import date as _date

                    from kagent.data.calendar import prev_trading_day
                    from kagent.live import minute_review

                    target = str(prev_trading_day(_date.today().isoformat()))
                    doc = minute_review.build_day(target)
                    log.info("[iv] 分钟复盘 %s：%s", target,
                             "ok" if doc.get("available") else str(doc.get("reason") or "unavailable"))
                except Exception as exc:  # noqa: BLE001 - 中间件失败不影响回补
                    log.info("[iv] 分钟复盘生成失败（不影响回补）：%s", exc)

    def _symbols(self) -> list[str]:
        """全 A 标的列表。

        优先级：
        1. **已有分时文件里的标的** ∪ **行情快照缓存 `_rows`**（并集，统一成
           数仓键 ``SZ.000001``）；
        2. 数仓 ``dim_symbol.parquet``（若可用）。

        2026-12-15 实测：``data/intraday`` 为空、``dim_symbol`` 不存在 → 旧代码
        返回 [] → 20 个 hday 全被标 done（假完成）。另：**不能**「已有文件非空
        就 return」——部分文件只有 4000 只时会把全量 5581 锁死（续补丢 1500 只）。
        """
        base = intraday_dir()
        out: set[str] = set()
        for f in sorted(base.glob("*.parquet"))[-5:]:     # 最近 5 个日文件足够覆盖全 A
            try:
                import pyarrow.parquet as pq

                t = pq.read_table(f, columns=["symbol_key"])
                out.update(str(x) for x in t.column("symbol_key").to_pylist() if x)
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.ivchannel.backfill:255', exc, kind="degraded")
                continue
        # 快照全量行（market_snapshot._rows）与已有文件做**并集**；code → SZ.xxxxxx
        try:
            from kagent.ivchannel.datasource import _warehouse_key
            from kagent.live import service as _svc

            snap_file = _svc.CACHE_DIR / "market_snapshot.json"
            if snap_file.exists():
                doc = json.loads(snap_file.read_text(encoding="utf-8"))
                snap = doc.get("value") or doc
                rows = (snap.get("_rows") or snap.get("stocks")
                        or snap.get("items") or [])
                for r in rows:
                    if isinstance(r, dict) and r.get("code"):
                        try:
                            out.add(_warehouse_key(str(r["code"])))
                        except Exception:  # noqa: BLE001 - 键转换失败就用原 code
                            out.add(str(r["code"]))
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults

            _faults.record('silent.ivchannel.backfill:_symbols_snapshot', exc,
                           kind="degraded")
        if out:
            return sorted(out)
        try:
            import pyarrow.parquet as pq

            p = base.parent / "dim_symbol.parquet"
            if p.exists():
                t = pq.read_table(p)
                if t.num_rows > 100 and "symbol_key" in t.column_names:
                    return sorted({str(x) for x in t.column("symbol_key").to_pylist() if x})
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.ivchannel.backfill:269', exc, kind="degraded")
        return []

    def _backfill_one(self, hday: str, symbols: list[str], base: Path) -> None:
        """补一个交易日。已有文件做**合并**（断点续补靠这条）。"""
        with self._lock:
            self._status.current = hday
            self._status.done_symbols = 0
            self._status.failed_symbols = 0

        existing = self._load_existing(hday, base)
        # 一次性建集合（原写法在列表推导里每只重建一次 set，5573 只 × 1.3M 行会卡死）
        have = set(existing["symbol_key"].astype(str)) if len(existing) else set()
        missing = [s for s in symbols if s not in have]
        if not missing:
            with self._lock:
                self._status.done_hdays.append(hday)
            return

        fetched = []
        n = len(missing)
        # **每 FLUSH_EVERY 只落一次盘**：否则中断（关进程/断网/被 kill）会丢掉
        # 整天进度，断点续补形同虚设。实测单只 19ms，落盘间隔取 200 只 ≈ 4 秒一次。
        FLUSH_EVERY = int(os.environ.get("IV_FLUSH_EVERY", "800"))
        merged = existing
        for i, sym in enumerate(missing):
            if self._stop.is_set():
                break
            rows = self._fetch(sym, hday)
            if rows:
                fetched.append(rows)
                with self._lock:
                    self._status.done_symbols = i + 1
            else:
                with self._lock:
                    self._status.failed_symbols += 1
            time.sleep(self._min_interval)  # 限速
            if fetched and (i + 1) % FLUSH_EVERY == 0:
                merged = self._merge_write(hday, merged, fetched, base)
                fetched = []

        if fetched or merged is existing:
            self._merge_write(hday, merged, fetched, base)
        # 以「写完后文件里的标的数」判定这一天是否补齐
        from kagent.ivchannel.coverage import _day_symbol_count

        if _day_symbol_count(hday, base) >= DEFAULT_MIN_SYMBOLS:
            with self._lock:
                self._status.done_hdays.append(hday)

    def _load_existing(self, hday: str, base: Path):
        import pandas as pd

        p = base / f"{hday}.parquet"
        if p.exists():
            try:
                return pd.read_parquet(p)
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.ivchannel.backfill:329', exc, kind="degraded")
        return pd.DataFrame(columns=["symbol_key", "time", "price", "vol", "avg"])

    def _fetch(self, sym: str, hday: str) -> list[dict] | None:
        """拉一只票某一日的分时。失败返回 None（由调用方计失败）。"""
        try:
            from kagent.ivchannel.datasource import fetch_intraday

            return fetch_intraday(sym, hday)
        except Exception:  # noqa: BLE001
            return None

    def _merge_write(self, hday: str, existing, fetched: list, base: Path):
        """增量落盘并**返回合并后的 DataFrame**（作为下一轮增量合并的基线）。

        断点续补靠两件事：① 每次只补文件里没有的标的；② 每 N 只就原子替换一次文件。
        """
        import pandas as pd

        p = base / f"{hday}.parquet"
        parts = []
        if existing is not None and len(existing):
            parts.append(existing)
        for rows in fetched:
            if rows:
                parts.append(pd.DataFrame(rows))
        if not parts:
            return existing
        df = pd.concat(parts, ignore_index=True)
        df = df.drop_duplicates(subset=["symbol_key", "time"], keep="last")
        df = _align_schema(df, hday)
        tmp = p.with_suffix(".parquet.tmp")
        try:
            import pyarrow.parquet as pq

            pq.write_table(to_warehouse_table(df), tmp)
        except Exception:  # noqa: BLE001 - 严格同构失败则退回普通写法
            df.to_parquet(tmp, index=False)
        # 原子替换：中断不会留下半个文件。Windows 上目标文件偶发被杀软/索引器
        # 短暂占用（WinError 5），重试几次；仍失败再由调用方记为失败日、后续重试。
        for attempt in range(6):
            try:
                tmp.replace(p)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.5 * (attempt + 1))
        return _align_schema(pd.read_parquet(p), hday)


# ── 进程级单例 ────────────────────────────────────────────
_WORKER: BackfillWorker | None = None
_WORKER_LOCK = threading.Lock()


def worker() -> BackfillWorker:
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is None:
            _WORKER = BackfillWorker()
        return _WORKER


def startup_check() -> CoverageReport:
    """启动钩子调用的唯一入口（融合方案 B3）。

    **必须在 ≤2 秒内返回**：只做文件存在性 + 标的数检查，不做任何网络请求；
    不足则**异步**拉起回补，立刻返回自检结果。
    """
    t0 = time.perf_counter()
    rep = check_coverage(backfill_running=worker().running)
    started = worker().start_if_needed(rep)
    rep = check_coverage(backfill_running=worker().running) if started else rep
    elapsed = time.perf_counter() - t0
    if rep.sufficient:
        log.info("[iv] 分时覆盖 %d/%d 日，回补完成", rep.hdays_available, rep.hdays_required)
    elif started:
        log.info("[iv] 分时覆盖 %d/%d 日，后台回补中", rep.hdays_available, rep.hdays_required)
    else:
        log.info("[iv] 分时覆盖 %d/%d 日，未启动回补", rep.hdays_available, rep.hdays_required)
    log.debug("[iv] 启动自检耗时 %.0f ms", elapsed * 1000)
    return rep


__all__ = [
    "BackfillWorker",
    "worker",
    "startup_check",
    "backfill_date",
    "expected_hdays",
    "DEFAULT_HDAYS_REQUIRED",
]

def backfill_date(hday: str) -> dict:
    """运维用：同步补一天（手动触发 / 脚本调用），返回该日状态。"""
    w = worker()
    syms = w._symbols()
    base = intraday_dir()
    base.mkdir(parents=True, exist_ok=True)
    w._backfill_one(hday, syms, base)
    from kagent.ivchannel.coverage import _day_symbol_count

    return {"hday": hday, "symbols": len(syms),
            "written": _day_symbol_count(hday, base),
            "status": "ok" if _day_symbol_count(hday, base) >= DEFAULT_MIN_SYMBOLS else "partial"}
