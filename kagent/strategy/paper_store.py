"""纸面账户状态文件（独立于展示用的 PaperAccount.to_dict）。

这里只做原子读写与隔离，不包含业务含义；完整状态由 paper_engine 序列化。
路径默认 ``<data_root>/memory/paper_account.json``，可用 KAGENT_PAPER_STATE
覆盖（测试隔离/迁移）。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path

from kagent.paths import data_root

SCHEMA = 1
_LOCK = threading.RLock()


class PaperStateError(ValueError):
    """状态文件不可读/版本不兼容/结构非法。"""


def state_path() -> Path:
    raw = os.environ.get("KAGENT_PAPER_STATE", "").strip()
    if raw:
        return Path(raw)
    return data_root() / "memory" / "paper_account.json"


def load_state() -> dict | None:
    """读取状态；不存在返回 None，损坏或版本不对抛 PaperStateError。"""
    path = state_path()
    if not path.exists():
        return None
    with _LOCK:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PaperStateError(f"{path} 读取失败：{type(exc).__name__}: {exc}") from exc
    if not isinstance(raw, dict):
        raise PaperStateError("状态文件根节点不是对象")
    schema = raw.get("schema")
    if schema != SCHEMA:
        raise PaperStateError(f"不支持的纸面状态版本：{schema!r}（期望 {SCHEMA}）")
    if not isinstance(raw.get("account"), dict):
        raise PaperStateError("状态文件缺少 account")
    return raw


def save_state(state: dict) -> None:
    """写临时文件 → fsync → os.replace；失败会清理临时文件并抛 OSError。"""
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    with _LOCK:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def quarantine() -> str:
    """把不可读状态文件改名隔离（不删除），返回隔离后的路径。"""
    path = state_path()
    if not path.exists():
        return ""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    n = 1
    while target.exists():
        target = path.with_name(f"{path.name}.corrupt-{stamp}-{n}")
        n += 1
    with _LOCK:
        os.replace(path, target)
    return str(target)


def remove() -> None:
    """删除状态文件（仅测试/显式重置用）。"""
    try:
        state_path().unlink(missing_ok=True)
    except OSError:
        pass


__all__ = ["SCHEMA", "PaperStateError", "state_path", "load_state",
           "save_state", "quarantine", "remove"]
