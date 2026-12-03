"""决策留痕持久化（D11-09）。

## 问题

``live/api.py`` 把「人工复核记录」存在模块级 ``_decisions: list[dict]`` 里：

```python
with _decisions_lock:
    _decisions.append(rec)
```

进程一重启就没了。而 ``/decisions`` 的语义是「人工复核已留痕」——**留痕的前提是
它还在**。纸面账户、胜率、教训全都依赖这条链，重启即丢等于样本永远攒不起来。

## 做法（沿用项目里已有的 JSONL 只追加模式）

- 单独一个文件 ``data/memory/human_decisions.jsonl``（已 gitignore，属本地状态）；
- **只追加**（与情景记忆同一原则：人工决策不可改）；
- 读的时候容忍坏行（手工编辑/断电写半行），跳过而不是整体报错；
- 提供 ``tail(n)`` 给 UI，``all()`` 给统计；写入用一把进程内锁 + 追加模式打开，
  保证同一进程内不会交错。

## 边界

- 只存人工决策，不存任何交易指令；
- 环境变量 ``KAGENT_DECISIONS_PATH`` 可改路径（测试用临时目录）。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "memory" / "human_decisions.jsonl"

_LOCK = threading.RLock()
MAX_TAIL = 500


def _path() -> Path:
    return Path(os.environ.get("KAGENT_DECISIONS_PATH") or DEFAULT_PATH)


def append(rec: dict) -> dict:
    """追加一条人工决策并返回记录。**写失败不抛**（留痕失败不应阻断用户操作）。"""
    p = _path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:  # 只记不抛
        from kagent.runtime import faults

        faults.record("api.decisions.persist", exc, kind="persist_failed")
    return rec


def all() -> list[dict]:
    """读取全部决策（坏行跳过）。文件不存在 → 空列表。"""
    p = _path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue        # 半行/手工编辑 → 跳过，不影响其余
    except OSError:
        return out
    return out


def tail(n: int = 50) -> list[dict]:
    """最近 n 条（给 ``GET /decisions``）。"""
    n = max(0, min(int(n or 0), MAX_TAIL))
    items = all()
    return items[-n:] if n else []


def count() -> int:
    return len(all())


def clear() -> None:
    """清空（测试/手工排障用）。"""
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass