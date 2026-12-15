"""验证引擎的状态必须活过进程重启（D15-09）。

## 这个缺陷为什么危险

``VerificationEngine`` 的基线规则是「某张卡第一次求值只建基线（SUSPENDED），
第二次起才判定」——规则本身是对的（避免"刚提出就被推翻"）。

但 ``_state`` 以前是**纯内存**的。于是进程一重启，所有卡又成了"第一次求值"，
再写一次 SUSPENDED。后果链条：

    重启 → 回基线 → 日终快照抓到 SUSPENDED → 结案率低 → 校准样本到不了 30

实测：**51 条结案里 44 条是 SUSPENDED，真正有结论的只有 7 条**。
证据是 2026-12-07 同一张卡在 14:46:52 是 CONFIRMED、14:47:42 回到
SUSPENDED、14:48:13 又是 CONFIRMED —— 那不是判定在抖，是状态没活过重启。
"""

from __future__ import annotations

import json


from kagent.live import verify
from kagent.live.verify import VerificationEngine


def _cards(limit_up: int = 50) -> list[dict]:
    return [{
        "id": "J-20261215-01",
        "title": "测试卡",
        "status": verify.SUSPENDED,
        "checks": [{
            "key": "limit_up", "kind": "confirm", "text": "涨停 ≥ 10",
            "expr": {"op": "gt", "path": "breadth.limit_up", "value": 10},
        }],
    }]


def _snap(limit_up: int = 50) -> dict:
    return {"breadth": {"limit_up": limit_up}}


def test_first_run_only_builds_baseline(tmp_path):
    """首次求值只建基线，不判定 —— 这是基线规则本身。"""
    eng = VerificationEngine(state_path=tmp_path / "vs.json")
    eng.run(_snap(), _cards())
    assert eng.state_of("J-20261215-01")["status"] == verify.SUSPENDED


def test_second_run_in_same_process_judges(tmp_path):
    eng = VerificationEngine(state_path=tmp_path / "vs.json")
    cards = _cards()
    eng.run(_snap(), cards)
    eng.run(_snap(), cards)
    assert eng.state_of("J-20261215-01")["status"] == verify.CONFIRMED


def test_state_survives_restart(tmp_path):
    """**核心回归**：重启后不应回到基线。

    旧实现这里会退回 SUSPENDED —— 因为 ``_state`` 是新的空 dict。
    """
    path = tmp_path / "vs.json"
    eng = VerificationEngine(state_path=path)
    eng.run(_snap(), _cards())
    assert eng.state_of("J-20261215-01")["status"] == verify.SUSPENDED

    # 模拟进程重启：新实例读同一个文件
    eng2 = VerificationEngine(state_path=path)
    assert eng2.state_of("J-20261215-01") is not None, "重启后状态丢失"
    assert eng2.state_of("J-20261215-01")["status"] == verify.SUSPENDED

    # 重启后的第一次 run 必须是"第二次求值"，直接判定
    eng2.run(_snap(), _cards())
    assert eng2.state_of("J-20261215-01")["status"] == verify.CONFIRMED, (
        "重启后又执行了一次基线 —— 状态没带过重启")


def test_state_file_is_valid_json_and_atomic(tmp_path):
    path = tmp_path / "vs.json"
    eng = VerificationEngine(state_path=path)
    eng.run(_snap(), _cards())
    doc = json.loads(path.read_text("utf-8"))
    assert "states" in doc
    assert "J-20261215-01" in doc["states"]
    # 原子替换：不应该留下 .tmp 中间文件
    assert not list(tmp_path.glob("*.tmp"))


def test_corrupt_state_file_does_not_crash(tmp_path):
    """状态文件损坏 → 记 fault、当作空状态，**不抛异常**。

    验证层失败绝不允许拖垮判断卡（与模块里其他 except 的约定一致）。
    """
    path = tmp_path / "vs.json"
    path.write_text("{ this is not json", encoding="utf-8")
    eng = VerificationEngine(state_path=path)      # 不应抛
    assert eng.state_of("J-20261215-01") is None
    eng.run(_snap(), _cards())                      # 也不应抛
    assert eng.state_of("J-20261215-01") is not None


def test_missing_state_file_is_fine(tmp_path):
    eng = VerificationEngine(state_path=tmp_path / "nope.json")
    assert eng.state_of("x") is None
    assert eng._load_error == ""


def test_reset_clears_and_persists(tmp_path):
    path = tmp_path / "vs.json"
    eng = VerificationEngine(state_path=path)
    eng.run(_snap(), _cards())
    assert eng.state_of("J-20261215-01") is not None
    eng.reset()
    assert eng.state_of("J-20261215-01") is None
    # reset 后重启也不该把旧状态带回来
    eng2 = VerificationEngine(state_path=path)
    assert eng2.state_of("J-20261215-01") is None


def test_state_cap_keeps_newest(tmp_path, monkeypatch):
    """超过上限时丢最旧的（卡 id 带日期，等价于丢最老的一天）。"""
    monkeypatch.setattr(VerificationEngine, "MAX_STATES", 3)
    eng = VerificationEngine(state_path=tmp_path / "vs.json")
    for i in range(6):
        cards = [{"id": f"J-2026121{i}-01", "status": verify.SUSPENDED,
                  "checks": [{"key": "k", "kind": "confirm", "text": "",
                              "expr": {"op": "gt", "path": "breadth.limit_up",
                                       "value": 999}}]}]
        eng.run(_snap(), cards)
    assert len(eng._state) <= 3


def test_default_path_is_under_data_memory(monkeypatch, tmp_path):
    """默认落点必须在 data/memory 下（而不是相对 CWD）。"""
    monkeypatch.delenv("KAGENT_VERIFY_STATE", raising=False)
    eng = VerificationEngine()
    assert eng._path is not None
    assert eng._path.name == "verify_state.json"
    assert "data" in eng._path.parts and "memory" in eng._path.parts
    assert eng._path.is_absolute()


def test_engine_reads_env_override(monkeypatch, tmp_path):
    target = tmp_path / "custom.json"
    monkeypatch.setenv("KAGENT_VERIFY_STATE", str(target))
    eng = VerificationEngine()
    assert eng._path == target


# ---------------------------------------------------------------- 并发回写（D15-14）

def test_concurrent_save_is_clean(tmp_path):
    """线上实测：固定 .tmp + 无锁 → Windows PermissionError [WinError 32]。

    /pulse 的 faults 在 10:00 / 10:37 / 10:43 各记了一次 live.verify.save。
    现在改成锁 + 唯一临时名 + 重试：并发回写不得报错、不得留 .tmp、文件必须可读。
    """
    import threading

    from kagent.runtime import faults

    eng = VerificationEngine(state_path=tmp_path / "vs.json")
    eng.run(_snap(), _cards())
    faults.reset()

    errors: list[Exception] = []

    def writer() -> None:
        try:
            for _ in range(30):
                eng._save()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"并发回写抛错：{errors[:2]}"
    snap = faults.snapshot()
    assert "live.verify.save" not in (snap.get("by_scope") or {}), (
        f"并发回写仍记了 fault：{snap.get('by_scope')}")
    data = json.loads((tmp_path / "vs.json").read_text(encoding="utf-8"))
    assert "states" in data and data["states"]
    assert not list(tmp_path.glob("*.tmp")), f"残留临时文件：{list(tmp_path.glob('*.tmp'))}"


def test_save_uses_unique_tmp_names(tmp_path):
    """源码约束：临时文件名必须带唯一后缀（不能是固定的 .tmp）。"""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "kagent" / "live" / "verify.py"
    text = src.read_text("utf-8")
    assert "threading.get_ident()" in text and "os.replace(tmp, path)" in text
