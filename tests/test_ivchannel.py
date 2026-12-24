"""区间通道验收测试（融合方案 A / B / C）。

每个测试对应融合方案里的一条验收标准，命名直接带任务号，便于对照：

- ``test_A1_*`` 区间时钟：黄金样本、边界判定、POST 逻辑段
- ``test_A2_*`` 契约：iv_idx 不得用字符串赋值（C2）
- ``test_A3_*`` 调度器：一天多个边界、幂等键按边界区分、非交易日不注册
- ``test_A4_*`` 强制新鲜快照：绕过磁盘缓存（C3）
- ``test_B1_*`` 覆盖自检：交易日识别、缺口判定
- ``test_C1_*`` 落库：全部命中落盘，不过滤（C6）
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from kagent.contracts.iv import (
    CoverageReport,
    IntervalFeature,
    IntervalRef,
    RuleHit,
)
from kagent.ivchannel.clock import default_clock


# ───────────────────────── A1 区间时钟 ─────────────────────────
def test_A1_interval_codes_match_scanner_config():
    """区间代码与下标必须与 scanner 配置逐条一致（防两边各抄一份）。"""
    clock = default_clock()
    assert clock.codes == ("PRE", "O1", "O2", "O3", "M1", "M2", "A1", "A2", "A3", "POST")
    assert clock.by_code("O3").idx == 3
    assert clock.by_code("POST").idx == 9


def test_A1_golden_sample_every_minute():
    """黄金样本：09:15–15:30 每个分钟都归属且只归属一个区间，或落在午休。"""
    clock = default_clock()
    seen: dict[str, str] = {}
    cursor = datetime(2026, 12, 9, 9, 15)
    end = datetime(2026, 12, 9, 15, 30)
    lunch = set()
    while cursor < end:
        label = cursor.strftime("%H:%M")
        iv = clock.interval_at(label)
        if iv is not None:
            assert label not in seen, f"{label} 被 {seen.get(label)} 与 {iv.code} 重复归属"
            seen[label] = iv.code
        else:
            lunch.add(label)
        cursor += timedelta(minutes=1)
    # 午休 11:30–12:59 无区间
    assert "11:30" in lunch and "12:59" in lunch
    assert "13:00" in seen
    assert seen["09:15"] == "PRE"
    assert seen["14:59"] == "A3"


def test_A1_boundary_is_exact_minute():
    """边界只认整分整秒；带秒/微秒一律不算（防抖动误判）。"""
    clock = default_clock()
    assert clock.is_boundary(datetime(2026, 12, 9, 10, 0)) == ("O3", False)
    assert clock.is_boundary(datetime(2026, 12, 9, 10, 0, 1)) is None
    assert clock.is_boundary(datetime(2026, 12, 9, 10, 0, 0, 500)) is None
    assert clock.is_boundary(datetime(2026, 12, 9, 10, 30)) is None


def test_A1_post_is_logic_only_and_has_no_boundary_job():
    """POST 是逻辑段：不产生边界 job（不跑扫描），但仍是区间表成员。"""
    clock = default_clock()
    assert clock.by_code("POST").is_logic_only is True
    codes = [c for _, _, c in clock.boundary_jobs()]
    assert "POST" not in codes
    assert codes == ["O1", "O2", "O3", "M1", "M2", "A1", "A2", "A3"]


def test_A1_pre_has_no_boundary_job_because_it_has_no_minute_grid():
    """PRE（09:15–09:30）不出扫描边界。

    分钟网格只有 09:30–11:30 + 13:00–15:00，竞价时段**不在网格里**，
    ``kagent.scanner_core.bars.interval_slices()`` 也明确跳过 PRE/POST。
    曾经把 PRE 当边界，导致每天首个边界稳定报 ``KeyError: 'PRE'``
    （2026-12-13 跑真实产线时实测），所以这里钉死：PRE 不进边界列表。
    """
    clock = default_clock()
    assert clock.by_code("PRE").is_logic_only is True
    codes = [c for _, _, c in clock.boundary_jobs()]
    assert "PRE" not in codes
    # 仍然是区间表成员（idx=0），只是不参与扫描
    assert clock.by_code("PRE").idx == 0


def test_A1_scan_boundary_on_pre_returns_no_vector_not_keyerror():
    """直接对 PRE 调扫描时给明确原因，而不是抛 KeyError。

    且**不落盘**：落一条 no_vector 会让当天 UI 出现「1 个区间未产出结果」的告警条，
    而那天其实从未扫描过——「没跑」不该在当天留痕。
    """
    from kagent.ivchannel import store
    from kagent.ivchannel.scan import IvScanner

    clock = default_clock()
    scanner = IvScanner(clock, backend=None)
    day = "2026-01-05"          # 一个肯定没有落库的日期（周一，非交易日也无所谓）
    before = store.read_scan_meta(day)

    meta = scanner.scan_boundary(hday=day, boundary=(9, 30, "PRE"))
    assert meta["status"] == "no_vector"
    assert "PRE" in meta["note"]

    after = store.read_scan_meta(day)
    assert after == before, "PRE 跳过不应写入 meta（否则当天会显示未产出告警）"


def test_A1_close_auction_sub_segment():
    """收盘竞价子段必须能被识别（14:57–15:00），且只在 A3 内。"""
    clock = default_clock()
    assert clock.sub_at("14:56") is None
    sub = clock.sub_at("14:58")
    assert sub is not None and sub.code == "CLOSE_AUCTION"
    assert clock.sub_at("14:58").interval == "A3"


def test_A1_clock_does_not_depend_on_session_phase():
    """时钟模块不得 import Kagent 的阶段概念（C2：两者不同义）。

    只检查**代码**（去掉注释与文档字符串），注释里提到它是在解释「为什么不用」。
    """
    import inspect
    import io
    import tokenize

    from kagent.ivchannel import clock as clock_mod

    src = inspect.getsource(clock_mod)
    code_only = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        code_only.append(tok.string)
    code = " ".join(code_only)
    assert "session_phase" not in code, "ivclock 代码不得依赖 session_phase"
    assert "OPEN_VERIFY" not in code and "INTRADAY_MONITOR" not in code


# ───────────────────────── A2 契约 ─────────────────────────
def test_A2_iv_idx_rejects_string():
    """C2：拿 session_phase 之类字符串灌 iv_idx 必须被拒。"""
    with pytest.raises(Exception):
        IntervalRef(iv_idx="INTRADAY_MONITOR", iv_code="M1", start="10:00", end="11:00")


def test_A2_iv_idx_range():
    IntervalRef(iv_idx=0, iv_code="PRE", start="09:15", end="09:30")
    IntervalRef(iv_idx=9, iv_code="POST", start="15:00", end="15:30")
    with pytest.raises(Exception):
        IntervalRef(iv_idx=10, iv_code="X", start="15:30", end="16:00")


def test_A2_rule_hit_defaults_entered_kagent_false():
    hit = RuleHit(rule_id="2★", rule_name="放量下跌", direction="bearish",
                  strength=0.6, evidence_level="O1")
    assert hit.entered_kagent is False


def test_A2_feature_pending_missing_default():
    feat = IntervalFeature(
        code="600000",
        iv=IntervalRef(iv_idx=4, iv_code="M1", start="10:00", end="11:00"),
    )
    assert feat.pending_missing is False
    assert feat.hits == []
    assert feat.suppressed_extreme is False


def test_A2_coverage_report_sufficient():
    rep = CoverageReport(
        hdays_required=20, hdays_available=20, coverage_ratio=1.0,
        recent_hdays=["2026-12-09"], missing_hdays=[], status="ok",
    )
    assert rep.sufficient is True
    rep2 = rep.model_copy(update={"status": "backfilling", "hdays_available": 10,
                                  "coverage_ratio": 0.5})
    assert rep2.sufficient is False


# ───────────────────────── A3 调度器 ─────────────────────────
def test_A3_jobspec_intraday_flag():
    from kagent.runtime.scheduler import JobSpec

    async def h(_d):
        return None

    spec = JobSpec("iv_scan", 0, 0, h,
                   intraday_boundaries=[(9, 35, "O1"), (10, 0, "O3")])
    assert spec.is_intraday is True
    assert spec.is_interval is False
    plain = JobSpec("plain", 9, 0, h)
    assert plain.is_intraday is False


def test_A3_intraday_dates_skip_non_trading_days():
    """非交易日不得产生边界触发（否则周末空跑 9 次扫描）。"""
    from kagent.runtime.scheduler import TradeScheduler

    async def h(_d):
        return None

    from kagent.runtime.scheduler import JobSpec

    spec = JobSpec("iv_scan", 0, 0, h, intraday_boundaries=[(9, 35, "O1")])
    sched = TradeScheduler()
    dates = sched._intraday_dates(spec)
    assert dates, "应当注册到未来交易日"
    from kagent.data.calendar import is_trading_day

    for when, boundary in dates:
        assert is_trading_day(when.date()), f"{when} 不是交易日却被注册"
        assert boundary == (9, 35, "O1")


def test_A3_boundary_jobs_share_day_but_not_idempotency_key():
    """同一天 9 个边界必须各自记账，不能第 2 个起被幂等跳过。"""
    from kagent.runtime.scheduler import JobSpec, _BoundarySpec

    async def h(_d):
        return None

    spec = JobSpec("iv_scan", 0, 0, h, idempotency_key="ivscan",
                   intraday_boundaries=[(9, 35, "O1"), (10, 0, "O3")])
    a = _BoundarySpec(spec, (9, 35, "O1"))
    b = _BoundarySpec(spec, (10, 0, "O3"))
    assert a.idempotency_key == "ivscan:O1"
    assert b.idempotency_key == "ivscan:O3"
    assert a.idempotency_key != b.idempotency_key


@pytest.mark.asyncio
async def test_A3_guarded_run_passes_boundary_and_degrades_for_single_arg_handler():
    from kagent.memory.store import InMemoryMemoryStore
    from kagent.runtime.scheduler import JobSpec, TradeScheduler

    calls = []

    async def two_arg(_d, *, boundary=None):
        calls.append(("two", boundary))

    async def one_arg(_d):
        calls.append(("one", None))

    store = InMemoryMemoryStore()
    sched = TradeScheduler(store)
    s1 = JobSpec("t2", 9, 35, two_arg, idempotency_key="t2")
    s2 = JobSpec("t1", 10, 0, one_arg, idempotency_key="t1")
    await sched._guarded_run(s1, "2026-12-09", boundary=(9, 35, "O1"))
    await sched._guarded_run(s2, "2026-12-09", boundary=(10, 0, "O3"))
    assert calls[0] == ("two", (9, 35, "O1"))
    assert calls[1] == ("one", None)


# ───────────────────────── A4 强制新鲜快照 ─────────────────────────
def test_A4_require_fresh_bypasses_disk_cache(tmp_path):
    """C3：存在 60 秒旧磁盘缓存时，require_fresh=True 必须绕过它。"""
    import inspect

    from kagent.live import service as svc_mod

    sig = inspect.signature(svc_mod.LiveMarketService.market_snapshot)
    assert "require_fresh" in sig.parameters, "market_snapshot 必须支持 require_fresh"
    assert sig.parameters["require_fresh"].default is False, "默认关闭，不改变既有行为"

    svc = svc_mod.LiveMarketService.__new__(svc_mod.LiveMarketService)
    svc._mem = {}
    svc._lock = __import__("threading").RLock()
    svc._build_lock = __import__("threading").RLock()
    svc.builds = 0

    svc._read_disk = lambda key: {"stale": True}          # 10s 前的旧快照
    svc._disk_age = lambda key: 10.0
    svc._snap_ttl = lambda: 30
    svc._refresh_bg = lambda: None
    svc._disk_path = lambda key: tmp_path / f"{key}.json"

    def _build():
        svc.builds += 1
        return {"fresh": True}

    svc._build_snapshot = _build

    # 默认行为：吃磁盘缓存
    assert svc.market_snapshot() == {"stale": True}
    assert svc.builds == 0

    # require_fresh：绕过磁盘缓存，现取一次
    assert svc.market_snapshot(require_fresh=True) == {"fresh": True}
    assert svc.builds == 1


# ───────────────────────── B1 覆盖自检 ─────────────────────────
def _fake_day(base, hday: str, n_symbols: int):
    import pandas as pd

    pd.DataFrame({"symbol_key": [f"SZ.{i:06d}" for i in range(n_symbols)]}).to_parquet(
        base / f"{hday}.parquet"
    )


def test_B1_coverage_ok_when_all_days_complete(tmp_path):
    from datetime import date

    from kagent.ivchannel.coverage import check_coverage, expected_hdays

    days = expected_hdays(3, today=date(2026, 10, 21))
    for d in days:
        _fake_day(tmp_path, d, 6000)
    rep = check_coverage(n_required=3, today=date(2026, 10, 21), base=tmp_path, min_symbols=5000)
    assert rep.status == "ok"
    assert rep.hdays_available == 3
    assert rep.sufficient is True


def test_B1_missing_day_is_insufficient(tmp_path):
    from datetime import date

    from kagent.ivchannel.coverage import check_coverage, expected_hdays

    days = expected_hdays(3, today=date(2026, 10, 21))
    for d in days:
        _fake_day(tmp_path, d, 6000)
    (tmp_path / f"{days[0]}.parquet").unlink()
    rep = check_coverage(n_required=3, today=date(2026, 10, 21), base=tmp_path, min_symbols=5000)
    assert rep.status == "insufficient"
    assert rep.missing_hdays == [days[0]]


def test_B1_truncated_file_counts_as_missing(tmp_path):
    """半截文件（标的数不达标）必须算缺，不能当已覆盖。"""
    from datetime import date

    from kagent.ivchannel.coverage import check_coverage, expected_hdays

    days = expected_hdays(3, today=date(2026, 10, 21))
    for d in days:
        _fake_day(tmp_path, d, 6000)
    _fake_day(tmp_path, days[0], 1)
    rep = check_coverage(n_required=3, today=date(2026, 10, 21), base=tmp_path, min_symbols=5000)
    assert rep.status == "insufficient"
    assert days[0] in rep.missing_hdays


def test_B1_expected_hdays_excludes_today_and_non_trading_days():
    """期望集合不含今天（分时未走完），且不含周末。"""
    from datetime import date

    from kagent.data.calendar import is_trading_day
    from kagent.ivchannel.coverage import expected_hdays

    days = expected_hdays(10, today=date(2026, 12, 9))
    assert len(days) == 10
    assert "2026-12-09" not in days, "今天不能进基线样本"
    for d in days:
        assert is_trading_day(d), f"{d} 不是交易日却进了期望集合"
    assert days == sorted(days)


def test_B1_backfill_running_maps_to_backfilling(tmp_path):
    from kagent.ivchannel.coverage import check_coverage

    rep = check_coverage(n_required=20, base=tmp_path, backfill_running=True)
    assert rep.status == "backfilling"


# ───────────────────────── B2 静默回补 ─────────────────────────
def test_B2_worker_idempotent_when_coverage_ok(tmp_path, monkeypatch):
    """覆盖充足时不得启动回补线程（幂等）。"""
    from datetime import date

    from kagent.ivchannel import backfill as bf
    from kagent.ivchannel.coverage import check_coverage, expected_hdays

    days = expected_hdays(2, today=date(2026, 10, 21))
    for d in days:
        _fake_day(tmp_path, d, 6000)
    rep = check_coverage(n_required=2, today=date(2026, 10, 21), base=tmp_path, min_symbols=5000)
    w = bf.BackfillWorker()
    started = w.start_if_needed(rep)
    assert started is False
    assert w.running is False


def test_B2_no_backfill_during_trading_hours(tmp_path, monkeypatch):
    """盘中不发起回补（把连接让给主链路）。"""
    from datetime import datetime

    from kagent.ivchannel import backfill as bf
    from kagent.ivchannel.coverage import check_coverage

    rep = check_coverage(n_required=20, base=tmp_path)
    monkeypatch_always = False
    assert bf._is_trading_hours(datetime(2026, 12, 9, 10, 30)) is True
    assert bf._is_trading_hours(datetime(2026, 12, 9, 12, 0)) is False
    assert bf._is_trading_hours(datetime(2026, 12, 9, 20, 0)) is False
    w = bf.BackfillWorker()
    # D15-22：非交易时段这条会真的 start_if_needed → 起后台线程。
    # 不隔离的话它会用**真实** intraday_dir 写 data/intraday（实测 16:42 留了
    # 一个 6 只的 2026-11-18 残片）。把目录指到 tmp、标的清单置空，走新护栏立即退出。
    monkeypatch.setattr(bf, "intraday_dir", lambda: tmp_path / "intraday")
    monkeypatch.setattr(w, "_symbols", lambda: [])
    if not monkeypatch_always:
        started = w.start_if_needed(rep)
        # 取决于当前是否盘中：盘中应为 False
        if bf._is_trading_hours():
            assert started is False
        w.stop()


def test_B2_merge_keeps_existing_rows(tmp_path):
    """断点续补：已有行必须保留，只补缺的（不能覆盖已有数据）。"""
    import pandas as pd

    from kagent.ivchannel.backfill import BackfillWorker

    existing = pd.DataFrame(
        {"symbol_key": ["SZ.000001"], "time": ["09:30"], "price": [1.0], "vol": [10.0], "avg": [1.0]}
    )
    new_rows = [
        {"symbol_key": "SZ.000002", "time": "09:30", "price": 2.0, "vol": 20.0, "avg": 2.0},
        # 同一标的同一分钟再来一条 → 保留后者（keep="last"），不产生重复行
        {"symbol_key": "SZ.000001", "time": "09:30", "price": 1.5, "vol": 11.0, "avg": 1.5},
    ]
    w = BackfillWorker()
    w._merge_write("2026-10-19", existing, [new_rows], tmp_path)
    df = pd.read_parquet(tmp_path / "2026-10-19.parquet")
    assert len(df) == 2, "同一 (symbol,time) 不得重复"
    assert set(df["symbol_key"]) == {"SZ.000001", "SZ.000002"}
    assert float(df[df.symbol_key == "SZ.000001"]["price"].iloc[0]) == 1.5


def test_B2_status_reports_running_and_targets():
    from kagent.ivchannel.backfill import BackfillWorker

    w = BackfillWorker()
    st = w.status()
    assert st.running is False
    assert st.target_hdays == []


def test_B2_datasource_time_and_key_format_match_warehouse():
    """回补写出的键必须与数仓一致：``SZ.000001`` + ``datetime.time``。"""
    from datetime import time

    from kagent.ivchannel.datasource import _market_of, _to_time, _warehouse_key

    assert _warehouse_key("000001") == "SZ.000001"
    assert _warehouse_key("SH600000") == "SH.600000"
    assert _warehouse_key("600519") == "SH.600519"
    assert _market_of("430047") == "BJ"
    # 920xxx 也是北交所：以前被 startswith("9") 先判成 SH，359 只分钟线全缺
    assert _market_of("920023") == "BJ"
    assert _warehouse_key("920023") == "BJ.920023"
    assert _to_time("09:30") == time(9, 30)
    assert _to_time("09:30:00") == time(9, 30)
    assert _to_time(time(14, 59)) == time(14, 59)


# ───────────────────────── C1 落库（不过滤） ─────────────────────────
def _hit(**kw):
    base = dict(
        hday="2026-12-09", iv_idx=4, iv_code="M1", sym="SZ.000001", rule_id="2★",
        rule_name="放量下跌", direction="bearish", strength=0.6, evidence_level="O1",
        entered_kagent=False, basis="z=2.3", triggered_at="2026-12-09T11:00:00",
    )
    base.update(kw)
    return base


@pytest.fixture()
def iv_out(tmp_path, monkeypatch):
    monkeypatch.setenv("IV_OUT_DIR", str(tmp_path))
    return tmp_path


def test_C1_all_hits_are_stored_without_filtering(iv_out):
    """G3：落盘条数 == 产出条数，不管 entered_kagent 是否为 True。"""
    from kagent.ivchannel import store

    rows = [_hit(rule_id=f"R{i}", sym=f"SZ.{i:06d}") for i in range(10)]
    store.write_day("2026-12-09", rows)
    got = store.read_day("2026-12-09")
    assert len(got) == 10
    assert sum(1 for r in got if not r["entered_kagent"]) == 10


def test_C1_entered_kagent_is_flag_not_filter(iv_out):
    from kagent.ivchannel import store

    store.write_day("2026-12-09", [
        _hit(rule_id="2★", entered_kagent=True),
        _hit(rule_id="5★", entered_kagent=False),
    ])
    got = store.read_day("2026-12-09")
    assert {r["rule_id"] for r in got} == {"2★", "5★"}


def test_C1_merge_is_idempotent_on_same_key(iv_out):
    """同一 (sym, iv_idx, rule_id) 重跑不产生重复行。"""
    from kagent.ivchannel import store

    store.write_day("2026-12-09", [_hit()])
    store.write_day("2026-12-09", [_hit(strength=0.9)])
    got = store.read_day("2026-12-09")
    assert len(got) == 1
    assert float(got[0]["strength"]) == 0.9


def test_C1_read_stock_across_days(iv_out):
    from kagent.ivchannel import store

    store.write_day("2026-12-08", [_hit(hday="2026-12-08", rule_id="2★")])
    store.write_day("2026-12-09", [_hit(hday="2026-12-09", rule_id="5★")])
    got = store.read_stock("000001", days=10, end="2026-12-09")
    assert len(got) == 2
    assert [r["hday"] for r in got] == ["2026-12-08", "2026-12-09"]


def test_C1_missing_day_returns_empty_not_error(iv_out):
    from kagent.ivchannel import store

    assert store.read_day("1999-01-01") == []


# ───────────────────────── C3 查询接口 ─────────────────────────
def test_C3_api_day_returns_all_hits(iv_out):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.ivchannel import store
    from kagent.memory.store import InMemoryMemoryStore

    store.write_day("2026-12-09", [_hit(rule_id="2★"), _hit(rule_id="5★", sym="SZ.000002")])
    app = create_app(InMemoryMemoryStore(), EventBus())
    client = TestClient(app)
    r = client.get("/api/v2/iv/day/2026-12-09")
    assert r.status_code == 200
    body = r.json()
    assert body["n_hits"] == 2
    assert body["filtered"] is False


def test_C3_api_day_filter_is_explicit(iv_out):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.ivchannel import store
    from kagent.memory.store import InMemoryMemoryStore

    store.write_day("2026-12-09", [_hit(rule_id="2★"), _hit(rule_id="5★", sym="SZ.000002")])
    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    body = client.get("/api/v2/iv/day/2026-12-09?rule_id=2★").json()
    assert body["n_hits"] == 1
    # 一旦筛选，必须显式告诉前端「这是筛过的」
    assert body["filtered"] is True


def test_C3_api_stock_history(iv_out):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.ivchannel import store
    from kagent.memory.store import InMemoryMemoryStore

    store.write_day("2026-12-09", [_hit(rule_id="2★")])
    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    body = client.get("/api/v2/iv/stock/000001?days=5&end=2026-12-09").json()
    assert body["available"] is True
    assert body["n_hits"] == 1


def test_C3_api_status_degrades_gracefully():
    """区间通道不可用（数据目录不存在）也必须 200，不能 500。"""
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    r = client.get("/api/v2/iv/day/1999-01-01")
    assert r.status_code == 200
    assert r.json()["available"] is False or r.json()["hits"] == []


def test_C3_iv_routes_registered():
    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    app = create_app(InMemoryMemoryStore(), EventBus())
    paths = {r.path for r in app.routes}
    for p in ("/api/v2/iv/status", "/api/v2/iv/day/{hday}", "/api/v2/iv/stock/{code}",
              "/api/v2/iv/rules/{rule_id}", "/api/v2/iv/scan/{hday}"):
        assert p in paths, f"缺少路由 {p}"


# ───────────────────────── C2 边界扫描 ─────────────────────────
def test_C2_missing_backend_is_reported_not_silent(iv_out):
    """计算层未就绪时必须显式记 backend_missing，不能静默返回空结果。

    这是「没命中」与「没跑」的区别——静默会让 UI 显示「今天一条都没有」，
    而用户会以为市场真的没信号。
    """
    from kagent.ivchannel import store
    from kagent.ivchannel.scan import IvScanner
    from kagent.ivchannel.clock import default_clock

    s = IvScanner(default_clock(), backend=None)
    s._backend_probed = True          # 强制走「探测过、确实没有」的分支
    s._backend = None
    meta = s.scan_boundary(hday="2026-12-09", boundary=(11, 0, "M1"))
    assert meta["status"] == "backend_missing"
    assert "尚未就绪" in meta["note"]
    got = store.read_scan_meta("2026-12-09")
    assert got["intervals"]["M1"]["status"] == "backend_missing"


def test_C2_flatten_keeps_every_hit_and_vector_row(iv_out):
    """C6：向量快照行 + 全部命中行都要摊开，一条不许丢。"""
    from kagent.contracts.iv import IntervalFeature, IntervalRef, RuleHit
    from kagent.ivchannel.scan import IvScanner

    ref = IntervalRef(iv_idx=4, iv_code="M1", start="10:00", end="11:00")
    feats = [
        IntervalFeature(code="SZ.000001", iv=ref, z_pts=2.3, close_pos=0.2, hits=[
            RuleHit(rule_id="2★", rule_name="放量下跌", direction="bearish",
                    strength=0.6, evidence_level="O1"),
            RuleHit(rule_id="19", rule_name="放量不涨", direction="bearish",
                    strength=0.4, evidence_level="M1"),
        ]),
        IntervalFeature(code="SZ.000002", iv=ref, z_pts=0.1),  # 无命中
    ]
    rows = IvScanner._flatten("2026-12-09", ref, feats)
    kinds = {(r["sym"], r["rule_id"]) for r in rows}
    assert ("SZ.000001", "2★") in kinds
    assert ("SZ.000001", "19") in kinds
    assert ("SZ.000002", "") in kinds, "没有命中的标的也要留向量快照行"
    assert len(rows) == 3


def test_C2_flatten_preserves_entered_kagent_flag(iv_out):
    from kagent.contracts.iv import IntervalFeature, IntervalRef, RuleHit
    from kagent.ivchannel.scan import IvScanner

    ref = IntervalRef(iv_idx=4, iv_code="M1", start="10:00", end="11:00")
    feats = [IntervalFeature(code="SZ.000001", iv=ref, hits=[
        RuleHit(rule_id="A", rule_name="a", direction="bullish", strength=0.5,
                evidence_level="O", entered_kagent=True),
        RuleHit(rule_id="B", rule_name="b", direction="bearish", strength=0.5,
                evidence_level="O", entered_kagent=False),
    ])]
    rows = IvScanner._flatten("2026-12-09", ref, feats)
    flags = {r["rule_id"]: r["entered_kagent"] for r in rows if r["rule_id"]}
    assert flags == {"A": True, "B": False}


def test_C2_scan_with_stub_backend_writes_rows(iv_out):
    """用一个假计算层跑通「取数→计算→落库」全链路。"""
    from kagent.contracts.iv import IntervalFeature, RuleHit
    from kagent.ivchannel import store
    from kagent.ivchannel.clock import default_clock
    from kagent.ivchannel.scan import IvScanner

    class _Stub:
        name = "stub"

        def features_for_interval(self, *, hday, iv, snapshot, intraday):
            return [IntervalFeature(code="SZ.000001", iv=iv, z_pts=2.0, hits=[
                RuleHit(rule_id="2★", rule_name="放量下跌", direction="bearish",
                        strength=0.7, evidence_level="O1"),
            ])]

    s = IvScanner(default_clock(), backend=_Stub())
    # 必须传真实分时：2026-12 起「分时为空」会如实判成 no_data（不再是 ok），
    # 这条测试验的是「有数据时正常落库」，不是「没数据时的状态判定」。
    meta = s.scan_boundary(hday="2026-12-09", boundary=(11, 0, "M1"),
                           snapshot={"rows": []},
                           intraday={"SZ.000001": [{"t": "09:30", "price": 10.0, "vol": 100}]})
    assert meta["status"] == "ok"
    assert meta["n_hits"] == 1
    got = store.read_day("2026-12-09")
    assert len(got) == 1 and got[0]["rule_id"] == "2★"


def test_C2_scan_error_does_not_raise(iv_out):
    """单次扫描抛异常不得拖垮进程，必须记 error 状态。"""
    from kagent.ivchannel.clock import default_clock
    from kagent.ivchannel.scan import IvScanner

    class _Bad:
        name = "bad"

        def features_for_interval(self, **_kw):
            raise RuntimeError("boom")

    s = IvScanner(default_clock(), backend=_Bad())
    meta = s.scan_boundary(hday="2026-12-09", boundary=(11, 0, "M1"),
                           snapshot={}, intraday={})
    assert meta["status"] == "error"
    assert "boom" in meta["error"]


def test_C2_scheduler_handler_accepts_boundary_kwarg():
    """make_job_handler 产出的处理器必须符合调度器的 boundary 调用约定。"""
    import inspect

    from kagent.ivchannel.scan import make_job_handler

    h = make_job_handler()
    sig = inspect.signature(h)
    assert "boundary" in sig.parameters

# ───────────────────────── 计算层接入 ─────────────────────────
def test_backend_probe_finds_scanner_when_available():
    """四个核心模块就绪后，``get_backend()`` 必须自动接管。

    两端只靠 ``ComputeBackend`` 协议 + ``ScannerBackend`` 连接，扫描器不认识
    计算层的其余部分。计算层现在**在本仓库内**（``kagent/scanner_core``），
    所以这条不再是「装没装外部包」的探测，而是回归保护：探测必须找到包内实现，
    且**不得**去 sys.path 里找顶层的 ``scanner_core``（那是跨目录依赖）。
    """
    import sys

    import kagent.scanner_core  # noqa: F401
    from kagent.ivchannel.scan import get_backend

    for mod in ("bars", "baseline", "features", "rules"):
        __import__(f"kagent.scanner_core.{mod}")
    be = get_backend()
    assert be is not None, "scanner 四模块齐备时必须探测到 backend"
    assert be.name == "scanner"
    assert hasattr(be, "features_for_interval")
    assert type(be).__module__ == "kagent.scanner_core.iv_backend", (
        f"backend 必须来自包内实现，实际是 {type(be).__module__}"
    )
    assert "scanner_core" not in sys.modules, (
        "不得再通过 sys.path 载入顶层 scanner_core（跨目录依赖）"
    )


def test_backend_contract_shape():
    """backend 返回的对象必须能被 Kagent 的 flatten 吃下（鸭子类型契约）。"""
    from kagent.ivchannel.scan import get_backend

    be = get_backend()
    if be is None:
        pytest.skip("scanner backend 未就绪")
    import inspect

    sig = inspect.signature(be.features_for_interval)
    for kw in ("hday", "iv", "snapshot", "intraday"):
        assert kw in sig.parameters, f"契约缺参数 {kw}"


def test_B2_incremental_flush_returns_merged_frame(tmp_path):
    """增量落盘必须返回合并后的 DataFrame，作为下一轮合并的基线。

    没有这个返回值，每 FLUSH_EVERY 只落一次盘时后一批会覆盖前一批。
    """
    import pandas as pd

    from kagent.ivchannel.backfill import BackfillWorker

    w = BackfillWorker()
    batch1 = [{"symbol_key": "SZ.000001", "time": "09:30", "price": 1.0, "vol": 10.0, "avg": 1.0}]
    df1 = w._merge_write("2026-11-11", None, [batch1], tmp_path)
    assert df1 is not None and len(df1) == 1

    batch2 = [{"symbol_key": "SZ.000002", "time": "09:30", "price": 2.0, "vol": 20.0, "avg": 2.0}]
    df2 = w._merge_write("2026-11-11", df1, [batch2], tmp_path)
    assert set(df2["symbol_key"]) == {"SZ.000001", "SZ.000002"}, "第二批不得覆盖第一批"

    on_disk = pd.read_parquet(tmp_path / "2026-11-11.parquet")
    assert len(on_disk) == 2


def test_B2_resume_skips_already_fetched_symbols(tmp_path, monkeypatch):
    """断点续补：文件里已有的标的必须跳过，不能重头拉。"""
    import pandas as pd

    from kagent.ivchannel import backfill as bf

    # 先手工写一个「已补了 3 只」的日文件
    pd.DataFrame({
        "symbol_key": ["SZ.000001", "SZ.000002", "SZ.000003"],
        "time": ["09:30"] * 3, "price": [1.0] * 3, "vol": [10.0] * 3, "avg": [1.0] * 3,
    }).to_parquet(tmp_path / "2026-11-11.parquet")

    calls: list[str] = []

    def _fake_fetch(sym, hday):
        calls.append(sym)
        return [{"symbol_key": sym, "time": "09:30", "price": 1.0, "vol": 1.0, "avg": 1.0}]

    w = bf.BackfillWorker(qps=1000)
    monkeypatch.setattr(w, "_fetch", _fake_fetch)
    w._merge_write = w.__class__._merge_write.__get__(w)   # 用真实实现
    w._backfill_one("2026-11-11", ["SZ.000001", "SZ.000002", "SZ.000003", "SZ.000004"], tmp_path)
    assert calls == ["SZ.000004"], f"只应补缺失的标的，实际拉了 {calls}"


def test_B2_backfill_schema_matches_warehouse(tmp_path):
    """回补写出的 parquet 必须与数仓逐字段同构（否则下游会读到两套数据）。"""
    import pandas as pd
    import pyarrow.parquet as pq

    from kagent.ivchannel.backfill import _WAREHOUSE_COLUMNS, _align_schema, to_warehouse_table

    raw = pd.DataFrame({
        "symbol_key": ["SZ.000001", "SZ.000001"],
        "time": ["09:30", "09:31"],
        "price": [10.0, 10.1],
        "vol": [100.0, 200.0],
        "avg": [10.0, 10.05],
    })
    df = _align_schema(raw, "2026-11-11")
    assert list(df.columns) == _WAREHOUSE_COLUMNS, "列顺序必须与数仓一致"
    assert str(df["vol"].dtype).startswith("int64"), "vol 必须是 int64"

    out = tmp_path / "2026-11-11.parquet"
    pq.write_table(to_warehouse_table(df), out)
    sch = pq.ParquetFile(out).schema_arrow
    assert str(sch.field("symbol_key").type) == "string", "字符串必须是 string 不是 large_string"
    assert str(sch.field("time").type) == "time64[us]"
    assert str(sch.field("dt").type) == "date32[day]"
    assert str(sch.field("vol").type) == "int64"


def test_B2_schema_alignment_is_idempotent(tmp_path):
    """重复对齐不得改变数据（回补可能对同一文件多次合并）。"""
    import pandas as pd

    from kagent.ivchannel.backfill import _align_schema

    raw = pd.DataFrame({
        "symbol_key": ["SZ.000001"], "time": ["09:30"],
        "price": [10.0], "vol": [100.0], "avg": [10.0],
    })
    once = _align_schema(raw, "2026-11-11")
    twice = _align_schema(once, "2026-11-11")
    assert len(twice) == len(once) == 1
    assert float(twice["vol"].iloc[0]) == 100.0


def test_B1_in_progress_day_is_not_reported_as_gap(tmp_path):
    """正在写的那一天不算「缺口」，否则 UI 会把「正在补」显示成「不足」。"""
    from datetime import date

    from kagent.ivchannel.coverage import check_coverage, expected_hdays

    days = expected_hdays(3, today=date(2026, 10, 21))
    for d in days[:2]:
        _fake_day(tmp_path, d, 6000)
    _fake_day(tmp_path, days[2], 100)          # 正在写

    # 不传 in_progress：算缺口
    rep = check_coverage(n_required=3, today=date(2026, 10, 21), base=tmp_path, min_symbols=5000)
    assert rep.status == "insufficient"

    # 传 in_progress + 回补在跑：判为 backfilling，而不是「不足」
    rep2 = check_coverage(
        n_required=3, today=date(2026, 10, 21), base=tmp_path, min_symbols=5000,
        backfill_running=True, in_progress=days[2],
    )
    assert rep2.status == "backfilling"


# ───────────────────────── 新鲜快照取数（C3） ─────────────────────────
def test_C3_get_service_is_importable_from_the_right_module():
    """``get_service`` 在 ``kagent.live.api``，不在 ``kagent.live.service``。

    2026-12-10 的真实事故：scan.py 从 ``kagent.live.service`` 导入 ``get_service``，
    每个区间边界都抛 ImportError，被 ``except`` 吞成 ``{}``——扫描照常返回、
    但横截面全在空快照上做。**这类错误必须靠测试抓，不能靠日志。**
    """
    import kagent.live.api as api_mod
    import kagent.live.service as svc_mod

    assert hasattr(api_mod, "get_service"), "get_service 必须在 kagent.live.api"
    assert not hasattr(svc_mod, "get_service"), (
        "kagent.live.service 里没有 get_service —— 说明这条断言过期了，"
        "请同步更新 scan.py 的导入路径"
    )
    assert callable(api_mod.get_service)


def test_C3_scan_module_imports_get_service_from_api():
    """scan.py 源码里，get_service 必须从 kagent.live.api 导入。"""
    import inspect

    from kagent.ivchannel import scan

    src = inspect.getsource(scan)
    assert "from kagent.live.api import get_service" in src
    assert "from kagent.live.service import get_service" not in src


def test_C3_require_fresh_is_still_the_default_path():
    """区间边界仍然走 require_fresh=True（不能被改成普通快照）。"""
    import inspect

    from kagent.ivchannel import scan

    src = inspect.getsource(scan.IvScanner._fresh_snapshot)
    assert "require_fresh=True" in src


def test_C3_empty_snapshot_marks_quality_degraded(iv_out):
    """拿不到快照时必须标 quality=degraded，不能安静地当正常结果。

    空快照 = 横截面全空。如果仍标 ok，UI 会把「没有语境」的结果当成正常结论看，
    这是「数据缺失假装成功」的典型形态（C5 / 失败显式化原则）。
    """
    from kagent.contracts.iv import IntervalFeature
    from kagent.ivchannel.clock import default_clock
    from kagent.ivchannel.scan import IvScanner

    class _Stub:
        name = "stub"

        def features_for_interval(self, **kw):
            return [IntervalFeature(code="SZ.000001", iv=kw["iv"], z_pts=1.0)]

    s = IvScanner(default_clock(), backend=_Stub())
    # 传真实分时：这条测试验的是「空快照 → degraded」，不是「没分时 → no_data」。
    _feed = {"SZ.000001": [{"t": "09:30", "price": 10.0, "vol": 100}]}
    meta = s.scan_boundary(hday="2026-12-09", boundary=(11, 0, "M1"),
                           snapshot={}, intraday=_feed)
    assert meta["status"] == "ok"
    assert meta["quality"] == "degraded", "空快照必须降级为 degraded"

    # 有快照 → 正常
    meta2 = s.scan_boundary(hday="2026-12-09", boundary=(10, 0, "O3"),
                            snapshot={"rows": [1]}, intraday={})
    assert meta2["quality"] == "ok"


# ───────────────────────── 分时分析图（周期 / 历史 / 标注） ─────────────────────────
@pytest.mark.live
def test_chart_period_validation():
    """周期只允许 1/5/15/30/60；非法周期必须 400。

    ⚠️ 标记为 ``live``：合法周期那 5 次请求会**真的去取分时行情**（实测约 9s），
    因为它验证的是「端点对合法参数返回 200」这条端到端契约。

    但**参数校验本身**（非法 → 400）根本不需要网络，那部分已由下面的
    ``test_chart_period_validation_rejects_bad_period`` 无网络覆盖。
    两者分工：默认回归跑纯校验，``pytest -m live`` 才跑这条端到端。
    """
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    c = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    assert c.get("/api/v2/iv/chart/000001?period=7").status_code == 400
    for p in (1, 5, 15, 30, 60):
        r = c.get(f"/api/v2/iv/chart/000001?period={p}")
        assert r.status_code == 200


def test_chart_period_validation_rejects_bad_period():
    """非法周期 → 400。**不取数**，所以能留在默认回归里。

    这是上面那条 ``@pytest.mark.live`` 用例的「快版本」：参数校验逻辑
    在进入取数之前就该返回，网络是否可用与此无关。
    """
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api_iv_chart
    from kagent.memory.store import InMemoryMemoryStore

    c = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    for bad in (7, 0, -1, 2, 120):
        r = c.get(f"/api/v2/iv/chart/000001?period={bad}")
        assert r.status_code == 400, f"period={bad} 应被拒绝，实得 {r.status_code}"
    # 允许的周期集合必须与常量同源，避免两处各写一份
    assert api_iv_chart.PERIODS == (1, 5, 15, 30, 60)


def test_chart_aggregate_buckets_preserve_volume():
    """N 分钟聚合：总量必须守恒，且时间戳取桶内首根。"""
    from kagent.live.api_iv_chart import _aggregate

    rows = [{"t": f"09:{30+i:02d}", "price": 10.0 + i * 0.01, "vol": 100.0, "avg": 10.0}
            for i in range(10)]
    agg = _aggregate(rows, 5)
    assert len(agg) == 2
    assert agg[0]["t"] == "09:30" and agg[1]["t"] == "09:35"
    assert sum(b["v"] for b in agg) == 1000.0, "聚合不得丢量"
    # 高点 = 桶内最大价、低点 = 最小价
    assert agg[0]["h"] == max(r["price"] for r in rows[:5])
    assert agg[0]["l"] == min(r["price"] for r in rows[:5])


def test_chart_aggregate_anchors_buckets_to_session_not_row_index():
    """缺行/半日不得错位：从 10:33 开始的行必须落进 10:30 的 5 分钟桶。"""
    from kagent.live.api_iv_chart import _aggregate

    rows = [{"t": f"10:{m:02d}", "price": 10.0 + i * 0.01, "vol": 100.0, "avg": 10.0}
            for i, m in enumerate(range(33, 38))]
    agg = _aggregate(rows, 5)
    assert [b["t"] for b in agg] == ["10:30", "10:35"]
    assert [b["bar_count"] for b in agg] == [2, 3]
    assert agg[0]["bucket_start"] == "10:30" and agg[0]["bucket_end"] == "10:35"
    assert agg[1]["bucket_start"] == "10:35" and agg[1]["bucket_end"] == "10:40"
    assert sum(b["v"] for b in agg) == 500.0, "聚合不得丢量"
    assert all(b["ohlc_quality"] == "CLOSE_ONLY" for b in agg)


def test_chart_aggregate_60m_bucket_end_labels_do_not_cross_lunch():
    """60m 桶用交易时段锚定：块首 09:30/10:30/13:00/14:00，块尾 10:30/11:30/14:00/15:00。"""
    from kagent.live.api_iv_chart import _aggregate

    rows = []
    for i in range(240):
        h, m = (divmod(9 * 60 + 30 + i, 60) if i < 120
                else divmod(13 * 60 + i - 120, 60))
        rows.append({"t": f"{h:02d}:{m:02d}", "price": 10.0 + i * 0.001,
                     "vol": 10.0, "avg": 10.0})
    agg = _aggregate(rows, 60)
    assert [b["t"] for b in agg] == ["09:30", "10:30", "13:00", "14:00"]
    assert [b["bucket_end"] for b in agg] == ["10:30", "11:30", "14:00", "15:00"]
    assert [b["bar_count"] for b in agg] == [60, 60, 60, 60]
    assert sum(b["v"] for b in agg) == 2400.0


def test_chart_auction_uses_0930_bar():
    """竞价 = 09:30 那一根（DEC-15：含集合竞价撮合量）。"""
    from kagent.live.api_iv_chart import _auction

    rows = [{"t": "09:30", "price": 10.5, "vol": 500.0, "avg": 10.5},
            {"t": "09:31", "price": 10.6, "vol": 500.0, "avg": 10.55}]
    a = _auction(rows)
    assert a is not None
    assert a["vol"] == 500.0
    assert a["ratio_of_day"] == pytest.approx(0.5)
    assert _auction([{"t": "09:31", "price": 1.0, "vol": 1.0, "avg": 1.0}]) is None


def test_chart_marks_map_every_hit(iv_out):
    """规则标注必须把**每一条**命中都映射出来，同区间多条规则也不合并丢弃。"""

    from kagent.ivchannel import store
    from kagent.live.api_iv_chart import _iv_marks

    rows = []
    for i in range(240):
        h, m = (divmod(9 * 60 + 30 + i, 60) if i < 120 else divmod(13 * 60 + i - 120, 60))
        rows.append({"t": f"{h:02d}:{m:02d}", "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0,
                     "v": 100.0, "avg": 10.0})

    store.write_day("2026-12-09", [
        _hit(rule_id="1★", iv_code="M1", iv_idx=4, direction="bullish"),
        _hit(rule_id="20", iv_code="M1", iv_idx=4, direction="bullish"),
        _hit(rule_id="19", iv_code="O3", iv_idx=3, direction="bearish"),
    ])
    marks = _iv_marks("000001", "2026-12-09", rows, 1)
    assert len(marks) == 3, "同一区间多条规则必须全部标出"
    assert {m["rule_id"] for m in marks} == {"1★", "20", "19"}
    # M1 = 10:00–11:00，在 240 根分钟序列里 x0 应落在第 30 根附近
    m1 = [m for m in marks if m["iv_code"] == "M1"][0]
    assert 29 <= m1["x0"] <= 31
    assert m1["x1"] >= m1["x0"]


def test_chart_marks_ignore_vector_snapshot_rows(iv_out):
    """无命中的「向量快照行」（rule_id 为空）不得画成标注。"""
    from kagent.ivchannel import store
    from kagent.live.api_iv_chart import _iv_marks

    rows = [{"t": "09:30", "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 1.0, "avg": 10.0},
            {"t": "09:31", "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 1.0, "avg": 10.0}]
    store.write_day("2026-12-09", [_hit(rule_id="", direction="neutral")])
    assert _iv_marks("000001", "2026-12-09", rows, 1) == []


def test_chart_history_reads_local_not_network(monkeypatch):
    """历史日期必须走本地数仓，不得调实时接口（否则切标的会很慢）。"""
    import inspect

    from kagent.live.api_iv_chart import iv_chart

    src = inspect.getsource(iv_chart)
    assert "is_today" in src and "_load_history" in src and "_load_today" in src
