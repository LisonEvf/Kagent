"""边界扫描器（融合方案 C2）。

**职责边界（重要）**：本模块只负责「到点、取数、调计算层、落库」这条管道，
**不实现任何量化计算**。差分 VWAP 重建、同时点基线、区间向量、规则匹配
全部由 ``kagent.scanner_core`` 提供（``bars / baseline / features / rules``）。

为什么不在 Kagent 里重写一遍计算：

1. 那会造出**第三套口径**——scanner 文档、Kagent 实现、研究脚本各一份，
   正是方案 R9（文档与代码漂移）要防的事故；
2. scanner 的 M1 任务就是这四个模块，重写等于白做；
3. 计算层一旦分叉，``docs/06_EVIDENCE.md`` 里的实测数字就再也没法对上号。

所以本模块定义**计算层契约**（:class:`ComputeBackend`），由
``kagent.scanner_core.iv_backend.ScannerBackend`` 实现。计算层缺失时扫描器**照常运行**，
但每次扫描都会落一条 ``backend_missing`` 元信息，UI 上明确显示
「区间扫描尚未就绪」，而不是静默输出空结果——**空和不工作必须区分开**。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Protocol

from kagent.contracts.iv import IntervalFeature, IntervalRef
from kagent.ivchannel.clock import IvClock

log = logging.getLogger(__name__)


class ComputeBackend(Protocol):
    """计算层契约：scanner 实现这一个接口，Kagent 侧不改一行。

    ``features_for_interval`` 必须满足：

    - **只用 ``<= end`` 的数据**（铁律 B2，禁止未来函数）；
    - 价格走**差分 VWAP**，不用末笔价（DEC-58）；
    - 区间极值必须有量支撑，否则打 ``suppressed_extreme``（DEC-59）；
    - 数据不足时返回 ``pending_missing=True``，**不得**用均值替代（D3）。
    """

    name: str

    def features_for_interval(
        self,
        *,
        hday: str,
        iv: IntervalRef,
        snapshot: dict,
        intraday: dict[str, list[dict]],
    ) -> list[IntervalFeature]:
        """返回该区间、全市场的区间向量（含 hits）。"""
        ...


def get_backend() -> ComputeBackend | None:
    """探测可用的计算层。返回 None 表示计算层不可用。

    探测方式：尝试 import ``kagent.scanner_core`` 的四个核心模块，
    任何一个缺失就返回 None，**不降级到任何替代实现**。

    探测的是**包内路径**而不是顶层 ``scanner_core``：后者曾要求把外部 scanner
    仓库塞进 ``sys.path``（跨目录依赖）。现在 ``scanner_core`` 就在本仓库里，
    只要装了 Kagent 就一定在。
    """
    try:
        import kagent.scanner_core  # noqa: F401
    except ImportError:
        return None

    missing = []
    for mod in ("bars", "baseline", "features", "rules"):
        try:
            __import__(f"kagent.scanner_core.{mod}")
        except ImportError:
            missing.append(mod)
    if missing:
        log.info("[iv] 计算层未就绪，缺少 kagent.scanner_core.%s", " / ".join(missing))
        return None

    try:
        from kagent.scanner_core.iv_backend import ScannerBackend

        return ScannerBackend()
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] scanner_core 未提供 iv_backend：%s", exc)
        return None


class IvScanner:
    """区间边界扫描器：把「取数 → 计算 → 落库」串起来。"""

    def __init__(self, clock: "IvClock", backend: ComputeBackend | None = None) -> None:
        self.clock = clock
        self._backend = backend
        self._backend_probed = backend is not None

    @property
    def backend(self) -> ComputeBackend | None:
        if not self._backend_probed:
            self._backend = get_backend()
            self._backend_probed = True
        return self._backend

    # ── 主入口 ────────────────────────────────────────────
    def scan_boundary(
        self,
        *,
        hday: str,
        boundary: tuple[int, int, str],
        snapshot: dict | None = None,
        intraday: dict[str, list[dict]] | None = None,
    ) -> dict:
        """跑一个区间边界并落库。返回落库元信息。

        ``snapshot`` 由调用方以 ``require_fresh=True`` 取（C3）；
        未传则本方法自己取（仍然是 require_fresh）。
        """
        from kagent.ivchannel import store

        hh, mm, iv_code = boundary
        iv = self.clock.by_code(iv_code)
        ref = IntervalRef(
            iv_idx=iv.idx, iv_code=iv.code,
            start=iv.start.strftime("%H:%M"), end=iv.end.strftime("%H:%M"),
        )
        t0 = time.perf_counter()
        backend = self.backend
        meta = {
            "hday": hday,
            "iv_idx": iv.idx,
            "iv_code": iv.code,
            "triggered_at": datetime.now().isoformat(timespec="seconds"),
        }

        # getattr 保护：测试桩的 iv 对象可以只提供 idx/code/start/end，
        # 不强制实现 is_logic_only（那是真实 Iv 的可选能力）。
        if getattr(iv, "is_logic_only", False):
            # PRE / POST 不产生区间向量（PRE 不在分钟网格里、POST 无 Bar）。
            # 直接调到这里时给**明确原因**，而不是让计算层抛 KeyError: 'XXX'。
            meta.update(
                status="no_vector",
                note=f"{iv.code} 不产生区间向量（不在 09:30–15:00 分钟网格内），无扫描意义",
                n_hits=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
            )
            # ⚠ 不落盘：落一条 no_vector 的 meta 会让当天出现「1 个区间未产出结果」的
            #   告警条（2026-12-13 实测：这天从未扫描，却因为一条 PRE 记录显示异常）。
            #   **没跑**与**跑了但没向量**是两件事，前者不该在当天留下任何痕迹。
            log.info("[iv] %s %s 跳过：%s", hday, iv.code, meta["note"])
            return meta

        if backend is None:
            # **不静默**：明确记录「未就绪」，让 UI 能区分「没命中」与「没跑」
            meta.update(
                status="backend_missing",
                note="计算层（kagent.scanner_core 的 bars/baseline/features/rules）尚未就绪",
                n_hits=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
            )
            self._write_meta(hday, meta)
            log.warning("[iv] %s %s 扫描跳过：计算层未就绪", hday, iv.code)
            return meta

        try:
            snap_degraded = False
            if snapshot is None:
                snapshot = self._fresh_snapshot()
            # 空快照 ≠ 正常：横截面（RS/市场温度/breadth）会全空。
            # 必须降级标记，否则 UI 看到的是一份「看起来正常、其实没有语境」的结果。
            empty_snapshot = not snapshot
            if empty_snapshot:
                # 行情快照（全 A 横截面）为空。
                #
                # ⚠️ 这不等于「结果不可信」：当前计算层（scanner_core）**完全不消费**
                # 这个参数——基线、区间向量、规则命中全靠分时 + 基线快照
                # (``kagent.ivchannel.snapshot``) + 日线语境。两者同名不同物。
                #
                # 所以这里只记一笔 quality=degraded 的**来源说明**，不再刷警告：
                # 回放工具（tools/simulate_shadow.py）本来就不传快照，旧实现对每个
                # 区间都打一条 WARNING，看起来像全链路降级，实际是误报。
                snap_degraded = True
                log.info(
                    "[iv] %s %s 行情快照为空（计算层不消费，结论不受影响）",
                    hday, iv.code,
                )

            # 分时：调用方没传就**自己去取**。
            #
            # 2026-12-10/11 线上落库为空，根因就是这里：实盘调度器的 job
            # 从来只传 hday + boundary，intraday 恒为 {}，于是计算层收到
            # 空矩阵 → 返回 [] → 落 0 行，而 status 依旧是 ok。
            # 只有回放工具（tools/simulate_shadow.py）才会显式传 intraday。
            #
            # 区分「没传」与「传了空」：前者要自己去取，后者是调用方明确表示
            # 「没有分时」（测试桩、非交易时段），如实报 no_data，不再去取数。
            feed_stats: dict = {}
            intraday_given = intraday is not None
            if intraday is None:
                intraday, feed_stats = self._fetch_intraday(hday, iv)

            features = backend.features_for_interval(
                hday=hday, iv=ref, snapshot=snapshot, intraday=intraday
            )
            rows = self._flatten(hday, ref, features)
            store.write_day(hday, rows)
            # P2-1（D15-14）：把当日已落盘命中的 ``entered_kagent`` 按证据重算。
            # 以前这个字段在整条链路上恒为 False —— "写出来了但没人用"。
            try:
                from kagent.live import iv_evidence as _iv_ev

                _iv_ev.refresh_entered_kagent(hday)
            except Exception as exc:  # noqa: BLE001 - 回写失败不影响扫描落盘
                log.warning("[iv] entered_kagent 回写失败：%s", exc)

            # 「没跑」「没数据」「真零命中」必须是三种状态，不能都写成 ok。
            status = "ok"
            note = None
            if not intraday:
                status = "no_data"
                note = (
                    "取不到当日分时（IV_LIVE_INTRADAY=0、盘前、停牌，或行情连接失败），"
                    "本区间未做任何判断"
                )
                log.warning("[iv] %s %s %s", hday, iv.code, note)
            elif not features:
                # 有分时、但计算层一个标的都没算出来。
                #
                # 最常见的成因：历史不足（回放早期交易日，它之前没有 N≥min_valid 天
                # 分时，基线建不出来）。**绝不能写成 ok**——2026-12-10/11 线上
                # 落库为空却显示 ok，就是这个形态。
                status = "no_baseline"
                note = (
                    f"分时已取到（{len(intraday)} 只），但计算层未产出任何标的："
                    "通常是该日之前的历史分时不足（同时点基线建不出来）"
                )
                log.warning("[iv] %s %s %s", hday, iv.code, note)
            elif not any(not f.pending_missing for f in features):
                status = "no_baseline"
                note = "分时已取到，但所有标的都缺同时点基线（历史不足或快照缺失）"

            quality = "degraded" if (snap_degraded or feed_stats.get("partial")) else "ok"
            meta.update(
                status=status,
                n_symbols=len(features),
                n_hits=len(rows),
                quality=quality,
                note=note,
                feed=None if intraday_given else (feed_stats or None),
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
            )
        except Exception as exc:  # noqa: BLE001 - 单次扫描失败不得拖垮进程
            log.warning("[iv] %s %s 扫描失败：%s", hday, iv.code, exc)
            meta.update(
                status="error",
                error=str(exc),
                n_hits=0,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        self._write_meta(hday, meta)
        return meta

    # ── 内部 ──────────────────────────────────────────────
    def _fetch_intraday(self, hday: str, iv) -> tuple[dict[str, list[dict]], dict]:
        """取当日分时（截止到区间结束时刻）。

        失败时返回 ``({}, stats)``，**让调用方报 no_data 而不是 ok**——
        静默返回空、外面还写 status=ok，正是这次要修的那类事故。
        """
        from kagent.ivchannel import intraday as feed

        if not feed.enabled():
            return {}, {"disabled": True}
        end_hm = iv.end.strftime("%H:%M")
        syms = self._universe()
        if not syms:
            return {}, {"error": "标的清单为空"}
        data, stats = feed.fetch_universe(syms, end_hm=end_hm)
        log.info(
            "[iv] %s %s 分时取数：%s/%s 成功 %s 失败 %s 秒",
            hday, iv.code, stats.get("ok"), stats.get("requested"),
            stats.get("failed"), stats.get("elapsed_s"),
        )
        return data, stats

    def _universe(self) -> list[str]:
        """全市场标的清单：优先取快照（与横截面同源），否则读最近一日分时文件。"""
        try:
            from kagent.live.api import get_service

            snap = get_service().market_snapshot()
            # D15-20：market_snapshot() 的内部全量行键是 ``_rows``（5578 条），
            # 它**没有** ``stocks``/``items`` 这两个键 → 2026-12-15 全天
            # ``_universe()`` 返回 [] → 每个区间 no_data「标的清单为空」。
            # 三个键都认：前两个是旧接口/别名，``_rows`` 是当前真实形状。
            rows = (snap.get("stocks") or snap.get("items")
                    or snap.get("_rows") or [])
            syms = [str(r.get("code")) for r in rows if isinstance(r, dict) and r.get("code")]
            if syms:
                return syms
        except Exception as exc:  # noqa: BLE001
            log.info("[iv] 快照取标的清单失败，退回本地文件：%s", exc)
        try:
            import pyarrow.parquet as pq

            from kagent.ivchannel.coverage import intraday_dir

            files = sorted(intraday_dir().glob("*.parquet"))
            if not files:
                return []
            tbl = pq.read_table(files[-1], columns=["symbol_key"])
            return sorted(set(tbl.column("symbol_key").to_pylist()))
        except Exception as exc:  # noqa: BLE001
            log.warning("[iv] 标的清单回退失败：%s", exc)
            return []

    def _fresh_snapshot(self) -> dict:
        """区间边界必须用**新鲜**快照（硬约束 C3）。

        ⚠️ ``get_service`` 在 ``kagent.live.api`` 里，不在 ``kagent.live.service``
        （后者只有 ``LiveMarketService`` 类本身）。2026-12-10 曾因导错模块
        导致每个边界都报 ImportError 并静默返回 ``{}``。
        """
        try:
            from kagent.live.api import get_service

            return get_service().market_snapshot(require_fresh=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("[iv] 新鲜快照取数失败（区间扫描将使用空快照）：%s", exc)
            return {}

    def has_live_snapshot(self) -> bool:
        """当前链路是否拿得到实时快照（拿不到说明 Kagent 行情层没起来）。"""
        try:
            from kagent.live.api import get_service

            get_service()
            return True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _flatten(hday: str, ref: IntervalRef, features: list[IntervalFeature]) -> list[dict]:
        """把区间向量摊平成命中行。**每一条命中都摊开，不做任何过滤**（C6）。"""
        rows: list[dict] = []
        for f in features:
            common = {
                "hday": hday,
                "iv_idx": ref.iv_idx,
                "iv_code": ref.iv_code,
                "sym": f.code,
                "z_pts": f.z_pts,
                "pctl120": f.pctl120,
                "close_pos": f.close_pos,
                "upper_shadow": f.upper_shadow,
                "lower_shadow": f.lower_shadow,
                "body_ratio": f.body_ratio,
                "iv_ret": f.iv_ret,
                "suppressed_extreme": f.suppressed_extreme,
                "pending_missing": f.pending_missing,
                "illiquid": f.illiquid,
                "triggered_at": datetime.now().isoformat(timespec="seconds"),
            }
            if not f.hits:
                # 没有规则命中也要留一行「区间向量快照」，否则无法回看「当时是什么样」
                rows.append({**common, "rule_id": "", "rule_name": "",
                             "direction": "neutral", "strength": 0.0,
                             "evidence_level": "M2", "entered_kagent": False,
                             "basis": "", "confirm": [], "falsify": []})
                continue
            for h in f.hits:
                rows.append({
                    **common,
                    "rule_id": h.rule_id,
                    "rule_name": h.rule_name,
                    "direction": h.direction,
                    "strength": h.strength,
                    "evidence_level": h.evidence_level,
                    "entered_kagent": h.entered_kagent,
                    "basis": h.basis,
                    # 规则自带的确认/否证条件：以前在这里被丢掉，
                    # 结果界面上只能看到「为什么触发」，看不到「怎么算错」。
                    "confirm": list(getattr(h, "confirm", None) or []),
                    "falsify": list(getattr(h, "falsify", None) or []),
                })
        return rows

    def _write_meta(self, hday: str, meta: dict) -> None:
        """把本次扫描元信息并入当日 meta（按区间覆盖）。"""
        import json

        from kagent.ivchannel import store

        p = store.iv_dir() / f"{hday}_meta.json"
        cur = {}
        if p.exists():
            try:
                cur = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                cur = {}
        intervals = cur.get("intervals") or {}
        intervals[str(meta.get("iv_code"))] = meta
        cur["intervals"] = intervals
        cur["hday"] = hday
        # 只写 meta.json，**不走 write_day**：那个函数即使 rows 为空也会
        # 读+重写整个当日 parquet（9 个边界 = 9 次全量重写）。
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            tmp.replace(p)
        except Exception as exc:  # noqa: BLE001 - meta 写失败不影响落库
            log.warning("[iv] meta 写入失败 %s：%s", meta.get("iv_code"), exc)


_SCANNER: IvScanner | None = None


def scanner() -> IvScanner:
    global _SCANNER
    if _SCANNER is None:
        from kagent.ivchannel.clock import default_clock

        _SCANNER = IvScanner(default_clock())
    return _SCANNER


def make_job_handler():
    """给 ``runtime.scheduler`` 的 ``intraday_boundaries`` job 用。

    处理器签名 ``async def handler(date, *, boundary=None)``。
    """
    async def _handler(date_str: str, *, boundary: tuple[int, int, str] | None = None) -> None:
        if boundary is None:
            return
        import asyncio

        await asyncio.to_thread(
            scanner().scan_boundary, hday=date_str, boundary=boundary
        )

    return _handler
