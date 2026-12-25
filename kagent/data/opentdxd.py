"""本机 opentdxd 行情守护进程的生命周期与连接参数（数据层内部）。

opentdxd 是随仓库 vendor 的 C++17 行情服务（``vendor/opentdx``）。它负责
多上游端点调度、节流、失败冷却和（可选）语义缓存；Kagent 的 Python 协议
客户端通过它的 TDX Socket 兼容入口读取数据。

默认由应用 lifespan 以「有语义缓存、仅 Socket」的方式启动：

- ``--no-http``：不开放 HTTP/SSE 监听，保持本机版的最小暴露面；
- 实时/参考 TTL 默认 1 秒（可用环境变量覆盖），避免在 Kagent 自己的
  30s/120s/300s 缓存下面再藏一层更长的旧数据；
- 入库、区间扫描、历史回补仍走直连（见 ``gateway.BATCH_POOL_NAMES``），
  避免把几万到几十万条历史请求写进 DuckDB 语义状态库。

可用环境变量：

- ``KAGENT_OPENTDX_DAEMON=0``：禁用守护进程，全部退回 Python 直连；
- ``KAGENT_OPENTDXD_MODE=relay``：以 ``--forward-ephemeral`` 启动，只做
  多上游代理，不写语义状态库；
- ``KAGENT_OPENTDXD_HTTP=1``：开放 HTTP/SSE（动态端口，只绑回环）；
- ``KAGENT_OPENTDXD_STATE_DB`` / ``KAGENT_OPENTDXD_LOG``：覆盖运行文件位置。
"""

from __future__ import annotations

import atexit
import logging
import os
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from kagent.data._paths import bundle_dir, data_root

log = logging.getLogger("kagent.data.opentdxd")

HOST = "127.0.0.1"
_ENV_DAEMON = "KAGENT_OPENTDX_DAEMON"
_lock = threading.RLock()
_handle: "DaemonHandle | None" = None
_atexit_registered = False


@dataclass
class DaemonHandle:
    process: subprocess.Popen
    endpoint: tuple[str, int]
    http_port: int | None
    mode: str
    state_db: str
    log_path: str
    parquet_root: str

    @property
    def pid(self) -> int:
        return int(self.process.pid)

    def alive(self) -> bool:
        return self.process.poll() is None


def _disabled() -> bool:
    return os.environ.get(_ENV_DAEMON, "").strip().lower() in {"0", "false", "off", "no"}


def _mode() -> str:
    raw = os.environ.get("KAGENT_OPENTDXD_MODE", "semantic").strip().lower()
    return "relay" if raw in {"relay", "proxy", "ephemeral"} else "semantic"


def _http_enabled() -> bool:
    return os.environ.get("KAGENT_OPENTDXD_HTTP", "0").strip().lower() in {"1", "true", "yes", "on"}


def binary_path() -> Path | None:
    candidate = bundle_dir() / "vendor" / "opentdx" / "bin" / "tdx_server.exe"
    if candidate.is_file():
        return candidate
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def _tcp_ready(port: int, timeout_s: float = 0.25) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def _wait_ready(handle: DaemonHandle, timeout_s: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not handle.alive():
            return False
        if _tcp_ready(handle.endpoint[1]):
            if handle.http_port is None:
                return True
            try:
                with urlopen(f"http://{HOST}:{handle.http_port}/healthz", timeout=1.0) as resp:
                    if resp.status == 200:
                        return True
            except Exception:  # noqa: BLE001 - 启动期一直重试到超时
                log.debug("opentdxd HTTP 尚未就绪", exc_info=True)
        time.sleep(0.1)
    return False


def _tail(path: str, limit: int = 1200) -> str:
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return raw[-limit:]


def _base_dir() -> Path:
    root = data_root() / "cache" / "opentdxd"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve_paths() -> tuple[Path, Path, Path, Path]:
    from kagent.data import catalog as history

    warehouse = history.ensure_warehouse_root()
    state_db = Path(
        os.environ.get("KAGENT_OPENTDXD_STATE_DB", "")
        or (_base_dir() / "state.duckdb")
    ).expanduser()
    log_path = Path(
        os.environ.get("KAGENT_OPENTDXD_LOG", "")
        or (_base_dir() / "opentdxd.log")
    ).expanduser()
    state_db.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    return warehouse, state_db, log_path, _base_dir() / "feedback.jsonl"


def _build_command(
    binary: Path,
    warehouse: Path,
    state_db: Path,
    feedback_file: Path,
    socket_port: int,
    http_port: int | None,
    mode: str,
) -> list[str]:
    ttl_default = "1.0"
    args = [
        str(binary),
        "--host", HOST,
        "--socket-port", str(socket_port),
        "--parquet-root", str(warehouse),
        "--state-db", str(state_db),
        "--duckdb-dll", str(binary.parent / "duckdb.dll"),
        "--feedback-file", str(feedback_file),
        "--realtime-ttl-sec", os.environ.get("KAGENT_OPENTDXD_REALTIME_TTL", ttl_default),
        "--reference-ttl-sec", os.environ.get("KAGENT_OPENTDXD_REFERENCE_TTL", ttl_default),
        "--reference-long-ttl-sec", os.environ.get("KAGENT_OPENTDXD_REFERENCE_LONG_TTL", ttl_default),
        "--upstream-pool-size", os.environ.get("KAGENT_OPENTDXD_UPSTREAM_POOL_SIZE", "4"),
        "--upstream-min-interval-ms", os.environ.get("KAGENT_OPENTDXD_MIN_INTERVAL_MS", "100"),
        "--upstream-max-attempts", os.environ.get("KAGENT_OPENTDXD_MAX_ATTEMPTS", "2"),
        "--max-connections", os.environ.get("KAGENT_OPENTDXD_MAX_CONNECTIONS", "256"),
        "--duckdb-memory-limit", os.environ.get("KAGENT_OPENTDXD_MEMORY_LIMIT", "512MB"),
        "--quiet",
    ]
    if mode == "relay":
        args.append("--forward-ephemeral")
    if http_port is None:
        args.append("--no-http")
    else:
        args += ["--http-port", str(http_port)]
    return args


def ensure_started() -> DaemonHandle | None:
    """启动（或复用）本进程的 opentdxd；不可用时返回 None，由上层退回直连。"""
    global _handle, _atexit_registered
    with _lock:
        if _handle is not None and _handle.alive():
            return _handle
        if _handle is not None:
            log.warning("opentdxd 已退出，将尝试重启：pid=%s code=%s", _handle.pid, _handle.process.returncode)
            _handle = None
        if _disabled():
            return None
        binary = binary_path()
        if binary is None:
            log.warning("未找到 vendor/opentdx/bin/tdx_server.exe；继续使用 Python 直连")
            return None
        try:
            warehouse, state_db, log_path, feedback_file = _resolve_paths()
            socket_port = _free_port()
            http_port = _free_port() if _http_enabled() else None
            mode = _mode()
            args = _build_command(binary, warehouse, state_db, feedback_file, socket_port, http_port, mode)
            log_file = open(log_path, "ab", buffering=0)  # noqa: SIM115 - 交给子进程继承后关闭
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    cwd=str(binary.parent),
                    creationflags=flags,
                    close_fds=True,
                )
            finally:
                log_file.close()
            handle = DaemonHandle(
                process=proc,
                endpoint=(HOST, socket_port),
                http_port=http_port,
                mode=mode,
                state_db=str(state_db),
                log_path=str(log_path),
                parquet_root=str(warehouse),
            )
            if not _wait_ready(handle):
                code = proc.poll()
                if proc.poll() is None:
                    proc.kill()
                log.warning("opentdxd 启动失败（exit=%s）：%s", code, _tail(handle.log_path))
                return None
            _handle = handle
            if not _atexit_registered:
                atexit.register(stop)
                _atexit_registered = True
            log.info(
                "opentdxd 已启动 pid=%s mode=%s socket=%s http=%s parquet=%s state=%s",
                proc.pid, mode, socket_port, http_port or "off", warehouse, state_db,
            )
            return handle
        except Exception as exc:  # noqa: BLE001 - 守护进程失败不能炸主服务
            log.warning("opentdxd 启动异常，回退 Python 直连：%s: %s", type(exc).__name__, exc)
            return None


def active_endpoint() -> tuple[str, int] | None:
    """当前可用的本机 Socket 端点；未启动/已退出返回 None。"""
    with _lock:
        handle = _handle
        if handle is not None and handle.alive():
            return handle.endpoint
        return None


def active_http_base() -> str | None:
    with _lock:
        handle = _handle
        if handle is not None and handle.alive() and handle.http_port:
            return f"http://{HOST}:{handle.http_port}"
        return None


def stop(timeout_s: float = 8.0) -> None:
    """关闭本进程启动的 opentdxd（幂等）。"""
    global _handle
    with _lock:
        handle, _handle = _handle, None
    if handle is None:
        return
    proc = handle.process
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=timeout_s)
        except Exception:  # noqa: BLE001 - 超时后退强杀
            try:
                proc.kill()
                proc.wait(timeout=3.0)
            except Exception:  # noqa: BLE001 - 退强杀也失败时只能放弃
                log.debug("opentdxd 退强杀失败 pid=%s", handle.pid, exc_info=True)
    log.info("opentdxd 已停止 pid=%s", handle.pid)


def status() -> dict[str, Any]:
    with _lock:
        handle = _handle
        alive = bool(handle and handle.alive())
        return {
            "enabled": not _disabled(),
            "running": alive,
            "pid": handle.pid if alive and handle else None,
            "mode": handle.mode if handle else _mode(),
            "endpoint": f"{HOST}:{handle.endpoint[1]}" if alive and handle else None,
            "http": f"http://{HOST}:{handle.http_port}" if alive and handle and handle.http_port else None,
            "stateDb": handle.state_db if handle else None,
            "log": handle.log_path if handle else None,
        }


__all__ = [
    "DaemonHandle", "active_endpoint", "active_http_base", "binary_path",
    "ensure_started", "status", "stop",
]
