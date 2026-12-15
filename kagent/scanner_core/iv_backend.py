"""``ComputeBackend`` 契约实现：把区间向量喂给 ``kagent.ivchannel.scan.IvScanner``。

``kagent/ivchannel/scan.py`` 定义协议，本模块实现它；``get_backend()`` 探测到
``kagent.scanner_core.iv_backend.ScannerBackend`` 就自动接管，扫描器本身
**一行都不用改**。

## 契约靠鸭子类型，不靠互相 import

本文件**不 import 任何 ``kagent.*``**：返回的对象只要带
``code / iv / z_pts / ... / hits`` 这些属性，就能被 ``scan.py`` 的 ``_flatten``
摊平，由 ``kagent.contracts.iv`` 的 pydantic 模型负责校验。
所以本模块可以脱离 Kagent 的业务代码独立测试。

唯一的例外是 :mod:`kagent.paths`（纯路径解析，无业务依赖）——
数据目录的解析必须**全仓库只有一份**，否则又会出现「同一个数仓七种写法」。

## 边界（必须遵守）

- **只用 <= 区间结束时刻的数据**（铁律 B2）；
- 价格走差分 VWAP（DEC-58）；
- 数据不足 → ``pending_missing=True``，不出方向（D3）；
- **不做横截面去均值**（那是 Kagent 的 P7 连携层的事）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from kagent import paths

from .baseline import build_baseline
from .bars import (
    TOTAL_MINUTES,
    aggregate_interval,
    build_day_bars,
    interval_slices,
    load_config_price_settings,
)
from .config import Interval, load_interval_table, load_sub_segments
from .features import (
    ContextState,
    IvVector,
    compute_context,
    price_state,
    volume_state,
)
from .rules import Fired, evaluate, gate_chain, load_thresholds

log = logging.getLogger(__name__)


@dataclass
class ContractHit:
    """对应 Kagent ``contracts/iv.py:RuleHit`` 的鸭子类型。"""

    rule_id: str
    rule_name: str
    direction: str
    strength: float
    evidence_level: str
    entered_kagent: bool = False
    basis: str = ""
    # 规则自带的确认/否证条件（``Fired.confirm`` / ``Fired.falsify``）。
    # 以前这两个字段在 _to_contract 里被丢掉，下游只看到「为什么触发」，
    # 看不到「什么情况下算错」——那是一半的信息。
    confirm: list[str] = field(default_factory=list)
    falsify: list[str] = field(default_factory=list)


@dataclass
class ContractFeature:
    """对应 Kagent ``IntervalFeature``。"""

    code: str
    iv: dict
    z_pts: float | None = None
    pctl120: float | None = None
    n_valid: int = 0
    iv_ret: float | None = None
    close_pos: float | None = None
    upper_shadow: float | None = None
    lower_shadow: float | None = None
    body_ratio: float | None = None
    suppressed_extreme: bool = False
    pending_missing: bool = False
    illiquid: bool = False
    hits: list[ContractHit] = field(default_factory=list)


def _opt(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


class ScannerBackend:
    """scanner 的计算层，实现 Kagent 的 ``ComputeBackend`` 协议。"""

    name = "scanner"

    def __init__(self, *, history_days: int = 20, min_valid: int = 5) -> None:
        self.intervals: list[Interval] = load_interval_table()
        self.subs = load_sub_segments()
        self.slices = interval_slices(self.intervals, self.subs)
        self.th = load_thresholds()
        cfg = load_config_price_settings()
        self.extreme_k = float(cfg.get("extreme_min_vol_multiple", 1.0) or 1.0)
        self.history_days = history_days
        self.min_valid = min_valid
        self._by_code = {iv.code: iv for iv in self.intervals}
        # 语境按 (hday) 缓存：全 A 日线 45 秒，绝不能在每个区间边界重算
        # （9 个边界 × 45s = 6.75 分钟，直接撞死性能预算）。
        self._ctx_cache: dict[str, dict[str, ContextState]] = {}
        # 历史分时同理：9 天 × 5573 只的矩阵构建是秒级开销，
        # 而一天有 9 个边界 —— 每个边界重读等于把 9 边界拖成 9 分钟。
        self._hist_cache: dict[str, dict] = {}
        self._base_cache: dict[tuple[str, str], dict] = {}
        self._today_cache = None
        self._today_fp = None

    # ── 主入口（契约方法）────────────────────────────────
    def features_for_interval(
        self,
        *,
        hday: str,
        iv,                      # kagent.contracts.iv.IntervalRef（鸭类型）
        snapshot: dict,
        intraday: dict[str, list[dict]],
    ) -> list[ContractFeature]:
        """算该区间、全市场的区间向量 + 规则命中。"""
        code = getattr(iv, "iv_code", None) or (iv.get("iv_code") if isinstance(iv, dict) else None)
        if code is None:
            raise ValueError("iv 缺少 iv_code")
        iv_obj = self._by_code.get(code)
        if iv_obj is None:
            raise ValueError(f"未知区间 {code}")
        ref = {
            "iv_idx": iv_obj.idx,
            "iv_code": iv_obj.code,
            "start": iv_obj.start.strftime("%H:%M"),
            "end": iv_obj.end.strftime("%H:%M"),
        }

        # 1) 今日分钟矩阵（按「行数指纹」缓存：同一份分时在 9 个边界复用）
        today_bars = self._today_bars(hday, intraday)
        if today_bars is None or today_bars.n == 0:
            return []

        keep_idx, _sub_idx = self.slices[code]

        # 2) 同时点基线（严格「同一区间」，DEC-16 / DEC-17）
        #
        #    快照优先：基线快照只存「每标的每区间的逐日累计量」(2.66MB)，
        #    读它 0.03s，还能直接供 pctl 用；只有没快照时才去读 20 天
        #    原始分钟明细（2670 万行，冷启动 200s+）。
        bkey = (hday, code)
        if bkey in self._base_cache:
            base_map = self._base_cache[bkey]
            hist_vols = self._base_cache.get((hday, code, "histvol")) or {}
        else:
            base_map = None
            hist_vols: dict[str, list[float]] = {}
            snap_hit = self._snapshot_baselines(hday, code)
            if snap_hit:
                base_map = snap_hit
                hist_vols = self._snapshot_hist_vols(hday, code)
            else:
                # 无快照：退回原始明细
                hist = self._history(hday)
                hist_series = {h: b for h, b in hist.items() if b.n}
                if hist_series:
                    base_map = build_baseline(
                        hist_series, iv_obj, keep_idx=keep_idx, min_valid=self.min_valid
                    )
                    for bars in hist_series.values():
                        if len(keep_idx) == 0:
                            break
                        sums = bars.vol[:, keep_idx].sum(axis=1)
                        for sym, v in zip(bars.symbols, sums):
                            if np.isfinite(v) and v > 0:
                                hist_vols.setdefault(sym, []).append(float(v))
            self._base_cache[bkey] = base_map or {}
            self._base_cache[(hday, code, "histvol")] = hist_vols  # type: ignore[index]

        if not base_map:
            return []

        # 4) 语境（日线，盘前一次）
        ctx_map = self._load_context(hday)

        # 5) 逐标的算特征 + 跑规则
        out: list[ContractFeature] = []
        for si, sym in enumerate(today_bars.symbols):
            agg = aggregate_interval(today_bars, si, iv_obj, keep_idx,
                                     extreme_min_vol_multiple=self.extreme_k)
            ps = price_state(agg)
            vs = volume_state(
                agg.volume,
                base_map.get(sym),
                np.asarray(hist_vols.get(sym, []), dtype=np.float64),
                minute_vol=today_bars.vol[si, keep_idx] if len(keep_idx) else None,
            )
            cs = ctx_map.get(sym) or ContextState()
            vec = IvVector(code=sym, iv_code=code, iv_idx=iv_obj.idx,
                           vol=vs, px=ps, ctx=cs, illiquid=agg.illiquid)
            vec.suppressed = agg.suppressed_extreme  # type: ignore[attr-defined]

            blocked = gate_chain(vec)
            hits: list[ContractHit] = []
            if not blocked:
                for f in evaluate(vec, self.th):
                    hits.append(_to_contract(f))

            out.append(ContractFeature(
                code=sym,
                iv=ref,
                z_pts=_opt(vs.z_pts),
                pctl120=_opt(vs.pctl120),
                n_valid=vs.n_valid,
                iv_ret=_opt(ps.iv_ret),
                close_pos=_opt(ps.close_pos),
                upper_shadow=_opt(ps.upper_shadow),
                lower_shadow=_opt(ps.lower_shadow),
                body_ratio=_opt(ps.body_ratio),
                suppressed_extreme=agg.suppressed_extreme,
                pending_missing=bool(vs.pending_missing),
                illiquid=agg.illiquid,
                hits=hits,
            ))
        return out

    # ── 数据装载 ────────────────────────────────────────
    def _snapshot_hist_vols(self, hday: str, iv_code: str) -> dict[str, list[float]]:
        """从快照取「每标的逐日区间累计量」，供 pctl120 用（避免再去读原始明细）。"""
        try:
            # 绝对导入：本包现在就在 kagent 里，不再依赖 scanner 仓库里「顶层
            # scanner_core」的相对位置（改造前这里只能 import 顶层名）。
            from kagent.ivchannel.snapshot import load_snapshot
        except ImportError:  # pragma: no cover - snapshot 是同仓库模块，理论不缺
            return {}
        snap = load_snapshot(hday)
        if snap is None or iv_code not in snap["iv_codes"]:
            return {}
        j = list(snap["iv_codes"]).index(iv_code)
        mat = np.asarray(snap["vol_matrix"])[:, :, j]      # (D, N)
        out: dict[str, list[float]] = {}
        for i, sym in enumerate(snap["symbols"]):
            col = mat[:, i]
            col = col[np.isfinite(col) & (col > 0)]
            if col.size:
                out[sym] = [float(x) for x in col]
        return out

    def _snapshot_baselines(self, hday: str, iv_code: str) -> dict | None:
        """从基线快照取同时点基线；没有快照返回 None。

        快照只存了「每个标的每个区间的逐日累计量」，μ/σ/n_valid 即时算，
        所以既省空间又不丢灵活性（换 min_valid 不需要重建快照）。
        """
        if ("snapmiss", hday) in self._base_cache:
            return None
        try:
            from kagent.ivchannel.snapshot import (
                baselines_from_snapshot,
                load_snapshot,
            )
        except ImportError:  # pragma: no cover
            return None
        snap = load_snapshot(hday)
        if snap is None:
            # 记一次空命中，避免每个区间都去试一次文件系统
            self._base_cache[("snapmiss", hday)] = True  # type: ignore[assignment]
            return None
        bl = baselines_from_snapshot(snap, iv_code, min_valid=self.min_valid)
        return bl or None

    def _today_bars(self, hday: str, intraday: dict[str, list[dict]]):
        """今日分钟矩阵缓存。

        实时场景下每 30 秒分时会增量变化，所以用「标的数 + 总行数」做指纹，
        指纹不变就复用；指纹一变就重建（对应盘中数据更新）。
        """
        n_rows = sum(len(v or []) for v in (intraday or {}).values())
        fp = (hday, len(intraday or {}), n_rows)
        if self._today_fp == fp and self._today_cache is not None:
            return self._today_cache
        bars = build_day_bars(_flatten_intraday(intraday))
        self._today_fp = fp
        self._today_cache = bars
        return bars

    def _history(self, hday: str) -> dict:
        """带缓存的历史矩阵（同一交易日内多次边界扫描共用）。"""
        if hday not in self._hist_cache:
            self._hist_cache[hday] = self._load_history(hday, exclude_today=True)
        return self._hist_cache[hday]

    def _load_history(self, hday: str, *, exclude_today: bool = True) -> dict:
        """读近 N 个交易日分时（分时目录与回补同源，见 :func:`kagent.paths.intraday_dir`）。"""
        root = paths.intraday_dir()
        if not root.exists():
            return {}
        files = sorted(root.glob("*.parquet"))[-self.history_days * 2:]
        out = {}
        for f in files:
            d = f.stem
            # 铁律 B2：**只能用 hday 之前的数据**。原实现只排除了「当天」，
            # 回补/重跑后目录里会出现 hday 之后的文件，会被当成基线样本——
            # 这是典型的未来函数，必须按字符串比较整段截断。
            if d >= hday:
                continue
            try:
                import pyarrow.parquet as pq

                rows = pq.read_table(
                    f, columns=["symbol_key", "time", "price", "vol", "avg"]
                ).to_pylist()
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.scanner_core.iv_backend:323', exc, kind="degraded")
                continue
            out[d] = build_day_bars(rows)
        return dict(sorted(out.items())[-self.history_days:])

    def _load_context(self, hday: str) -> dict[str, ContextState]:
        """从日线算语境（盘前一次、全天冻结，SPEC §1）。

        三级缓存：内存 → ``var/context/{hday}.npz`` → 现算落盘。
        """
        if hday in self._ctx_cache:
            return self._ctx_cache[hday]
        cached = _read_context_npz(hday)
        if cached is not None:
            self._ctx_cache[hday] = cached
            return cached
        out = self._compute_context(hday)
        if out:
            _write_context_npz(hday, out)
        self._ctx_cache[hday] = out
        return out

    def _compute_context(self, hday: str) -> dict[str, ContextState]:
        """从日线现算语境。找不到日线目录时返回空（规则会因 ctx_ok=False 被门控拦下）。"""
        root = paths.kline_dir()
        if not root.exists():
            log.info("[iv] 日线目录不存在（%s）：语境为空，价格类规则会被门控拦下", root)
            return {}
        out: dict[str, ContextState] = {}
        try:
            import pyarrow.parquet as pq
        except Exception:  # noqa: BLE001
            return {}
        files = sorted(root.glob("*.parquet"))
        blank = 0
        for f in files:
            try:
                t = pq.read_table(
                    f, columns=["dt", "high", "low", "close", "symbol_key"]
                ).to_pandas()
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.scanner_core.iv_backend:365', exc, kind="degraded")
                continue
            if len(t) < 20:
                continue
            t = t.sort_values("dt")
            # 只用 <= 昨日 的数据（禁止未来函数，铁律 B2）
            past = t[t["dt"].astype(str) < hday]
            if len(past) < 20:
                continue
            # ⚠️ 键必须用文件里的 symbol_key（"SZ.000001"），不能用文件名
            # （"1_600555"）——分时矩阵用的是前者，对不上就整批被门控拦下。
            #
            # 而且必须取**唯一的** symbol_key：以前直接取 ``iloc[-1]`` 并把整张表
            # 喂给 compute_context，只要文件里混了不止一只票（或 symbol_key 缺失
            # 时退化成文件名），算出来的语境就是「几只票的日线首尾拼接」。
            if "symbol_key" not in t.columns:
                blank += 1
                continue
            keys = t["symbol_key"].astype(str)
            sym = str(keys.iloc[-1])
            if keys.nunique() != 1:
                blank += 1
                continue
            out[sym] = compute_context(
                past["high"].to_numpy(), past["low"].to_numpy(),
                past["close"].to_numpy(),
            )
        if blank:
            log.info("[iv] %s 语境：%d 个日线文件 symbol_key 缺失或混入多只票，已跳过", hday, blank)
        return out


def _context_cache_path(hday: str):
    """语境缓存路径（``<var>/context/{hday}.npz``，见 :func:`kagent.paths.context_dir`）。"""
    base = paths.context_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{hday}.npz"


def _write_context_npz(hday: str, ctx: dict[str, ContextState]) -> None:
    """把语境矩阵落盘（一次读全，避免每边界重算）。"""
    try:
        syms = np.array(sorted(ctx), dtype=object)
        arr = np.array([
            [ctx[s].pos120, ctx[s].pos250,
             {"up": 1.0, "down": -1.0, "range": 0.0}[ctx[s].trend],
             {"early": 1.0, "mid": 0.0, "late": -1.0}[ctx[s].phase],
             {"high": 1.0, "normal": 0.0, "low": -1.0}[ctx[s].vol_state],
             {"low": 1.0, "mid": 0.0, "high": -1.0}[ctx[s].position]]
            for s in syms
        ], dtype=np.float64)
        np.savez_compressed(_context_cache_path(hday), syms=syms, arr=arr)
    except Exception as exc:  # noqa: BLE001 - 落盘失败不影响计算
        log.info("[iv] %s 语境缓存落盘失败（不影响本次计算）：%s", hday, exc)


def _read_context_npz(hday: str) -> dict[str, ContextState] | None:
    p = _context_cache_path(hday)
    if not p.exists():
        return None
    try:
        z = np.load(p, allow_pickle=True)
        syms, arr = z["syms"], z["arr"]
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] 语境缓存读取失败，退回现算（%s）：%s", p, exc)
        return None
    trend = {1.0: "up", -1.0: "down", 0.0: "range"}
    phase = {1.0: "early", 0.0: "mid", -1.0: "late"}
    volst = {1.0: "high", 0.0: "normal", -1.0: "low"}
    pos = {1.0: "low", 0.0: "mid", -1.0: "high"}
    out: dict[str, ContextState] = {}
    for s, row in zip(syms, arr):
        out[str(s)] = ContextState(
            pos120=float(row[0]), pos250=float(row[1]),
            trend=trend.get(float(row[2]), "range"),
            phase=phase.get(float(row[3]), "mid"),
            vol_state=volst.get(float(row[4]), "normal"),
            position=pos.get(float(row[5]), "mid"),
        )
    return out


def _flatten_intraday(intraday: dict[str, list[dict]]) -> list[dict]:
    """Kagent 传进来的 ``{sym: rows}`` → 长表（补上 symbol_key）。"""
    rows: list[dict] = []
    for sym, lst in (intraday or {}).items():
        for r in lst or []:
            if "symbol_key" not in r:
                r = {**r, "symbol_key": sym}
            rows.append(r)
    return rows


def _to_contract(f: Fired, *, entered_kagent: bool = False) -> ContractHit:
    """把扫描层的 ``Fired`` 转成契约层的 ``ContractHit``。

    :param entered_kagent: 这条命中是否被 Kagent 决策链采用。

    ⚠️ 这个字段以前**硬编码为 False**，注释写着「只记录是否被采用」，
    但没有任何地方会把它改成 True —— 于是四个交易日 197,253 条命中里
    ``entered_kagent`` **100% 为 False**。结果区间扫描对「判断力」的贡献
    永远是零，它只是一份行情存档（复盘 §五 🔴 第一条）。

    现在由调用方决定（见 ``ivchannel/scan.py`` 与 ``live/iv_evidence.py``）。
    """
    return ContractHit(
        rule_id=f.rule_id, rule_name=f.rule_name, direction=f.direction,
        strength=float(f.strength), evidence_level=f.evidence_level,
        entered_kagent=bool(entered_kagent), basis=f.basis,
        confirm=list(f.confirm or []), falsify=list(f.falsify or []),
    )


__all__ = ["ScannerBackend", "ContractFeature", "ContractHit", "TOTAL_MINUTES"]
