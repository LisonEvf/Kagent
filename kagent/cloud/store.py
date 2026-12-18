"""云端账户 / Token 账本的 SQLite 存储（零外部依赖，便于单机或小规模部署）。

一张表一件事，所有余额变动都同时写一条 ``ledger`` 追加账：

- ``machines``      机器（机器码即账户）、Token 余额、累计消耗
- ``ledger``        Token 变动流水（充值 / 管理加额 / LLM 扣费）
- ``redeem_codes``  充值码（一次性，兑换后记下 ``used_by`` / ``used_at``）
- ``usage_events``  LLM 用量明细（prompt / completion / total token、模型）
- ``meta``          服务端签名 secret 等 KV

金额单位就是 **token**：LLM 一次调用消耗
``prompt_tokens + completion_tokens``，直接从机器余额扣。
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS machines (
    machine_code  TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    hostname      TEXT NOT NULL DEFAULT '',
    app_version   TEXT NOT NULL DEFAULT '',
    balance_tokens INTEGER NOT NULL DEFAULT 0,
    used_tokens    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ledger (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    machine_code TEXT NOT NULL,
    ts           TEXT NOT NULL,
    delta        INTEGER NOT NULL,
    kind         TEXT NOT NULL,
    note         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ledger_machine ON ledger(machine_code, id DESC);

CREATE TABLE IF NOT EXISTS redeem_codes (
    code       TEXT PRIMARY KEY,
    tokens     INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    used_by    TEXT,
    used_at    TEXT
);

CREATE TABLE IF NOT EXISTS usage_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                TEXT NOT NULL,
    machine_code      TEXT NOT NULL,
    model             TEXT NOT NULL DEFAULT '',
    provider          TEXT NOT NULL DEFAULT '',
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens      INTEGER NOT NULL DEFAULT 0,
    source            TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_usage_machine ON usage_events(machine_code, id DESC);

CREATE TABLE IF NOT EXISTS llm_sources (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    provider      TEXT NOT NULL DEFAULT 'openai',
    base_url      TEXT NOT NULL DEFAULT '',
    api_key       TEXT NOT NULL DEFAULT '',
    model         TEXT NOT NULL DEFAULT '',
    gateway_url   TEXT NOT NULL DEFAULT '',
    gateway_token TEXT NOT NULL DEFAULT '',
    timeout_s     REAL NOT NULL DEFAULT 20.0,
    enabled       INTEGER NOT NULL DEFAULT 1,
    priority      INTEGER NOT NULL DEFAULT 100,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
"""

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class CloudError(Exception):
    """可预期的业务错误（给 API 转成 4xx，而不是 500）。"""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _new_redeem_code() -> str:
    groups = ["".join(secrets.choice(_CODE_ALPHABET) for _ in range(4)) for _ in range(4)]
    return "RCH-" + "-".join(groups)


class CloudStore:
    """SQLite 账本。一个实例可以给 FastAPI 的多线程 handler 共用（内部有 RLock）。"""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            path = default_db_path()
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.path, timeout=30.0, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------------------------------------------------------------- meta

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key=?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self._conn.commit()

    # ----------------------------------------------------------- LLM sources

    def list_llm_sources(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        """上游 LLM 来源，按优先级升序（数字小 = 先试）。"""
        sql = "SELECT * FROM llm_sources"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY priority ASC, id ASC"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        return [_row(r) or {} for r in rows]

    def get_llm_source(self, source_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM llm_sources WHERE id=?", (int(source_id),)
            ).fetchone()
        return _row(row)

    def create_llm_source(
        self,
        *,
        name: str,
        provider: str,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        gateway_url: str = "",
        gateway_token: str = "",
        timeout_s: float = 20.0,
        enabled: bool = True,
        priority: int = 100,
    ) -> dict[str, Any]:
        now = _now()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO llm_sources(name, provider, base_url, api_key, model, "
                "gateway_url, gateway_token, timeout_s, enabled, priority, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(name)[:80], str(provider)[:20], str(base_url)[:500],
                    str(api_key or ""), str(model)[:160], str(gateway_url)[:500],
                    str(gateway_token or ""), float(timeout_s), int(bool(enabled)),
                    int(priority), now, now,
                ),
            )
            self._conn.commit()
            source_id = int(cur.lastrowid)
        row = self.get_llm_source(source_id)
        assert row is not None
        return row

    def update_llm_source(self, source_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = (
            "name", "provider", "base_url", "api_key", "model", "gateway_url",
            "gateway_token", "timeout_s", "enabled", "priority",
        )
        vals = {k: fields[k] for k in allowed if k in fields}
        if not vals:
            return self.get_llm_source(source_id)
        with self._lock:
            exists = self._conn.execute(
                "SELECT 1 FROM llm_sources WHERE id=?", (int(source_id),)
            ).fetchone()
            if exists is None:
                return None
            sets = ", ".join(f"{k}=?" for k in vals)
            self._conn.execute(
                f"UPDATE llm_sources SET {sets}, updated_at=? WHERE id=?",
                (*vals.values(), _now(), int(source_id)),
            )
            self._conn.commit()
        return self.get_llm_source(source_id)

    def delete_llm_source(self, source_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM llm_sources WHERE id=?", (int(source_id),)
            )
            self._conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------- machines

    def get_machine(self, machine_code: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM machines WHERE machine_code=?", (machine_code,)
            ).fetchone()
        return _row(row)

    def balance(self, machine_code: str) -> int | None:
        row = self.get_machine(machine_code)
        return int(row["balance_tokens"]) if row else None

    def ensure_machine(
        self, machine_code: str, *, hostname: str = "", app_version: str = ""
    ) -> dict[str, Any]:
        now = _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO machines(machine_code, created_at, last_seen_at, hostname, app_version) "
                "VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(machine_code) DO UPDATE SET "
                " last_seen_at=excluded.last_seen_at, "
                " hostname=CASE WHEN excluded.hostname<>'' THEN excluded.hostname ELSE machines.hostname END, "
                " app_version=CASE WHEN excluded.app_version<>'' THEN excluded.app_version ELSE machines.app_version END",
                (machine_code, now, now, hostname[:120], app_version[:64]),
            )
            self._conn.commit()
        row = self.get_machine(machine_code)
        assert row is not None
        return row

    def list_machines(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM machines ORDER BY last_seen_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [_row(r) or {} for r in rows]

    def touch_machine(self, machine_code: str) -> None:
        """刷新 last_seen_at（鉴权中间件按 30 秒节流调用，不记流水）。"""
        with self._lock:
            self._conn.execute(
                "UPDATE machines SET last_seen_at=? WHERE machine_code=?",
                (_now(), machine_code),
            )
            self._conn.commit()

    def stats_summary(self) -> dict[str, Any]:
        """管理台顶部汇总：机器数 / 余额 / 已耗 / 充值码 / 用量事件。"""
        with self._lock:
            m = self._conn.execute(
                "SELECT COUNT(*) AS machines, "
                "COALESCE(SUM(balance_tokens), 0) AS total_balance_tokens, "
                "COALESCE(SUM(used_tokens), 0) AS total_used_tokens FROM machines"
            ).fetchone()
            c = self._conn.execute(
                "SELECT COUNT(*) AS codes_total, "
                "COALESCE(SUM(CASE WHEN used_by IS NOT NULL THEN 1 ELSE 0 END), 0) AS codes_used, "
                "COALESCE(SUM(CASE WHEN used_by IS NULL THEN 1 ELSE 0 END), 0) AS codes_unused, "
                "COALESCE(SUM(CASE WHEN used_by IS NULL THEN tokens ELSE 0 END), 0) AS codes_unused_tokens "
                "FROM redeem_codes"
            ).fetchone()
            u = self._conn.execute(
                "SELECT COUNT(*) AS usage_events, "
                "COALESCE(SUM(total_tokens), 0) AS usage_total_tokens, "
                "COALESCE(SUM(prompt_tokens), 0) AS usage_prompt_tokens, "
                "COALESCE(SUM(completion_tokens), 0) AS usage_completion_tokens FROM usage_events"
            ).fetchone()
            l = self._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN delta > 0 THEN delta ELSE 0 END), 0) AS total_credited, "
                "COALESCE(SUM(CASE WHEN delta < 0 THEN -delta ELSE 0 END), 0) AS total_debited FROM ledger"
            ).fetchone()
        return {
            "machines": int(m["machines"]),
            "total_balance_tokens": int(m["total_balance_tokens"]),
            "total_used_tokens": int(m["total_used_tokens"]),
            "codes_total": int(c["codes_total"]),
            "codes_used": int(c["codes_used"]),
            "codes_unused": int(c["codes_unused"]),
            "codes_unused_tokens": int(c["codes_unused_tokens"]),
            "usage_events": int(u["usage_events"]),
            "prompt_tokens": int(u["usage_prompt_tokens"]),
            "completion_tokens": int(u["usage_completion_tokens"]),
            "total_tokens": int(u["usage_total_tokens"]),
            "total_credited": int(l["total_credited"]),
            "total_debited": int(l["total_debited"]),
        }

    # ---------------------------------------------------------------- ledger

    def _append_ledger(
        self, machine_code: str, delta: int, kind: str, note: str, *, commit: bool = True
    ) -> None:
        self._conn.execute(
            "INSERT INTO ledger(machine_code, ts, delta, kind, note) VALUES(?,?,?,?,?)",
            (machine_code, _now(), int(delta), kind, (note or "")[:500]),
        )
        if commit:
            self._conn.commit()

    def add_credits(
        self, machine_code: str, tokens: int, *, kind: str = "topup", note: str = ""
    ) -> dict[str, Any]:
        """给机器加 Token 余额；``tokens`` 必须为正。返回最新 machine 行。"""
        tokens = int(tokens)
        if tokens <= 0:
            raise CloudError("bad_tokens", "充值 Token 数必须大于 0")
        self.ensure_machine(machine_code)
        with self._lock:
            self._conn.execute(
                "UPDATE machines SET balance_tokens=balance_tokens+? WHERE machine_code=?",
                (tokens, machine_code),
            )
            self._append_ledger(machine_code, tokens, kind, note, commit=False)
            self._conn.commit()
        row = self.get_machine(machine_code)
        assert row is not None
        return row

    def ledger(self, machine_code: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ledger WHERE machine_code=? ORDER BY id DESC LIMIT ?",
                (machine_code, int(limit)),
            ).fetchall()
        return [_row(r) or {} for r in rows]

    def all_ledger(self, machine_code: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """管理员看充值 / 消费流水；不传机器码就是全机器最近 limit 条。"""
        limit = max(1, min(500, int(limit)))
        with self._lock:
            if machine_code:
                rows = self._conn.execute(
                    "SELECT * FROM ledger WHERE machine_code=? ORDER BY id DESC LIMIT ?",
                    (machine_code, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [_row(r) or {} for r in rows]

    # ------------------------------------------------------------ redeem code

    def create_redeem_codes(
        self, tokens: int, count: int = 1
    ) -> list[dict[str, Any]]:
        tokens = int(tokens)
        count = int(count)
        if tokens <= 0:
            raise CloudError("bad_tokens", "充值码 Token 数必须大于 0")
        if not 1 <= count <= 200:
            raise CloudError("bad_count", "单次生成 1–200 个充值码")
        out: list[dict[str, Any]] = []
        now = _now()
        with self._lock:
            while len(out) < count:
                code = _new_redeem_code()
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO redeem_codes(code, tokens, created_at) VALUES(?,?,?)",
                    (code, tokens, now),
                )
                if cur.rowcount == 1:
                    out.append({"code": code, "tokens": tokens, "created_at": now})
            self._conn.commit()
        return out

    def list_redeem_codes(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM redeem_codes ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [_row(r) or {} for r in rows]

    def redeem(self, machine_code: str, code: str) -> dict[str, Any]:
        """兑换充值码（一次性 + 原子）。返回加了多少与最新余额。"""
        code = str(code or "").strip().upper()
        if not code:
            raise CloudError("invalid_code", "请输入充值码", 400)
        self.ensure_machine(machine_code)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT * FROM redeem_codes WHERE code=?", (code,)
                ).fetchone()
                if row is None:
                    raise CloudError("invalid_code", "充值码不存在")
                if row["used_by"]:
                    raise CloudError("used_code", "充值码已被使用")
                cur = self._conn.execute(
                    "UPDATE redeem_codes SET used_by=?, used_at=? "
                    "WHERE code=? AND used_by IS NULL",
                    (machine_code, _now(), code),
                )
                if cur.rowcount != 1:
                    raise CloudError("used_code", "充值码已被使用")
                tokens = int(row["tokens"])
                self._conn.execute(
                    "UPDATE machines SET balance_tokens=balance_tokens+? WHERE machine_code=?",
                    (tokens, machine_code),
                )
                self._append_ledger(
                    machine_code, tokens, "redeem", f"充值码 {code}", commit=False
                )
                self._conn.commit()
            except CloudError:
                self._conn.rollback()
                raise
            except Exception:
                self._conn.rollback()
                raise
        row = self.get_machine(machine_code)
        assert row is not None
        return {"added_tokens": tokens, "balance_tokens": int(row["balance_tokens"])}

    # ------------------------------------------------------------ LLM usage

    def charge_llm(
        self,
        machine_code: str,
        prompt_tokens: int,
        completion_tokens: int,
        *,
        model: str = "",
        provider: str = "",
        source: str = "",
    ) -> dict[str, Any]:
        """按 token 用量扣费。用量为 0 时什么也不做；返回最新 machine 行。"""
        pt = max(0, int(prompt_tokens or 0))
        ct = max(0, int(completion_tokens or 0))
        total = pt + ct
        with self._lock:
            row = self._conn.execute(
                "SELECT balance_tokens FROM machines WHERE machine_code=?", (machine_code,)
            ).fetchone()
            if row is None:
                raise CloudError("unknown_machine", "机器码未注册", 404)
            if total <= 0:
                return self.get_machine(machine_code) or {}
            ts = _now()
            self._conn.execute(
                "UPDATE machines SET balance_tokens=balance_tokens-?, used_tokens=used_tokens+? "
                "WHERE machine_code=?",
                (total, total, machine_code),
            )
            self._conn.execute(
                "INSERT INTO usage_events(ts, machine_code, model, provider, "
                " prompt_tokens, completion_tokens, total_tokens, source) VALUES(?,?,?,?,?,?,?,?)",
                (ts, machine_code, str(model)[:120], str(provider)[:40], pt, ct, total, str(source)[:80]),
            )
            self._append_ledger(
                machine_code, -total, "llm",
                " · ".join(x for x in (str(model)[:80], str(source)[:80]) if x),
                commit=False,
            )
            self._conn.commit()
        return self.get_machine(machine_code) or {}

    def usage(self, machine_code: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM usage_events WHERE machine_code=? ORDER BY id DESC LIMIT ?",
                (machine_code, int(limit)),
            ).fetchall()
        return [_row(r) or {} for r in rows]


def default_db_path() -> Path:
    """云端账本默认落盘位置：``KAGENT_CLOUD_DB`` 或 ``<var_dir>/cloud/cloud.db``。"""
    env = os.environ.get("KAGENT_CLOUD_DB")
    if env:
        return Path(env)
    from kagent.paths import var_dir

    return var_dir() / "cloud" / "cloud.db"


__all__ = ["CloudError", "CloudStore", "default_db_path"]
