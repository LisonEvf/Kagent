"""pytest 公共 fixtures（plan §10 测试策略）。

全部测试离线跑，不依赖实时 opentdx 服务器：数据层走 fixture 回放，
LLM 走离线 fallback provider。
"""

from __future__ import annotations

import os

import pytest

# 强制 LLM 走离线 fallback，避免测试连接真实网关（未设置时默认空 → 离线）。
os.environ.setdefault("LLM_GATEWAY_URL", "")
# 测试模式：禁止 API 层「写仓库 data/」的副作用（每日快照落盘、历史补建）。
os.environ.setdefault("KAGENT_API_TEST_MODE", "1")

FIXTURE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "fixtures",
)


@pytest.fixture(scope="session", autouse=True)
def _isolate_pool_store(tmp_path_factory):
    """把 ``pool_store`` 的数据目录重定向到 tmp，**禁止任何测试写进生产 data/**。

    ## 为什么必须有这个

    ``LiveMarketService._build_snapshot()`` 内部会 ``pool_store.save_limit_up(...)``。
    任何调用它的用例（``test_fail_limit_breadth``、``test_sentiment_persistence`` 等）
    即使把 ``cache_dir`` 指到 tmp，``pool_store.DIR`` 仍指向仓库的
    ``data/settings/pool/``——于是**测试夹板数据被写进了生产目录**。

    实测代价（2026-12-14）：``limit_up_2026-12-14.json`` 被写成了
    ``[{"code":"600000","name":"封板0"}, ...]`` 这类夹板数据，
    随后真实的「昨日涨停溢价 / 晋级率」都读到了它 →
    ``prev_pool_n`` 从 61 掉到 10，``promotion_rate`` 从 26.23% 变成 0。
    **测试全绿，用户看到的数是错的**——这是最坏的一种失效。

    ## 为什么必须是 session 作用域

    第一版写成 ``function`` 作用域，**仍然污染**：pytest 的 fixture 设置顺序是
    ``module`` 级先于 ``function`` 级。``test_fail_limit_breadth.py`` 的 ``breadth``
    是 ``scope="module"``，它在 function 级 autouse 建立**之前**就调了
    ``_build_snapshot()``，那次写入照样落在生产目录。``--setup-plan`` 看得最清楚：

        SETUP    M breadth              ← 先执行（DIR 还是生产目录）
            SETUP    F _isolate_pool_store   ← 后建立，已经晚了

    改成 session 作用域后，它在**第一个**测试之前就完成重定向。
    这里直接用赋值+还原（不用 monkeypatch，session 作用域生命周期跨越多个用例）。
    """
    from kagent.live import pool_store

    original = pool_store.DIR
    pool_store.DIR = tmp_path_factory.mktemp("pool_isolated")
    yield
    pool_store.DIR = original


@pytest.fixture(scope="session", autouse=True)
def _isolate_all_data_writes(tmp_path_factory):
    """把**其余所有**指向仓库 ``data/`` 的写盘入口也重定向到 tmp。

    ## 为什么这个 fixture 必须存在

    上面那个 ``pool_store`` 隔离只覆盖了一个模块，而 docstring 写的是
    「禁止任何测试写进生产 data/」——**说法比实现大**。实际还有一批模块级
    常量指向真实仓库目录，被用例触达就会写进生产数据：

    | 模块 | 常量 | 被谁写 |
    |---|---|---|
    | ``live.service`` | ``CACHE_DIR = data/cache/live`` | 快照 / 个股缓存 |
    | ``live.theme_lines_history`` | ``_DIR`` | 题材线历史落盘 |
    | ``live.verdict_ledger`` | ``DEFAULT_PATH`` | 判断卡结案 |
    | ``live.judgement_flips`` | ``DEFAULT_PATH`` | 判断翻转 |
    | ``live.review_settlement`` | ``DEFAULT_PATH`` | 复盘结算 |
    | ``agents.review`` | ``settings.calibration_store_path`` | 校准样本（本轮新增写侧） |
    | ``strategy.factor_weights`` / ``agents.advisors`` | ``DEFAULT_PATH`` / ``AUDIT_PATH`` | 权重与顾问审计 |
    | ``strategy.history_data`` | ``CACHE_DIR = data/cache/history`` | 日 K 缓存 |

    其中 ``calibration.json`` 的写侧是**本轮刚接上的**，而 ``scripts/test_gate.py``
    只比对 ``data/settings/pool/``——新增的写路径当时完全在门禁视野之外。

    这里统一改成 tmp：session 作用域保证在**第一个**用例之前生效
    （``module`` 级 fixture 会绕过 ``function`` 级 autouse，见上一个 fixture）。
    """
    import kagent.agents.review as review_mod
    import kagent.live.decisions_store as decisions_mod
    import kagent.live.judgement_flips as flips_mod
    import kagent.live.review_settlement as settle_mod
    import kagent.live.service as service_mod
    import kagent.live.session_archive as session_mod
    import kagent.live.theme_lines_history as tlh_mod
    import kagent.live.trace_memory as trace_mod
    import kagent.live.verdict_ledger as vl_mod
    import kagent.strategy.factor_weights as fw_mod
    import kagent.strategy.history_data as hd_mod

    tmp = tmp_path_factory.mktemp("data_isolated")
    (tmp / "settings").mkdir()
    (tmp / "memory").mkdir()
    (tmp / "cache").mkdir()

    patched: list[tuple[object, str, object]] = [
        (service_mod, "CACHE_DIR", tmp / "cache" / "live"),
        (hd_mod, "CACHE_DIR", tmp / "cache" / "history"),
        (tlh_mod, "_DIR", tmp / "history" / "theme_lines"),
        (vl_mod, "DEFAULT_PATH", tmp / "memory" / "verdict_log.jsonl"),
        # INVALID_PATH 必须一起隔离：accuracy()/history-stats 现在按 invalid 过滤，
        # 不隔离会读到生产 data 里的 J-0/J-1 等 invalid，导致测试里的同名字段被误删。
        (vl_mod, "INVALID_PATH", tmp / "memory" / "verdict_invalid.jsonl"),
        (flips_mod, "DEFAULT_PATH", tmp / "memory" / "flips.jsonl"),
        (settle_mod, "DEFAULT_PATH", tmp / "memory" / "review_settlement.jsonl"),
        (fw_mod, "DEFAULT_PATH", tmp / "settings" / "factor_weights.json"),
        (fw_mod, "AUDIT_PATH", tmp / "settings" / "factor_weight_audit.jsonl"),
        # 本轮补齐（`scripts/test_gate.py` 实测被测试改写的三处）：
        # 三者原先都在隔离之外，于是「跑一遍全量 = 往生产记忆中追加测试数据」。
        (trace_mod, "DEFAULT_PATH", tmp / "memory" / "analysis_trace.jsonl"),
        (decisions_mod, "DEFAULT_PATH", tmp / "memory" / "human_decisions.jsonl"),
        (session_mod, "INDEX_PATH", tmp / "memory" / "hermes_index.json"),
    ]
    originals = [(mod, name, getattr(mod, name)) for mod, name, _ in patched]
    for mod, name, value in patched:
        setattr(mod, name, value)

    # 校准库是「模块级单例 + settings 路径」，两边都要换：
    # 单例已经按旧路径 load 过，只改 settings 不换实例等于没生效。
    from kagent.metrics.calibration import CalibrationStore

    cal_path = str(tmp / "calibration.json")
    old_cal = review_mod._calibrators
    review_mod._calibrators = CalibrationStore(cal_path)

    # 验证引擎的状态文件（D15-09 起落盘）：走环境变量，因为它在实例构造时读。
    # 不隔离的话，跑测试会往 data/memory/ 写 verify_state.json，
    # 而且**会把真实盘面的卡片状态带进测试** —— 比污染文件更糟。
    _old_vs = os.environ.get("KAGENT_VERIFY_STATE")
    os.environ["KAGENT_VERIFY_STATE"] = str(tmp / "memory" / "verify_state.json")

    # 阶段执行痕迹（P2-3 起落盘）：同理由，不隔离会写进 data/memory/
    _old_pm = os.environ.get("KAGENT_PHASE_MARKS")
    os.environ["KAGENT_PHASE_MARKS"] = str(tmp / "memory" / "phase_marks.json")

    # 分钟复盘中间件：service._build_snapshot 会 capture_snapshot_state，
    # 必须把它写到的 var/minute_review 也隔离到 tmp，否则快照测试会往
    # 生产目录写当天的 state.json。读的是环境变量，所以这里设置即可。
    _old_md = os.environ.get("KAGENT_MINUTE_DIR")
    os.environ["KAGENT_MINUTE_DIR"] = str(tmp / "minute_review")

    # D15-25：从 history kline 重建的收盘 actual（review_source.settle_all 会读）。
    # 不隔离的话测试会读到生产的 data/memory/review_actuals_rebuilt.json。
    _old_ra = os.environ.get("KAGENT_REBUILT_ACTUALS_PATH")
    os.environ["KAGENT_REBUILT_ACTUALS_PATH"] = str(tmp / "memory" / "review_actuals_rebuilt.json")

    # 纸面账户也会持久化；不隔离会让单测读到/改写真实账户。
    _old_paper = os.environ.get("KAGENT_PAPER_STATE")
    os.environ["KAGENT_PAPER_STATE"] = str(tmp / "memory" / "paper_account.json")

    # 不可变预测账本：测试绝不能读取或写出生产的“已到期预测”，否则
    # 不同用例会互相看到对方的命中率/权重样本。
    _old_predictions = os.environ.get("KAGENT_PREDICTIONS_PATH")
    os.environ["KAGENT_PREDICTIONS_PATH"] = str(tmp / "memory" / "predictions.jsonl")
    _old_challenges = os.environ.get("KAGENT_CHALLENGES_PATH")
    os.environ["KAGENT_CHALLENGES_PATH"] = str(tmp / "memory" / "decision_challenges.jsonl")
    # LLM 配置也必须隔离：本机 data/settings/llm.json 里可能是真实 provider/key。
    # 不隔离时，旧 Agent 的单测会真的联网（全套从十几秒变成几十分钟），
    # 还会让断言随模型输出波动——测试本应全部走离线 fallback。
    _old_llm_settings = os.environ.get("KAGENT_LLM_SETTINGS")
    os.environ["KAGENT_LLM_SETTINGS"] = str(tmp / "settings" / "llm.json")

    yield

    if _old_llm_settings is None:
        os.environ.pop("KAGENT_LLM_SETTINGS", None)
    else:
        os.environ["KAGENT_LLM_SETTINGS"] = _old_llm_settings
    if _old_challenges is None:
        os.environ.pop("KAGENT_CHALLENGES_PATH", None)
    else:
        os.environ["KAGENT_CHALLENGES_PATH"] = _old_challenges
    if _old_predictions is None:
        os.environ.pop("KAGENT_PREDICTIONS_PATH", None)
    else:
        os.environ["KAGENT_PREDICTIONS_PATH"] = _old_predictions
    if _old_ra is None:
        os.environ.pop("KAGENT_REBUILT_ACTUALS_PATH", None)
    else:
        os.environ["KAGENT_REBUILT_ACTUALS_PATH"] = _old_ra
    if _old_paper is None:
        os.environ.pop("KAGENT_PAPER_STATE", None)
    else:
        os.environ["KAGENT_PAPER_STATE"] = _old_paper
    if _old_md is None:
        os.environ.pop("KAGENT_MINUTE_DIR", None)
    else:
        os.environ["KAGENT_MINUTE_DIR"] = _old_md
    if _old_pm is None:
        os.environ.pop("KAGENT_PHASE_MARKS", None)
    else:
        os.environ["KAGENT_PHASE_MARKS"] = _old_pm
    if _old_vs is None:
        os.environ.pop("KAGENT_VERIFY_STATE", None)
    else:
        os.environ["KAGENT_VERIFY_STATE"] = _old_vs
    for mod, name, value in originals:
        setattr(mod, name, value)
    review_mod._calibrators = old_cal


@pytest.fixture(scope="session", autouse=True)
def _disable_retry_backoff():
    """测试里关掉取数重试的退避等待。

    ## 为什么

    ``LiveMarketService._retry`` 默认 ``tries=4, delay=0.7``，累计退避
    0.7+1.4+2.1+2.8 ≈ **7 秒**。而测试用的 stub 对未实现的方法一律返回 ``[]``，
    于是**每一次空返回都白等 7 秒**。

    实测代价：``test_fail_limit_breadth`` 一个 setup 65.77s，
    ``test_sentiment_persistence`` 两个用例各 36.6s——**138 秒占全量 63%**，
    而它们测的逻辑本身毫秒级。

    退避是**失败路径的等待策略**，与业务逻辑无关；测试里没有限流，
    立刻失败反而更快暴露问题。生产默认值不受影响（仍为 1.0）。
    """
    from kagent.live.service import LiveMarketService

    original = LiveMarketService.retry_backoff
    LiveMarketService.retry_backoff = 0.0
    yield
    LiveMarketService.retry_backoff = original


@pytest.fixture
def fixture_dir() -> str:
    """离线 fixture 根目录（stocks/ + sectors/）。"""
    return FIXTURE_DIR


@pytest.fixture
def adapter(fixture_dir):
    from kagent.data.adapter import DataAdapter

    return DataAdapter(fixture_dir=fixture_dir)


@pytest.fixture
def empty_cache():
    return {}


@pytest.fixture(autouse=True)
def _reset_shared_dedup():
    """D5：每次测试前后重置共享去重单例（跨调用去重状态不跨测试泄漏）。"""
    from kagent.agents.event_dedup import reset_dedup

    reset_dedup()
    yield
    reset_dedup()


@pytest.fixture(autouse=True)
def _reset_paper_engine_state():
    """纸面账户是带文件持久化的进程单例：每个用例从干净的内存+文件开始。"""
    from kagent.strategy import paper_engine

    paper_engine._reset_for_tests()
    yield
    paper_engine._reset_for_tests()
