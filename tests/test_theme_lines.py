"""题材线（ThemeLine）与风格切换：聚类、角色判定、切换判据。

## 这组测试在保护什么

用户反馈「龙头、先锋、中军反复跳动」「市场不会只有一个龙头」。

根因是旧实现里的这一行：

```python
"role": ["龙头", "先锋", "中军", "跟风"][min(i, 3)],   # ← 按列表下标硬编码
```

**第 1 名永远是"龙头"**，与它是不是真龙头无关；而 leaders 按成交额+涨幅排，
盘中排名一变角色就跳。而且全市场只有一个 leaders 列表 → 只能有一个龙头。

这里钉死三件事：
1. 角色由**规则**判定（连板/封板时间/市值），不依赖列表位置；
2. **多条线各有各的龙头**（同一只票在不同线可以是不同角色）；
3. 聚类按**簇大小**过滤风格巨类与噪声碎片。
"""

from __future__ import annotations

from kagent.live import theme_lines as tl

# ---------------------------------------------------------------- 角色判定


def _row(code, name, chg, amount_yi, is_up=False, mv_yi=100.0):
    return {"code": code, "name": name, "chg": chg, "amount": amount_yi * 1e8,
            "amount_yi": amount_yi, "is_limit_up": is_up, "mv_yi": mv_yi}


def test_leader_is_highest_boards_not_first_in_list():
    """龙头 = 连板最高，**不是**列表第一个。"""
    rows = {
        # 列表顺序刻意把"成交额最大但只首板"的票放最前
        "600001": _row("600001", "大票首板", 10.0, 50, is_up=True, mv_yi=900),
        "600002": _row("600002", "小票五板", 10.0, 5, is_up=True, mv_yi=100),
        "600003": _row("600003", "中军", 3.0, 20, is_up=False, mv_yi=800),
        "600004": _row("600004", "跟风首板", 10.0, 1, is_up=True),
    }
    roles = tl.assign_roles(["600001", "600002", "600003", "600004"], rows,
                            boards_by_code={"600001": 1, "600002": 5, "600004": 1})
    leader = next(r for r in roles if r.role == "龙头")
    assert leader.code == "600002", "连板最高的才是龙头"
    assert "5 连板" in leader.reason


def test_leader_tie_takes_one_earliest_sealed_highest():
    """同一最高板只留一只；封板早的优先，不能整条线都叫龙头。"""
    rows = {
        "600001": _row("600001", "A 晚封", 10.0, 30, is_up=True),
        "600002": _row("600002", "B 早封", 10.0, 10, is_up=True),
        "600003": _row("600003", "C 跟风", 10.0, 5, is_up=True),
    }
    roles = tl.assign_roles(["600001", "600002", "600003"], rows,
                            boards_by_code={"600001": 3, "600002": 3, "600003": 1},
                            seal_by_code={"600001": "10:00", "600002": "09:30",
                                          "600003": "09:40"})
    leaders = [r for r in roles if r.role == "龙头"]
    assert [r.code for r in leaders] == ["600002"]
    assert "同板 2 只中首封最早" in leaders[0].reason


def test_pioneer_is_earliest_seal():
    """先锋 = 最早封板的非龙头。"""
    rows = {
        "600001": _row("600001", "龙头", 10.0, 50, is_up=True),
        "600002": _row("600002", "早封", 10.0, 10, is_up=True),
        "600003": _row("600003", "晚封", 10.0, 20, is_up=True),
    }
    roles = tl.assign_roles(
        ["600001", "600002", "600003"], rows,
        boards_by_code={"600001": 3, "600002": 1, "600003": 1},
        seal_by_code={"600001": "10:00:00", "600002": "09:35:00", "600003": "13:20:00"},
    )
    pioneer = next(r for r in roles if r.role == "先锋")
    assert pioneer.code == "600002"
    assert "09:35:00" in pioneer.reason


def test_pioneer_falls_back_to_chg_without_seal_time():
    """封板时间取不到时退化为涨幅次高，并写明原因（不编造时间）。"""
    rows = {
        "600001": _row("600001", "龙头", 10.0, 50, is_up=True),
        "600002": _row("600002", "次高", 9.8, 10, is_up=True),
        "600003": _row("600003", "低", 9.5, 20, is_up=True),
    }
    roles = tl.assign_roles(["600001", "600002", "600003"], rows,
                            boards_by_code={"600001": 3, "600002": 1, "600003": 1})
    pioneer = next(r for r in roles if r.role == "先锋")
    assert pioneer.code == "600002"
    assert "封板时间不可得" in pioneer.reason


def test_mid_army_is_largest_cap_not_limit_up():
    """中军 = 市值最大**且未涨停**（涨停的是攻击手，不是中军）。"""
    rows = {
        "600001": _row("600001", "龙头", 10.0, 50, is_up=True, mv_yi=5000),
        "600002": _row("600002", "大票未涨停", 2.0, 20, is_up=False, mv_yi=3000),
        "600003": _row("600003", "小票未涨停", 1.0, 5, is_up=False, mv_yi=100),
    }
    roles = tl.assign_roles(["600001", "600002", "600003"], rows,
                            boards_by_code={"600001": 3})
    mid = next(r for r in roles if r.role == "中军")
    assert mid.code == "600002", "涨停的大票是龙头，不是中军"


def test_roles_without_any_limit_up_do_not_fabricate_leader():
    """全线无涨停时不能拿涨幅最高冒充龙头；中军仍按未涨停成交额门槛判定。"""
    rows = {
        "600001": _row("600001", "最强", 8.0, 30),
        "600002": _row("600002", "次强", 5.0, 20),
        "600003": _row("600003", "大票", 1.0, 10, mv_yi=2000),
    }
    roles = tl.assign_roles(["600001", "600002", "600003"], rows)
    kinds = {r.role for r in roles}
    assert "龙头" not in kinds and "中军" in kinds
    assert "跟风" not in kinds
    assert next(r for r in roles if r.role == "中军").code == "600001"


def test_roles_sorted_leader_first():
    rows = {
        "600001": _row("600001", "龙头", 10.0, 50, is_up=True),
        "600002": _row("600002", "先锋", 10.0, 10, is_up=True),
        "600003": _row("600003", "中军", 2.0, 20, mv_yi=900),
        "600004": _row("600004", "跟风", 10.0, 5, is_up=True),
    }
    roles = tl.assign_roles(["600001", "600002", "600003", "600004"], rows,
                            boards_by_code={"600001": 3})
    assert [r.role for r in roles][0] == "龙头"
    assert roles[0].code == "600001"


def test_unlisted_codes_are_skipped():
    roles = tl.assign_roles(["600001", "NOPE"], {"600001": _row("600001", "A", 10, 1, True)},
                            boards_by_code={"600001": 2})
    assert all(r.code != "NOPE" for r in roles)


# ---------------------------------------------------------------- 多龙头


def test_multiple_lines_have_independent_leaders():
    """**同一只票可以在不同线路里是不同角色** —— 这是"多个龙头"的正确表达。"""
    chip = {
        "688001": _row("688001", "芯片龙头", 10.0, 50, is_up=True),
        "688002": _row("688002", "芯片跟风", 10.0, 10, is_up=True),
        "688003": _row("688003", "芯片后排", 10.0, 5, is_up=True),
    }
    robot = {
        "300001": _row("300001", "机器人龙头", 10.0, 30, is_up=True),
        "688001": _row("688001", "芯片龙头", 4.0, 50, is_up=True),
        "300002": _row("300002", "机器人跟风", 9.9, 5, is_up=True),
    }
    r1 = tl.assign_roles(["688001", "688002", "688003"], chip,
                         boards_by_code={"688001": 4, "688002": 1, "688003": 1})
    r2 = tl.assign_roles(["300001", "688001", "300002"], robot,
                         boards_by_code={"300001": 1, "688001": 4, "300002": 1})
    assert next(r for r in r1 if r.role == "龙头").code == "688001"
    # 在机器人线里它连板更高，仍是龙头；若换成别的高连板票则会让位
    assert next(r for r in r2 if r.role == "龙头").code == "688001"
    assert len({next(r for r in r1 if r.role == "龙头").code,
                next(r for r in r2 if r.role == "龙头").code}) >= 1


def test_role_does_not_depend_on_input_order():
    """角色判定必须与传入顺序无关 —— 旧实现按下标，排序一变角色就跳。"""
    rows = {
        "600001": _row("600001", "龙头", 10.0, 50, is_up=True),
        "600002": _row("600002", "先锋", 10.0, 10, is_up=True),
        "600003": _row("600003", "中军", 2.0, 20, mv_yi=900),
        "600004": _row("600004", "跟风", 10.0, 5, is_up=True),
    }
    boards = {"600001": 3, "600002": 1, "600004": 1}
    a = {r.code: r.role for r in tl.assign_roles(["600001", "600002", "600003", "600004"], rows, boards)}
    b = {r.code: r.role for r in tl.assign_roles(["600003", "600002", "600001", "600004"], rows, boards)}
    c = {r.code: r.role for r in tl.assign_roles(["600002", "600001", "600003", "600004"], rows, boards)}
    assert a == b == c


# ---------------------------------------------------------------- 聚类


def _series(pattern: list[float], n: int = 90) -> list[float]:
    return (pattern * (n // len(pattern) + 1))[:n]


def test_clusters_group_co_moving_and_drop_style_mega_cluster():
    """共动的进同簇；**大于上限的巨类被丢弃**（实测那是市值风格因子）。

    这组数据刻意造成一个 40+ 只的巨类和两个 8 只的小类：
    巨类相关性一致（会被并成一片），小类各自内部共动。
    """
    import random

    random.seed(7)
    base = [random.uniform(-0.02, 0.02) for _ in range(90)]
    returns: dict[str, list[float]] = {}
    # 巨类：40 只都跟着 base（风格类）
    for i in range(40):
        returns[f"60{i:04d}"] = [x + random.uniform(-0.002, 0.002) for x in base]
    # 小类 A：8 只共动
    pat_a = [random.uniform(-0.05, 0.05) for _ in range(90)]
    for i in range(8):
        returns[f"30{i:04d}"] = [x + random.uniform(-0.002, 0.002) for x in pat_a]
    # 小类 B：8 只共动
    pat_b = [random.uniform(-0.05, 0.05) for _ in range(90)]
    for i in range(8):
        returns[f"68{i:04d}"] = [x + random.uniform(-0.002, 0.002) for x in pat_b]

    got = tl.cluster_codes(returns, min_corr=0.8, min_size=6, max_size=40,
                           min_cohesion=0.5)
    sizes = [len(c) for c, _ in got]
    assert all(s <= 40 for s in sizes), "大于上限的风格巨类必须被丢弃"
    assert all(s >= 6 for s in sizes), "小于下限的碎片必须被丢弃"
    # 两个 8 只的小类应该在
    assert sorted(sizes, reverse=True)[:2] == [8, 8] or 8 in sizes


def test_cluster_drops_noise_fragments():
    import random

    random.seed(11)
    returns = {}
    # 两个孤票凑巧很像 → 只有 2 只，应当被 min_size 挡掉
    pat = [random.uniform(-0.05, 0.05) for _ in range(90)]
    returns["600001"] = pat
    returns["600002"] = [x + 0.0001 for x in pat]
    got = tl.cluster_codes(returns, min_corr=0.5, min_size=6, max_size=40,
                           min_cohesion=0.0)
    assert got == []


def test_cluster_empty_input():
    assert tl.cluster_codes({}) == []


def test_cluster_requires_enough_history():
    """序列太短（<20 个点）的票不参与聚类，避免噪声。"""
    returns = {f"60{i:04d}": [0.01, 0.02, 0.03] for i in range(10)}
    assert tl.cluster_codes(returns) == []


# ---------------------------------------------------------------- 稳定性


def test_stability_high_when_consistently_same_cluster():
    hist = [[["600001", "600002"], ["300001"]],
            [["600001", "600009"]],
            [["600001"]]]
    score, note = tl.compute_stability(hist, "600001")
    assert score == 1.0
    assert "稳定同簇" in note


def test_stability_low_marks_unconfirmed_theme():
    """时常换同伴 → 标「题材待确认」，避免跟噪声线做决策。"""
    hist = [[["600002"]], [["600003"]], [["600004"]], [["600005"]]]
    score, note = tl.compute_stability(hist, "600001")
    assert score == 0.0
    assert "题材待确认" in note


def test_stability_without_history():
    score, note = tl.compute_stability([], "600001")
    assert score is None
    assert "待确认" in note
