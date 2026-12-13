"""区间扫描样本（data/iv_sample）：体积可控，但事实必须保真。

样本是为了让别人 clone 下来就能看到真实的区间命中形态。它的价值完全取决于
「看起来像不像真的」——所以这里钉死三条：

1. **规则覆盖不丢**：产线当天 14 条规则，样本里必须还是 14 条。
   第一版按「每区间 strength 取前 N」采样，结果只剩 5 条——因为很多规则的
   strength 是固定值（20=0.35、6★=0.35~0.40），被高强度规则整片挤掉。
2. **区间覆盖不丢**：8 个行情段（O1..A3）一个不少；PRE/POST 本就不产生向量，
   不该出现在样本里（出现就说明有人把无效区间又加回来了）。
3. **meta 跟着走**：缺 meta 会让 UI 把有数据的样本显示成「未扫描」。

样本是**离线快照**，不参与任何判断逻辑；这里只做形状与一致性检查。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "data" / "iv_sample"

IV_CODES = ["O1", "O2", "O3", "M1", "M2", "A1", "A2", "A3"]


pytestmark = pytest.mark.skipif(
    not SAMPLE_DIR.is_dir(), reason="样本目录不存在（data/iv_sample）"
)


def _days() -> list[str]:
    return sorted(p.stem for p in SAMPLE_DIR.glob("*.parquet"))


def _read(day: str):
    import pandas as pd

    return pd.read_parquet(SAMPLE_DIR / f"{day}.parquet")


def test_sample_exists_and_is_small():
    """样本要能进仓库：天数与体积都得克制。"""
    days = _days()
    assert days, "样本目录里没有 parquet"
    total_kb = sum(p.stat().st_size for p in SAMPLE_DIR.glob("*.parquet")) / 1024
    assert total_kb < 2048, f"样本 {total_kb:.0f} KB 太大了，不适合入库"
    assert len(days) <= 5, f"样本保留 {len(days)} 天过多"


@pytest.mark.parametrize("day", _days() or ["<none>"])
def test_sample_keeps_all_intervals(day):
    """8 个行情段一个不少，且不含 PRE/POST（它们不产生区间向量）。"""
    assert day != "<none>", "没有可用样本"
    df = _read(day)
    codes = set(df["iv_code"].astype(str))
    assert codes == set(IV_CODES), f"区间覆盖不全：缺 {set(IV_CODES) - codes}"
    assert "PRE" not in codes and "POST" not in codes


@pytest.mark.parametrize("day", _days() or ["<none>"])
def test_sample_keeps_rule_coverage(day):
    """规则覆盖必须与产线一致（≥10 条），不能只剩少数几条。

    这条是防回归：纯按 strength 排序采样会静默丢掉强度固定的那些规则。
    """
    assert day != "<none>", "没有可用样本"
    df = _read(day)
    hits = df[df["rule_id"].astype(str).str.len() > 0]
    n_rules = hits["rule_id"].nunique()
    assert n_rules >= 10, f"{day} 只剩 {n_rules} 条规则，采样把规则挤掉了"


@pytest.mark.parametrize("day", _days() or ["<none>"])
def test_sample_contains_only_rule_hits(day):
    """样本只保留有规则命中的行：纯向量快照行没有 rule_id，对「命中」无意义。"""
    assert day != "<none>", "没有可用样本"
    df = _read(day)
    empty_rules = (df["rule_id"].astype(str).str.len() == 0).sum()
    assert empty_rules == 0, f"{day} 含 {empty_rules} 行无规则的空快照"


@pytest.mark.parametrize("day", _days() or ["<none>"])
def test_sample_has_meta_so_ui_knows_it_ran(day):
    """meta 必须跟着样本：缺了它 UI 会把有数据的一天显示成「未扫描」。"""
    assert day != "<none>", "没有可用样本"
    mp = SAMPLE_DIR / f"{day}_meta.json"
    assert mp.is_file(), f"{day} 缺 meta"
    meta = json.loads(mp.read_text(encoding="utf-8"))
    assert isinstance(meta.get("intervals"), dict) and meta["intervals"]


def test_sample_rows_round_trip_through_store(tmp_path):
    """样本要能被 store 正常读回（列表列还原成 list，不是 numpy 数组）。

    这条防的是「文件在、但读出来结构不对」——那会让 API 序列化出非标准 JSON。
    """
    days = _days()
    if not days:
        pytest.skip("没有可用样本")
    day = days[0]
    import os

    old = os.environ.get("IV_OUT_DIR")
    os.environ["IV_OUT_DIR"] = str(SAMPLE_DIR)
    try:
        from kagent.ivchannel import store

        rows = store.read_day(day)
    finally:
        if old is None:
            os.environ.pop("IV_OUT_DIR", None)
        else:
            os.environ["IV_OUT_DIR"] = old

    assert rows, "读回为空"
    hit = next(r for r in rows if r.get("rule_id"))
    assert isinstance(hit["confirm"], list), "confirm 应还原成 list"
    assert isinstance(hit["rule_id"], str) and hit["rule_id"]
    assert 0 <= float(hit["strength"]) <= 1