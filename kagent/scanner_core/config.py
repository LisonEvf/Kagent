"""配置加载与校验。

规则：时间常量只允许出现在 `config/scanner.yaml`，数值阈值只允许出现在
`config/thresholds.yaml`（DEC-10 / DEC-21）。本模块是代码访问它们的唯一入口。

## 配置随包走

两份 yaml 是 ``kagent/scanner_core/config/`` 里的**包内数据**（随 wheel 一起安装），
不再指向任何仓库外部目录——否则换台机器、或只 checkout 本仓库时，
区间表会在 import 阶段就找不到，整个 ``kagent.ivchannel.clock`` 直接崩掉。

需要临时换一份配置（调参、A/B）时用环境变量 ``SCANNER_CONFIG_DIR`` 指过去，
**不要**改这个包里的文件：它们是区间表的唯一来源，改了就等于改了全系统的时钟。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(
    os.environ.get("SCANNER_CONFIG_DIR") or (Path(__file__).resolve().parent / "config")
)
SCANNER_YAML = CONFIG_DIR / "scanner.yaml"
THRESHOLDS_YAML = CONFIG_DIR / "thresholds.yaml"


# ────────────────────────────────────────────────────────────────
# 极简 YAML 读取：优先 pyyaml；缺失时用内置子集解析器（只支持本项目用到的写法）
# ────────────────────────────────────────────────────────────────
def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError:  # pragma: no cover - 环境相关
        return _mini_yaml(path.read_text(encoding="utf-8"))
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _mini_yaml(text: str) -> dict[str, Any]:
    """支持：键: 值 / 键: {内联} / 键: [内联] / 缩进列表 / 注释。够本项目用。"""
    import json
    import re

    result: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, result)]

    def coerce(raw: str) -> Any:
        raw = raw.strip()
        if raw == "" or raw == "null":
            return None
        if raw.startswith("{") or raw.startswith("["):
            return json.loads(raw.replace("'", '"'))
        if raw.lower() in {"true", "false"}:
            return raw.lower() == "true"
        if re.fullmatch(r"-?\d+", raw):
            return int(raw)
        if re.fullmatch(r"-?\d+\.\d+", raw):
            return float(raw)
        return raw.strip("'\"")

    for line in text.splitlines():
        line = re.sub(r"\s+#\s.*$", "", line).rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        body = line.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if body.startswith("- "):
            if not isinstance(parent, list):
                continue
            parent.append(coerce(body[2:]))
            continue
        key, _, value = body.partition(":")
        key = key.strip()
        if isinstance(parent, dict):
            if value.strip() == "":
                child: Any = []
                parent[key] = child
                stack.append((indent, child))
            else:
                parent[key] = coerce(value)
    return result


# ────────────────────────────────────────────────────────────────
# 区间表
# ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Interval:
    idx: int
    code: str
    start: time
    end: time

    @property
    def minutes(self) -> int:
        return _min_of(self.end) - _min_of(self.start)


def _min_of(t: time) -> int:
    return t.hour * 60 + t.minute


def _parse_time(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def load_interval_table(data: dict[str, Any] | None = None) -> list[Interval]:
    """读取并校验区间表。校验不通过抛 ValueError（宁可在启动时炸，也不要在盘中出错）。"""
    data = data or _load_yaml(SCANNER_YAML)
    rows = data.get("intervals") or []
    if not rows:
        raise ValueError("scanner.yaml 缺少 intervals")
    table = [Interval(int(r["idx"]), str(r["code"]), _parse_time(r["start"]), _parse_time(r["end"]))
             for r in sorted(rows, key=lambda r: int(r["idx"]))]
    by_code = {iv.code: iv for iv in table}
    gap_windows = []
    for g in data.get("gaps") or []:
        a, b = by_code.get(str(g["from"])), by_code.get(str(g["to"]))
        if a is None or b is None:
            raise ValueError(f"gaps 引用了不存在的区间：{g}")
        gap_windows.append((_min_of(a.end), _min_of(b.start)))
    validate_interval_table(table, gap_windows)
    return table


def validate_interval_table(table: list[Interval],
                            gaps: list[tuple[int, int]] | None = None) -> None:
    """左闭右开、无重叠、idx 连续；除声明的机制断点（午休）外不得有空洞。"""
    if [iv.idx for iv in table] != list(range(len(table))):
        raise ValueError(f"区间 idx 必须从 0 连续：{ [iv.idx for iv in table] }")
    for iv in table:
        if _min_of(iv.end) <= _min_of(iv.start):
            raise ValueError(f"区间 {iv.code} 的 end 必须晚于 start")
    gaps = gaps or []
    windows = sorted((_min_of(iv.start), _min_of(iv.end), iv.code) for iv in table)
    for (s1, e1, c1), (s2, e2, c2) in zip(windows, windows[1:]):
        if e1 > s2:
            raise ValueError(f"区间重叠：{c1} 结束 {e1} > {c2} 开始 {s2}")
        if e1 < s2 and (e1, s2) not in gaps:
            raise ValueError(f"区间空洞：{c1} 结束 {e1} 与 {c2} 开始 {s2} 之间未被覆盖"
                             f"（若为机制断点须在 scanner.yaml 的 gaps 中声明）")


def load_thresholds(data: dict[str, Any] | None = None) -> dict[str, Any]:
    data = data or _load_yaml(THRESHOLDS_YAML)
    status = (data.get("calibration") or {}).get("status")
    if status not in {"uncalibrated", "calibrated"}:
        raise ValueError("thresholds.yaml 的 calibration.status 必须是 uncalibrated | calibrated")
    _check_grid_rule(data)
    return data


# ────────────────────────────────────────────────────────────────
# 机制突变子段（DEC-61）
# ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class SubSegment:
    code: str
    interval: str            # 所属评估区间 code
    start: time
    end: time
    exclude_from_baseline: bool = True
    exclude_from_rules: tuple[str, ...] = ()


def load_sub_segments(data: dict[str, Any] | None = None) -> list[SubSegment]:
    """读取机制突变子段，并校验它确实落在所属区间之内、且不越界。"""
    data = data or _load_yaml(SCANNER_YAML)
    table = {iv.code: iv for iv in load_interval_table(data)}
    out: list[SubSegment] = []
    for row in data.get("sub_segments") or []:
        iv = table.get(str(row["interval"]))
        if iv is None:
            raise ValueError(f"sub_segments 引用了不存在的区间：{row}")
        seg = SubSegment(
            code=str(row["code"]), interval=iv.code,
            start=_parse_time(row["start"]), end=_parse_time(row["end"]),
            exclude_from_baseline=bool(row.get("exclude_from_baseline", True)),
            exclude_from_rules=tuple(str(x) for x in (row.get("exclude_from_rules") or [])),
        )
        if not (_min_of(iv.start) <= _min_of(seg.start) < _min_of(seg.end) <= _min_of(iv.end)):
            raise ValueError(f"子段 {seg.code} 必须完整落在区间 {iv.code} 内且非空")
        out.append(seg)
    return out


def minute_to_interval(table: list[Interval], minute_label: str,
                       subs: list[SubSegment] | None = None) -> tuple[str | None, str | None]:
    """把 `HH:MM` 分钟定位到评估区间；若落在机制突变子段内，第二项返回子段 code。"""
    m = _min_of(_parse_time(minute_label))
    iv_code = None
    for iv in table:
        if _min_of(iv.start) <= m < _min_of(iv.end):
            iv_code = iv.code
            break
    sub_code = None
    for s in subs or []:
        if _min_of(s.start) <= m < _min_of(s.end):
            sub_code = s.code
            break
    return iv_code, sub_code


_GRID = {-2.0, -1.0, -0.8, -0.5, 0.0, 0.5, 0.8, 1.0, 1.5, 2.0, 2.5}


def _check_grid_rule(data: dict[str, Any], path: str = "") -> None:
    """DEC-21：z 类阈值只允许落在网格点上（防止「精调缩量阈值=0.68」式过拟合）。"""
    if isinstance(data, dict):
        for k, v in data.items():
            p = f"{path}.{k}" if path else k
            if k.startswith("z_") and isinstance(v, (int, float)) and not isinstance(v, bool):
                if float(v) not in _GRID:
                    raise ValueError(f"阈值 {p}={v} 不在网格 {sorted(_GRID)} 上（DEC-21）")
            else:
                _check_grid_rule(v, p)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            _check_grid_rule(v, f"{path}[{i}]")
