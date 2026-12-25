"""Electron 桌面的 Python 后端子进程。

Electron main 负责窗口、安全边界和生命周期；本模块是一个**独立的 Python
子进程**，只通过 stdin/stdout 的 JSON Lines 通信：

    Electron main ── JSON-RPC line ──> kagent.desktop
                        <── JSON-RPC line ──

后端进程内仍然是原来的 FastAPI app，但不再启动 uvicorn / 监听端口：
``BridgeHost`` 在后台事件循环里进入 app lifespan，并用 httpx 的 ASGITransport
在同进程内调用旧路由。这样迁移期所有既有 ``/api/v2/*`` 端点无需重写，同时桌面
生产运行不占任何 TCP 端口。

stdin/stdout 协议：
- 请求/响应直接复用 JSON-RPC 2.0 信封（id 原样回传）；
- 进程就绪后先输出一条 ``{"type":"ready", ...}``（不是 JSON-RPC）；
- 致命启动错误输出 ``{"type":"fatal", "message": ..., "exitCode": ...}``；
- stdout 只留协议，``sys.stdout`` 在入口处重定向到 stderr，避免依赖库打印破坏分帧。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

LOGGER = logging.getLogger("kagent.desktop")

APP_TITLE = "Kagent"
REMOTE_URL_ENV = "KAGENT_REMOTE_URL"
REMOTE_URL_FILE = "remote_url.txt"
PROTOCOL_VERSION = 1


class DesktopStartError(RuntimeError):
    """启动失败：同时携带 Electron 侧应展示给用户的 exitCode。"""

    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = int(exit_code)


# ---------------------------------------------------------------- 远端地址（cloud）


def normalize_remote_url(raw: str | None) -> str | None:
    """``example.com`` → ``https://example.com/``；只接受 http/https。"""
    text = str(raw or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def build_shell_url(base_url: str, machine_code: str) -> str:
    """兼容旧调用方/测试：把机器码编进本地页面 URL query。"""
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["kagent_machine"] = machine_code
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _remote_url_file() -> Path:
    from kagent.paths import app_root

    return app_root() / REMOTE_URL_FILE


def _read_remote_url_file() -> str | None:
    try:
        return _remote_url_file().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _save_remote_url(url: str) -> None:
    try:
        _remote_url_file().write_text(url + "\n", encoding="utf-8")
    except OSError:
        LOGGER.warning("保存远程地址失败", exc_info=True)


def resolve_remote_url(argv: list[str] | None = None) -> tuple[str | None, str | None]:
    """返回 ``(url, 命令行给的原始值)``；优先级 CLI > 环境变量 > 文件。"""
    args = list(argv or [])
    from_arg: str | None = None
    for i, item in enumerate(args):
        if item == "--remote-url" and i + 1 < len(args):
            from_arg = args[i + 1]
        elif item.startswith("--remote-url="):
            from_arg = item.split("=", 1)[1]
    raw = from_arg or os.environ.get(REMOTE_URL_ENV) or _read_remote_url_file()
    return normalize_remote_url(raw), from_arg


# ---------------------------------------------------------------- app 装配


def create_desktop_app(edition: str, remote_url: str | None) -> tuple[Any, str | None]:
    """创建桌面后端使用的 FastAPI app；返回 ``(app, machine_code)``。

    cloud edition 在创建 app 之前建立机器码会话并把 LLM 出口指向 Sub2API；
    本地版不碰机器码、不访问远端。
    """
    from kagent.edition import CLOUD

    cloud = edition == CLOUD
    machine_code: str | None = None
    if cloud:
        if not remote_url:
            raise DesktopStartError(
                "未配置远程后端地址。\n\n"
                "第一次使用请带参数启动：\n"
                "  Kagent-cloud.exe --remote-url https://你的云端网关域名\n\n"
                "也可以设环境变量 KAGENT_REMOTE_URL。",
                3,
            )
        # 云端版的机器码 LLM 配置单独落盘，避免覆盖本地版用户保存的接口。
        if not os.environ.get("KAGENT_LLM_SETTINGS"):
            from kagent.paths import data_root

            os.environ["KAGENT_LLM_SETTINGS"] = str(data_root() / "settings" / "llm.cloud.json")

        from kagent.client_cloud import apply_session_llm_settings, begin_session
        from kagent.machine_code import ensure_machine_code

        machine_code = ensure_machine_code()
        session = begin_session(remote_url, machine_code)
        apply_session_llm_settings(session)

    # 延迟 import：测试可以替换 create_app，且本地/云端配置在 import 前就位。
    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    app = create_app(
        InMemoryMemoryStore(),
        EventBus(),
        serve_frontend=False,
        client_cloud=cloud,
        local_llm=not cloud,
    )
    return app, machine_code


# ---------------------------------------------------------------- stdio bridge


def _json_line(payload: Any) -> str:
    return json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=str
    ) + "\n"


class StdioBridge:
    """把 BridgeHost 的 JSON-RPC 入口接到 stdin/stdout 行协议。"""

    def __init__(self, host: Any, output: Any, *, max_workers: int = 8) -> None:
        self.host = host
        self.output = output
        self._write_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="kagent-rpc")
        self._closed = False

    def emit(self, payload: Any) -> None:
        if self._closed:
            return
        try:
            line = _json_line(payload)
        except (TypeError, ValueError) as exc:
            LOGGER.exception("stdout 消息无法序列化")
            line = _json_line({
                "jsonrpc": "2.0",
                "id": payload.get("id") if isinstance(payload, dict) else None,
                "error": {
                    "code": -32603,
                    "message": f"响应序列化失败：{exc}",
                    "data": {"code": "serialization_failed", "retryable": False},
                },
            })
        with self._write_lock:
            self.output.write(line)
            self.output.flush()

    def error(self, req_id: Any, code: int, message: str) -> None:
        self.emit({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})

    def _handle(self, request: Any) -> None:
        try:
            response = self.host.rpc(request)
        except Exception as exc:  # noqa: BLE001 - 一行请求失败不能终止后端
            LOGGER.exception("bridge rpc 处理失败")
            response = {
                "jsonrpc": "2.0",
                "id": request.get("id") if isinstance(request, dict) else None,
                "error": {
                    "code": -32603,
                    "message": f"内部错误：{type(exc).__name__}: {exc}",
                    "data": {"code": "internal_error", "retryable": False},
                },
            }
        self.emit(response)

    def serve(self, stdin: Any) -> None:
        for raw in stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except ValueError:
                self.error(None, -32700, "JSON 解析失败")
                continue
            if not isinstance(request, dict):
                self.error(None, -32600, "JSON-RPC 请求必须是对象")
                continue
            self._pool.submit(self._handle, request)
        # EOF：主进程准备退出，等在途的响应写完（Electron 侧有超时后强杀兜底）。
        self._pool.shutdown(wait=True, cancel_futures=False)
        self._closed = True


def _emit_control(output: Any, payload: dict[str, Any]) -> None:
    output.write(_json_line(payload))
    output.flush()


def _configure_logging() -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            stream=sys.stderr,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )


def run_backend(argv: list[str] | None = None) -> int:
    """stdin/stdout JSON-RPC 后端主循环（供 Electron 子进程与测试调用）。"""
    args = list(sys.argv[1:] if argv is None else argv)
    protocol_out = sys.stdout
    try:
        protocol_out.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    # stdout 从此刻起只属于协议；所有 print/第三方输出汇总到 stderr。
    sys.stdout = sys.stderr
    _configure_logging()

    from kagent.edition import CLOUD, resolve_edition

    try:
        edition = resolve_edition(args)
    except ValueError as exc:
        _emit_control(protocol_out, {"type": "fatal", "message": str(exc), "exitCode": 2})
        return 2

    remote_url: str | None = None
    if edition == CLOUD:
        remote_url, from_arg = resolve_remote_url(args)
        if not remote_url:
            _emit_control(protocol_out, {
                "type": "fatal",
                "message": (
                    "未配置远程后端地址。第一次使用请带 --remote-url https://你的云端网关域名，"
                    "或设置环境变量 KAGENT_REMOTE_URL。"
                ),
                "exitCode": 3,
            })
            return 3
        if from_arg:
            _save_remote_url(remote_url)

    try:
        app, machine_code = create_desktop_app(edition, remote_url)
        from kagent.bridge_host import BridgeHost

        host = BridgeHost(app, start_runtime=True)
        # 首次/冻结态 lifespan 会做预热、调度器追赶和复盘补算，可能等待 LLM 或
        # 数据预热几十秒；30s 默认值在真 exe 上出现过 "bridge 启动超时"。
        host.start(timeout=180.0)
    except DesktopStartError as exc:
        _emit_control(protocol_out, {"type": "fatal", "message": str(exc), "exitCode": exc.exit_code})
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("桌面后端启动失败")
        _emit_control(protocol_out, {
            "type": "fatal",
            "message": f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}",
            "exitCode": 2,
        })
        return 2

    try:
        from kagent import __version__ as version
    except Exception:  # noqa: BLE001
        version = "0.0.0"

    bridge = StdioBridge(host, protocol_out)
    _emit_control(protocol_out, {
        "type": "ready",
        "protocolVersion": PROTOCOL_VERSION,
        "edition": edition,
        "machine_code": machine_code,
        "version": str(version),
        "pid": os.getpid(),
    })
    LOGGER.info("desktop backend ready edition=%s pid=%s", edition, os.getpid())

    try:
        bridge.serve(sys.stdin)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            host.close()
        except Exception:  # noqa: BLE001
            LOGGER.exception("关闭 bridge host 失败")
    return 0


def main() -> int:
    return run_backend(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
