"""RSI 反馈存储（Phase 0 数据基础 · 持久化）。

统一接口 :class:`FeedbackStore`。两种实现：
- :class:`InMemoryFeedbackStore` —— 本地 / 测试用，情景记忆式「只追加」语义。
- :class:`JSONFileFeedbackStore` —— 落盘到 JSON（可被 Git 管理，对接版本控制）。

硬约束（沿用 plan §0 协议 4）：
- **只追加不覆盖**：一条 ``AnalysisRecord`` 写入后，``outcome`` 只按目标代码增量
  回填（upsert by ``code``），不删除、不整体覆盖。``status`` 只能
  ``pending → verified`` 或 ``pending → expired``，不可回退。
- **可追溯**：查询按类型 / 日期 / 标签 / 验证状态过滤，命中即返回。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Iterable

from .contracts import (
    ANALYSIS_TYPE,
    AnalysisRecord,
    AnalysisOutcome,
    TargetPrediction,
)


class FeedbackStore(ABC):
    """反馈存储抽象接口。"""

    @abstractmethod
    def create_record(self, record: AnalysisRecord) -> str:
        """写入一条分析记录，返回 id（同 id 幂等）。"""

    @abstractmethod
    def get_record(self, record_id: str) -> AnalysisRecord | None:
        """读取单条记录。"""

    @abstractmethod
    def update_target(self, record_id: str, target: TargetPrediction) -> bool:
        """增量回填单个标的结果（按 code upsert）。记录不存在返回 False。"""

    @abstractmethod
    def set_logic_validation(self, record_id: str, text: str) -> bool:
        """写入 LLM 生成的逻辑证伪解释。记录不存在返回 False。"""

    @abstractmethod
    def finalize_record(
        self,
        record_id: str,
        status: str = "verified",
        direction_accuracy: float | None = None,
        aggregate_return_pct: float | None = None,
    ) -> bool:
        """标记记录最终验证状态。记录不存在返回 False。"""

    @abstractmethod
    def list_records(
        self,
        analysis_type: ANALYSIS_TYPE | None = None,
        verified: bool | None = None,
        tag: str | None = None,
        after: str | None = None,
        before: str | None = None,
    ) -> list[AnalysisRecord]:
        """过滤查询。"""

    @abstractmethod
    def health(self) -> dict[str, Any]:
        """连接巡检。"""


class InMemoryFeedbackStore(FeedbackStore):
    """进程内实现：情景记忆式只追加。"""

    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _uid() -> str:
        return (
            f"RSI-{datetime.now():%Y%m%d%H%M%S}"
            f"-{uuid.uuid4().hex[:4]}"
        )

    def create_record(self, record: AnalysisRecord) -> str:
        rid = record.id or self._uid()
        data = record.model_dump()
        data["id"] = rid
        with self._lock:
            # 幂等：同 id 不覆盖；新记录则写入
            if rid not in self._records:
                self._records[rid] = data
        return rid

    def get_record(self, record_id: str) -> AnalysisRecord | None:
        raw = self._records.get(record_id)
        if not raw:
            return None
        return AnalysisRecord(**raw)

    def update_target(self, record_id: str, target: TargetPrediction) -> bool:
        with self._lock:
            raw = self._records.get(record_id)
            if raw is None:
                return False
            targets = list(raw.get("outcome", {}).get("targets", []))
            # 原地 upsert（保持原始顺序）：命中则替换，否则追加
            replaced = False
            for i, t in enumerate(targets):
                if t.get("code") == target.code:
                    targets[i] = target.model_dump()
                    replaced = True
                    break
            if not replaced:
                targets.append(target.model_dump())
            outcome = dict(raw.get("outcome", {}))
            outcome["targets"] = targets
            raw["outcome"] = outcome
        return True

    def set_logic_validation(self, record_id: str, text: str) -> bool:
        with self._lock:
            raw = self._records.get(record_id)
            if raw is None:
                return False
            outcome = dict(raw.get("outcome", {}))
            outcome["logic_validation"] = text[:500]
            raw["outcome"] = outcome
        return True

    def finalize_record(
        self,
        record_id: str,
        status: str = "verified",
        direction_accuracy: float | None = None,
        aggregate_return_pct: float | None = None,
    ) -> bool:
        with self._lock:
            raw = self._records.get(record_id)
            if raw is None:
                return False
            # 状态不可回退
            existing = raw.get("outcome", {}).get("status", "pending")
            if existing == "verified" and status != "verified":
                status = "verified"
            outcome = dict(raw.get("outcome", {}))
            outcome["status"] = status
            if direction_accuracy is not None:
                outcome["direction_accuracy"] = round(direction_accuracy, 4)
            if aggregate_return_pct is not None:
                outcome["aggregate_return_pct"] = round(aggregate_return_pct, 4)
            outcome["verified_at"] = datetime.now().isoformat()
            raw["outcome"] = outcome
        return True

    def list_records(
        self,
        analysis_type: ANALYSIS_TYPE | None = None,
        verified: bool | None = None,
        tag: str | None = None,
        after: str | None = None,
        before: str | None = None,
    ) -> list[AnalysisRecord]:
        out: list[AnalysisRecord] = []
        for raw in self._records.values():
            if analysis_type and raw.get("analysis_type") != analysis_type:
                continue
            if verified is not None and raw.get("outcome", {}).get("status") != (
                "verified" if verified else "pending"
            ):
                # verified=True 匹配 verified；verified=False 匹配非 expired 的 pending
                if verified is False and raw.get("outcome", {}).get("status") == "expired":
                    continue
            if tag and tag not in raw.get("rsi_tags", []):
                continue
            ts = raw.get("timestamp", "")
            if after and str(ts) < after:
                continue
            if before and str(ts) > before:
                continue
            out.append(AnalysisRecord(**raw))
        out.sort(key=lambda r: r.timestamp, reverse=True)
        return out

    def health(self) -> dict[str, Any]:
        return {"store": "in_memory", "count": len(self._records), "ok": True}


class JSONFileFeedbackStore(FeedbackStore):
    """落盘到 JSON 文件：可被 Git 管理，对接版本控制（plan §5 回滚）。

    写入即追加到单文件 JSON 数组尾部；读取时加载全量。适合本地 / 小规模；
    大规模应切换 PostgreSQL（对接语义/程序记忆）。
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._records: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        items = payload if isinstance(payload, list) else payload.get("records", [])
        for it in items:
            self._records[it["id"]] = it

    def _flush(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        items = list(self._records.values())
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"records": items}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def create_record(self, record: AnalysisRecord) -> str:
        rid = record.id or self._uid()
        data = record.model_dump(mode="json")
        data["id"] = rid
        with self._lock:
            if rid not in self._records:
                self._records[rid] = data
                self._flush()
        return rid

    def get_record(self, record_id: str) -> AnalysisRecord | None:
        raw = self._records.get(record_id)
        if not raw:
            return None
        return AnalysisRecord(**raw)

    def update_target(self, record_id: str, target: TargetPrediction) -> bool:
        with self._lock:
            raw = self._records.get(record_id)
            if raw is None:
                return False
            targets = list(raw.get("outcome", {}).get("targets", []))
            replaced = False
            for i, t in enumerate(targets):
                if t.get("code") == target.code:
                    targets[i] = target.model_dump(mode="json")
                    replaced = True
                    break
            if not replaced:
                targets.append(target.model_dump(mode="json"))
            raw["outcome"] = {**raw.get("outcome", {}), "targets": targets}
            self._flush()
        return True

    def set_logic_validation(self, record_id: str, text: str) -> bool:
        with self._lock:
            raw = self._records.get(record_id)
            if raw is None:
                return False
            raw["outcome"] = {**raw.get("outcome", {}), "logic_validation": text[:500]}
            self._flush()
        return True

    def finalize_record(
        self,
        record_id: str,
        status: str = "verified",
        direction_accuracy: float | None = None,
        aggregate_return_pct: float | None = None,
    ) -> bool:
        with self._lock:
            raw = self._records.get(record_id)
            if raw is None:
                return False
            existing = raw.get("outcome", {}).get("status", "pending")
            if existing == "verified" and status != "verified":
                status = "verified"
            outcome = dict(raw.get("outcome", {}))
            outcome["status"] = status
            if direction_accuracy is not None:
                outcome["direction_accuracy"] = round(direction_accuracy, 4)
            if aggregate_return_pct is not None:
                outcome["aggregate_return_pct"] = round(aggregate_return_pct, 4)
            outcome["verified_at"] = datetime.now().isoformat()
            raw["outcome"] = outcome
            self._flush()
        return True

    def list_records(
        self,
        analysis_type: ANALYSIS_TYPE | None = None,
        verified: bool | None = None,
        tag: str | None = None,
        after: str | None = None,
        before: str | None = None,
    ) -> list[AnalysisRecord]:
        out: list[AnalysisRecord] = []
        for raw in self._records.values():
            if analysis_type and raw.get("analysis_type") != analysis_type:
                continue
            if verified is not None:
                st = raw.get("outcome", {}).get("status", "pending")
                if verified and st != "verified":
                    continue
                if not verified and st in ("verified", "expired"):
                    continue
            if tag and tag not in raw.get("rsi_tags", []):
                continue
            ts = str(raw.get("timestamp", ""))
            if after and ts < after:
                continue
            if before and ts > before:
                continue
            out.append(AnalysisRecord(**raw))
        out.sort(key=lambda r: r.timestamp, reverse=True)
        return out

    def health(self) -> dict[str, Any]:
        return {"store": "json_file", "path": self.path,
                "count": len(self._records), "ok": True}


def build_store(kind: str = "memory", path: str | None = None) -> FeedbackStore:
    """按 kind 构建 store：``memory``（默认/测试）或 ``json_file``。"""
    if kind == "json_file":
        if not path:
            raise ValueError("json_file store 需指定 path")
        return JSONFileFeedbackStore(path)
    if kind == "memory":
        return InMemoryFeedbackStore()
    raise ValueError(f"未知 store kind: {kind}（仅 memory / json_file）")
