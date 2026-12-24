"""Windows 桌面客户端（两个发行版共用入口：``local`` / ``cloud``）。

两个版本都在进程内起本地 agent（FastAPI + 前端 bundle），个人 workspace 落
``%LOCALAPPDATA%/Kagent/data``；区别只在是否连接远端网关：

- **local（无后端）**：不读 ``--remote-url``、不生成机器码、不启动行情遥测；
  LLM 接口由用户在「更多 → 模型接入」自行配置（OpenAI 兼容）。行情历史走进程内
  tdxview ``DataService``（DuckDB 直接读随包 canonical Parquet），实时行情仍由
  同进程的 opentdx 会话池提供，不另起服务。
- **cloud（云端网关版）**：沿用当前分支的流程——远端地址必填，机器码 Bearer
  调 Sub2API，后端分配模型并管控 LLM；本地 ``/api/v2/llm/*`` 配置路由关闭；
  ``/cloud/v1/*`` 由本机透视桥映射到远端账户接口，行情遥测按旧流程上报。

版本解析见 :mod:`kagent.edition`（``--edition`` > ``KAGENT_EDITION`` > 打包目录名）。
启动时先确定 edition，再按对应流程准备会话；之后在临时端口起本地 agent + 前端，
WebView 加载 ``http://127.0.0.1:<port>/``（cloud 额外带 ``kagent_machine`` 参数）。

## 无边框与拖动

``frameless=True`` 会连 ``WS_THICKFRAME`` 一起去掉，窗口**不可拖动、不可缩放**。
拖动由前端 JS 算增量、调 ``kagent_drag`` → ``_move_window``（SetWindowPos）完成；
最大化用 pywebview 的 ``window.maximize()``。这些接口在远程页面上同样可用，
因为 ``js_api`` 注入在 WebView 里，与页面来自哪里无关。

窗口控制（最小化/最大化/还原/关闭）走 :class:`WindowApi`，前端通过
``window.pywebview.api.kagent_window(cmd)`` 调用。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import logging
import os
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

LOGGER = logging.getLogger("kagent.desktop")

APP_TITLE = "Kagent"
MIN_W, MIN_H = 1024, 640
DEFAULT_W, DEFAULT_H = 1480, 920
SINGLE_INSTANCE_MUTEX = r"Local\Kagent.Desktop.SingleInstance"
# 保持命名 Mutex 句柄存活到进程退出；释放由 Windows 在进程结束时完成。
_INSTANCE_MUTEX: list[int] = [0]

# Win32 样式位
GWL_STYLE = -16
WS_MAXIMIZEBOX = 0x00010000
WS_MINIMIZEBOX = 0x00020000
WS_THICKFRAME = 0x00040000
WS_CAPTION = 0x00C00000   # 只在判断时用：无边框窗口必须**没有**这一位

# SetWindowPos 标志
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_NOSENDCHANGING = 0x0400


# ---------------------------------------------------------------- 远程地址 / 机器码

REMOTE_URL_ENV = "KAGENT_REMOTE_URL"
REMOTE_URL_FILE = "remote_url.txt"
BACKEND_PORT_FILE = "backend_port.txt"


def normalize_remote_url(raw: str | None) -> str | None:
    """``example.com`` → ``https://example.com/``；只接受 http/https。"""
    url = str(raw or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def build_shell_url(base_url: str, machine_code: str) -> str:
    """拼出桌面壳加载的地址：带 ``kagent_machine`` 查询参数（保留已有参数）。"""
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["kagent_machine"] = machine_code
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path or "/", urlencode(query), parts.fragment)
    )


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
        LOGGER.warning("保存远程地址失败（下次请再用 --remote-url 指定）", exc_info=True)


def resolve_remote_url(argv: list[str] | None = None) -> tuple[str | None, str | None]:
    """返回 ``(url, 命令行给的原始值)``。优先级：--remote-url > 环境变量 > 文件。"""
    argv = list(argv or [])
    from_arg: str | None = None
    for i, item in enumerate(argv):
        if item == "--remote-url" and i + 1 < len(argv):
            from_arg = argv[i + 1]
        elif item.startswith("--remote-url="):
            from_arg = item.split("=", 1)[1]

    url = normalize_remote_url(from_arg or os.environ.get(REMOTE_URL_ENV) or _read_remote_url_file())
    return url, from_arg


# ---------------------------------------------------------------- 本地 agent 线程


def _free_port() -> int:
    """向系统要一个空闲端口（绑 0 再释放，避免与开发中的 8000 撞车）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _choose_backend_port() -> int:
    """选择本地后端端口：**首次随机、之后复用**。

    仅换用持久 WebView profile 还不够：localStorage 的键是 origin（含端口），
    每次启动随机端口 → 即使 profile 没丢，告警已读/折叠偏好也读不回来
    （2026-12-19 实测：重启后同一 A-20261218-01 又自动弹）。
    把首次选到的端口存到 app_root/backend_port.txt 并复用，origin 就稳定了。
    被占用时顺延 1–10 个端口并更新文件；全部冲突才回退随机端口。
    """
    raw = os.environ.get("KAGENT_DESKTOP_PORT", "").strip()
    if raw:
        try:
            port = int(raw)
            if 1024 <= port <= 65535 and _port_is_free(port):
                return port
        except ValueError:
            LOGGER.warning("KAGENT_DESKTOP_PORT 不是有效端口：%s", raw)

    from kagent.paths import app_root

    pf = app_root() / BACKEND_PORT_FILE
    saved: int | None = None
    try:
        saved = int(pf.read_text(encoding="utf-8").strip())
        if not (1024 <= saved <= 65535):
            saved = None
    except (OSError, ValueError):
        saved = None

    if saved is not None:
        for candidate in range(saved, min(saved + 11, 65536)):
            if _port_is_free(candidate):
                if candidate != saved:
                    try:
                        pf.write_text(str(candidate), encoding="utf-8")
                    except OSError:
                        pass
                return candidate

    port = _free_port()
    try:
        pf.write_text(str(port), encoding="utf-8")
    except OSError:
        LOGGER.warning("保存本地端口失败（下次 origin 可能变化）", exc_info=True)
    return port


def start_backend(
    port: int,
    ready: threading.Event,
    log_path: Path,
    *,
    edition: str = "local",
) -> threading.Thread:
    """在守护线程里启动本地 agent（完整 Kagent app，只绑 127.0.0.1）。

    ``edition=cloud`` 时给本地 app 装 ``/cloud/v1/*`` 透视桥，并关闭本地 LLM
    配置路由（LLM 由云端后端管控）；``local`` 时完全在本机运行，保留「模型接入」。
    """
    cloud = edition == "cloud"

    def run() -> None:
        try:
            from kagent.api.app import create_app
            from kagent.api.event_bus import EventBus
            from kagent.memory.store import InMemoryMemoryStore

            store = InMemoryMemoryStore()
            bus = EventBus()
            app = create_app(
                store,
                bus,
                serve_frontend=True,
                client_cloud=cloud,
                local_llm=not cloud,
            )

            import uvicorn

            config = uvicorn.Config(
                app, host="127.0.0.1", port=port, log_level="warning", access_log=False
            )
            server = uvicorn.Server(config)

            def _watch() -> None:
                deadline = time.time() + 90
                while time.time() < deadline:
                    try:
                        with urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/health", timeout=1
                        ) as r:
                            if r.status == 200:
                                ready.set()
                                return
                    except (urllib.error.URLError, OSError, ConnectionError):
                        time.sleep(0.15)
                ready.set()

            threading.Thread(target=_watch, name="kagent-health", daemon=True).start()
            server.run()
        except BaseException:  # noqa: BLE001 - 任何启动失败都要落到日志 + 窗口
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc())
            ready.set()

    t = threading.Thread(target=run, name="kagent-backend", daemon=True)
    t.start()
    return t


# ---------------------------------------------------------------- 窗口控制

# pywebview 的 Window 与 Win32 句柄放在**模块级**，不挂在 js_api 实例上：
# js_api 的属性会被 pywebview 递归遍历（见 WindowApi 的类注释），对象引用会死循环。
_WINDOW: list[Any] = [None]
_HWND: list[int | None] = [None]
# 关闭标记（同样不能挂在 js_api 上：threading.Event 也有 __dict__，会被递归进去）
_CLOSED = threading.Event()


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """窗口矩形 (left, top, right, bottom)，物理像素。"""
    r = ctypes.wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r)):
        raise ctypes.WinError()
    return r.left, r.top, r.right, r.bottom


def _device_scale() -> float:
    """当前窗口所在显示器的缩放比（125% → 1.25）。

    前端的坐标是 CSS 像素，``SetWindowPos`` 要的是物理像素；125% 缩放下
    直接拿 CSS 像素去移动窗口，拖动距离会只有手指的 4/5。
    """
    hwnd = _HWND[0]
    if hwnd:
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
            if dpi:
                return dpi / 96.0
        except (AttributeError, OSError):  # 老系统没有 GetDpiForWindow
            pass
    try:
        return ctypes.windll.user32.GetDpiForSystem() / 96.0
    except (AttributeError, OSError):
        return 1.0


def _move_window(dx: int, dy: int) -> None:
    """把**本窗口**按 (dx, dy) 物理像素平移。

    拖动实现里最关键的一步。自己量窗口位置再 SetWindowPos 的原因：

    - pywebview 自带的 ``window.move(x, y)`` 取的是页面内 ``clientX/clientY``，
      把它当**绝对屏幕坐标**用。可页面和窗口之间隔着标题栏（状态条），于是
      手指在标题栏上按下、只要指针一动，窗口左上角就会跳到指针处，
      再叠上每次 mousemove 一次 IPC —— 实测表现为"乱飞"，而不是跟随拖动；
    - 这里改成纯粹按**增量**平移，且每次都用 GetWindowRect 拿最新位置，
      不会累计误差，也不会因为 DPI 缩放错位（全部走物理像素）。

    标志位：``SWP_NOSIZE``（不改大小）| ``SWP_NOZORDER``（别动 z 序；传 NULL
    反而会把窗口打到最底层）| ``SWP_NOACTIVATE``（拖动不该抢焦点）|
    ``SWP_NOSENDCHANGING``（拖动中不触发 WM_WINDOWPOSCHANGING 的额外回调，减少卡顿）。
    """
    hwnd = _HWND[0]
    if not hwnd:
        return
    left, top, _, _ = _window_rect(hwnd)
    ctypes.windll.user32.SetWindowPos(
        hwnd, 0, left + int(dx), top + int(dy), 0, 0,
        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSENDCHANGING,
    )


def _is_maximized() -> bool:
    """窗口是否处于最大化（拿不到句柄时返回 False）。

    最大化时 Windows 的 GetWindowRect 返回的是"还原后的位置 + 屏幕边界"，
    直接按增量平移会先跳一下再进入还原态；所以拖动开始时先还原，
    并让前端按还原后的尺寸继续拖（见 :meth:`WindowApi.kagent_drag`）。
    """
    hwnd = _HWND[0]
    if hwnd:
        try:
            return bool(ctypes.windll.user32.IsZoomed(hwnd))
        except OSError:
            return False
    return False


def _patch_frameless_style(hwnd: int) -> dict:
    """给无边框窗口补回"可缩放/可最大化"样式位（不加标题栏）。

    ⚠️ 只在**硬退出已就绪**之后才调用：``SetWindowLongW`` 会触发
    ``WM_STYLECHANGED``，WinForms 在无边框窗口上处理这条消息时会卡住，之后
    窗口既不响应消息也关不掉（实测：``IsWindow`` 还在、``SendMessageTimeout``
    超时、WM_CLOSE 无反应）。为了"能拖拽缩放"把整个窗口拖死是不划算的，
    所以这个补丁默认**不启用**，见 ``KAGENT_FRAMELESS_RESIZE=1``。
    """
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    new = style | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
    user32.SetWindowLongW(hwnd, GWL_STYLE, new)
    return {
        "before": hex(style & 0xFFFFFFFF),
        "after": hex(new & 0xFFFFFFFF),
        "has_caption": bool(new & WS_CAPTION),
    }


class WindowApi:
    """暴露给前端的窗口控制 API（``window.pywebview.api.kagent_window(cmd)``）。

    ⚠️ **本对象不能持有任何对象引用**。pywebview 在注入 JS 桥接时会对
    ``js_api`` 做递归遍历（``webview/util.py`` 的 ``get_functions``：非 callable
    的属性都会递归进去生成子对象）。曾经这里存了 ``self.window = <Window>``，
    而 Window 又指回本对象 → **无限递归**：窗口能开出来，但桥接永远注入不完，
    ``pywebviewready`` 不触发，窗口不响应、也关不掉。

    所以窗口句柄、关闭标记全部放在**模块级**（``_WINDOW`` / ``_CLOSED``），
    本对象保持"空壳 + 方法"，方法返回的都是纯 dict / 标量。
    """

    # 给前端 --
    def kagent_window(self, cmd: str) -> dict:
        w = _WINDOW[0]
        if w is None:
            return {"ok": False, "error": "window not ready"}
        try:
            if cmd == "minimize":
                w.minimize()
            elif cmd == "maximize":
                w.maximize()
            elif cmd == "restore":
                w.restore()
            elif cmd == "toggle_maximize":
                # 用 hwnd 读最大化状态；拿不到时退化为「最大化 → 再点还原」
                state = _is_maximized()
                w.restore() if state else w.maximize()
            elif cmd == "close":
                w.destroy()
            elif cmd == "state":
                return {"ok": True, "maximized": _is_maximized()}
            else:
                return {"ok": False, "error": f"unknown cmd: {cmd}"}
            return {"ok": True, "maximized": _is_maximized()}
        except Exception as exc:  # noqa: BLE001 - 窗口调用失败不应拖垮 UI
            LOGGER.warning("window cmd %s failed: %s", cmd, exc)
            return {"ok": False, "error": str(exc)}

    def kagent_info(self) -> dict:
        """前端用来判断"我是不是在桌面客户端里"（决定显不显示自绘标题栏）。"""
        return {
            "desktop": True,
            "title": APP_TITLE,
            "version": _version(),
            "hwnd": _HWND[0],
        }

    def kagent_drag(self, dx: float, dy: float) -> dict:
        """拖动窗口：按**物理像素增量**平移（前端每次 mousemove 调一次）。

        参数是自上次调用以来指针的位移（CSS 像素），这里换算成物理像素。
        用增量而不是绝对坐标，是为了不受标题栏偏移、DPI 缩放、拖动起点的影响
        —— 窗口永远"跟着手指走相同的距离"。
        """
        if not _HWND[0]:
            return {"ok": False, "error": "window not ready"}
        try:
            scale = _device_scale()
            _move_window(round(dx * scale), round(dy * scale))
            return {"ok": True, "maximized": _is_maximized()}
        except Exception as exc:  # noqa: BLE001 - 拖动失败不该抛到前端
            LOGGER.warning("drag failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def kagent_drag_start(self) -> dict:
        """开始拖动前的准备：正在最大化就先还原（并报告尺寸，前端据此重算）。

        最大化状态下按物理像素拖拽会先触发还原再跳位，体验很糟；提前还原后
        让窗口左上角落在指针附近，拖动就从"当前手指位置"继续。
        ``size`` 返回**工作区物理像素里占的比例**，供前端决定是否重新量取。
        """
        if not _HWND[0]:
            return {"ok": False, "error": "window not ready"}
        try:
            was_max = _is_maximized()
            if was_max:
                _WINDOW[0].restore()
                time.sleep(0.05)  # 等 WinForms 处理完还原，位置才稳定
            left, top, right, bottom = _window_rect(_HWND[0])
            return {
                "ok": True,
                "was_maximized": was_max,
                "maximized": _is_maximized(),
                "rect": [left, top, right - left, bottom - top],
                "scale": _device_scale(),
            }
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("drag_start failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def kagent_probe(self) -> dict:
        """自检/排障用：把页面 DOM 的渲染状态回读一份。

        桌面版没有浏览器 DevTools（WebView2 的远程调试端口默认不开），
        出问题时只能靠日志。「窗口起来了但没有界面」和「窗口起来了但前端崩了」
        从外面看一模一样，这个接口把两者区分开：

        - ``app_mounted``：React 根节点下有没有渲染出内容（``.app3``）；
        - ``titlebar``：自绘窗口按钮是否已挂上（说明桥接注入成功）；
        - ``drag_hook``：顶栏是否装上了拖动监听（``__kagentDrag`` 标记，
          由前端 useWindowDrag 打上）；
        - ``text``：页面可见文本的开头一段，能看出是不是停在了错误页。
        """
        w = _WINDOW[0]
        if w is None:
            return {"ok": False, "error": "window not ready"}
        script = """(() => {
          const root = document.querySelector('.app3');
          const ctl = document.querySelector('.win-ctl');
          const bar = document.querySelector('.topline');
          const body = document.body ? (document.body.innerText || '').slice(0, 200) : '';
          const dbg = (bar && bar.__kagentDragDbg) || null;
          return JSON.stringify({
            url: location.href,
            ready: document.readyState,
            app_mounted: !!root,
            titlebar: !!ctl,
            drag_hook: !!(bar && bar.__kagentDrag),
            drag_dbg: dbg ? { downs: dbg.downs, moves: dbg.moves, sent: dbg.sent,
                              skipped: dbg.skipped } : null,
            dragging_class: document.body.className,
            buttons: ctl ? ctl.querySelectorAll('button').length : 0,
            text: body,
          });
        })()"""
        try:
            raw = w.evaluate_js(script)
            return {"ok": True, "dom": json.loads(raw) if isinstance(raw, str) else raw}
        except Exception as exc:  # noqa: BLE001 - 探针失败不该影响 UI
            return {"ok": False, "error": str(exc)}

    def kagent_selftest_drag(self, dx: float = 40, dy: float = 25) -> dict:
        """排障用：按增量移动窗口再移回来，回报实际位移是否与请求一致。

        用于区分两类"拖不动"：
        ① 前端没把增量送到 Python（这里能正常移动 → 问题在前端监听）；
        ② Python 侧平移本身坏了（这里位移不对 → 问题在 Win32 调用）。
        """
        hwnd = _HWND[0]
        if not hwnd:
            return {"ok": False, "error": "window not ready"}
        scale = _device_scale()
        try:
            x0, y0, _, _ = _window_rect(hwnd)
            _move_window(round(dx * scale), round(dy * scale))
            time.sleep(0.05)
            x1, y1, _, _ = _window_rect(hwnd)
            _move_window(round(-dx * scale), round(-dy * scale))
            time.sleep(0.05)
            x2, y2, _, _ = _window_rect(hwnd)
            return {
                "ok": True,
                "scale": scale,
                "requested_css": [dx, dy],
                "moved_px": [x1 - x0, y1 - y0],
                "expected_px": [round(dx * scale), round(dy * scale)],
                "restored_px": [x2 - x0, y2 - y0],
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}


def _find_hwnd(window: Any) -> int | None:
    """从 pywebview 的 window 对象里掏出 WinForms 窗体句柄。"""
    try:
        from webview.platforms import winforms

        # 优先用窗口自己持有的 native（BrowserView.BrowserForm），比遍历
        # Application.OpenForms 稳：后者在窗口尚未登记或多窗口时可能拿到别人。
        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is not None:
            return int(handle.ToInt64())
        app = winforms.WinForms.Application
        forms = app.OpenForms
        if forms.Count:
            return int(forms[0].Handle.ToInt64())
    except Exception:
        LOGGER.debug("hwnd lookup failed", exc_info=True)
    return None


def attach_window(window: Any) -> None:
    """登记窗口对象与句柄（供 WindowApi 使用）。

    **不改窗口样式**：``SetWindowLongW`` 触发的 ``WM_STYLECHANGED`` 会在无边框
    WinForms 窗口上卡死消息循环。想恢复"拖边缘改大小"可显式设
    ``KAGENT_FRAMELESS_RESIZE=1``（风险自负，见 :func:`_patch_frameless_style`）。
    """
    _WINDOW[0] = window
    _HWND[0] = _find_hwnd(window)
    if not _HWND[0]:
        LOGGER.warning("拿不到窗口句柄，最大化状态查询退化为不可用")
        return
    LOGGER.info("window attached hwnd=%s", _HWND[0])
    if os.getenv("KAGENT_FRAMELESS_RESIZE") == "1":
        try:
            LOGGER.info("frameless style patched: %s", _patch_frameless_style(_HWND[0]))
        except Exception as exc:  # noqa: BLE001 - 样式补丁失败只是不能缩放
            LOGGER.warning("frameless style patch failed: %s", exc)


def _install_force_quit(window: Any) -> None:
    """保证「关闭」一定能退出进程。

    踩到的坑：无边框 + WinForms + WebView2 下关窗后主线程并不总能干净收尾
    （实测窗口不响应、进程挂在后台、任务管理器里残留）。所以在 pywebview 的
    ``closed`` 事件里直接 ``os._exit(0)``——比等 ``webview.start()`` 返回可靠，
    也不会因为没有 join 守护线程而卡住。留一个无窗口的后台进程比硬退更糟。
    """

    def _on_closed() -> None:
        LOGGER.info("window closed, exiting")
        _CLOSED.set()
        os._exit(0)  # 后台线程全是 daemon，不需要收尾

    try:
        window.events.closed += _on_closed
    except Exception:
        LOGGER.warning("无法挂接 closed 事件，关闭兜底不可用", exc_info=True)


def _version() -> str:
    try:
        from kagent import __version__ as v  # type: ignore[attr-defined]

        return str(v)
    except Exception:  # noqa: BLE001
        return "0.1.0"


def _acquire_single_instance(name: str = SINGLE_INSTANCE_MUTEX) -> bool:
    """Windows 命名互斥体：已有实例时返回 False。

    没有它时双击两次会起两套本地后端 + 两套 APScheduler，共用同一个
    ``%LOCALAPPDATA%/Kagent/data``；实测两个 ``/health`` 都 200，存在并发写
    持仓/快照和重复 LLM 调用的风险。
    """
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateMutexW
        create.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
        create.restype = ctypes.wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
        handle = create(None, False, name)
        err = ctypes.get_last_error()
        if not handle:
            # 锁本身失败不应把用户挡在门外；记录后退化为旧行为。
            LOGGER.warning("CreateMutexW failed: %s", ctypes.WinError(err))
            return True
        if err == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _INSTANCE_MUTEX[0] = int(handle)
        return True
    except Exception:  # noqa: BLE001 - 单实例增强失败不阻断启动
        LOGGER.warning("single-instance check failed", exc_info=True)
        return True


def _activate_existing_window() -> bool:
    """把已有主窗口恢复到前台（二次启动时用）。"""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.wintypes.LPCWSTR]
        user32.FindWindowW.restype = ctypes.wintypes.HWND
        hwnd = user32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:  # noqa: BLE001
        LOGGER.warning("activate existing window failed", exc_info=True)
        return False


def _webview_storage_path() -> Path:
    """WebView2 的持久 profile 目录。

    旧实现没有传 ``storage_path`` 且 private_mode 默认 True：pywebview 每次
    启动新建 %TEMP%\\tmpXXXX 并在退出时清理；但本应用的关闭路径是
    ``os._exit(0)``，会跳过 atexit，于是每次启动都残留 3–30MB 的临时 profile，
    localStorage（告警已读/历史）也跨重启全丢。
    """
    from kagent.paths import app_root

    p = app_root() / "webview"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------- 入口


def _log_file() -> Path:
    from kagent.paths import app_root

    logs = app_root() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return logs / "desktop.log"


def _setup_logging(log_path: Path) -> None:
    handlers: list[logging.Handler] = []
    try:
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    except OSError:
        pass
    if sys.stderr is not None:  # 打包成 --windowed 时没有控制台
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers or [logging.NullHandler()],
    )


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    debug = "--debug" in argv or os.getenv("KAGENT_DESKTOP_DEBUG") == "1"
    log_path = _log_file()
    _setup_logging(log_path)
    from kagent.edition import CLOUD, resolve_edition

    try:
        edition = resolve_edition(argv)
    except ValueError as exc:
        LOGGER.error("无法确定发行版：%s", exc)
        return 2
    LOGGER.info(
        "Kagent desktop starting (edition=%s, frozen=%s, log=%s)",
        edition, getattr(sys, "frozen", False), log_path,
    )

    if not _acquire_single_instance():
        LOGGER.info("another Kagent instance is already running; activating existing window")
        if not _activate_existing_window():
            LOGGER.info("existing window not found yet (it may still be starting)")
        return 0

    try:
        import webview
    except ImportError:
        LOGGER.exception("pywebview 未安装；桌面模式需要 `pip install pywebview`")
        return 2

    remote = None
    machine_code = ""
    session = None
    if edition == CLOUD:
        remote, from_arg = resolve_remote_url(argv)
        if not remote:
            msg = (
                "未配置远程后端地址。\n\n"
                "第一次使用请带参数启动：\n"
                "  Kagent.exe --remote-url https://你的云端网关域名\n\n"
                "也可以设环境变量 KAGENT_REMOTE_URL。\n"
                "地址会被记住，下次直接双击即可。"
            )
            LOGGER.error("no remote url configured (KAGENT_REMOTE_URL / --remote-url)")
            try:
                ctypes.windll.user32.MessageBoxW(None, msg, APP_TITLE, 0x10)
            except Exception as exc:    # noqa: BLE001 - 弹窗失败仍保留日志
                from kagent.runtime import faults as _faults
                _faults.record('silent.desktop:715', exc, kind="degraded")
            return 3
        if from_arg:
            _save_remote_url(remote)

        # 云端版与本地版的 LLM 配置分开落盘：云版由后端强制指向远端，不覆盖本地版
        # 用户自己填的接口；本地版仍使用默认 settings/llm.json。
        if not os.environ.get("KAGENT_LLM_SETTINGS"):
            from kagent.paths import data_root

            os.environ["KAGENT_LLM_SETTINGS"] = str(data_root() / "settings" / "llm.cloud.json")

        from kagent.machine_code import ensure_machine_code

        machine_code = ensure_machine_code()
        try:
            from kagent.client_cloud import apply_session_llm_settings, begin_session

            session = begin_session(remote, machine_code)
            apply_session_llm_settings(session)
            LOGGER.info("sub2api direct session: %s (machine=%s)", remote, machine_code)
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("无法初始化 Sub2API 机器码会话 %s", remote)
            msg = (
                f"无法初始化 Sub2API 机器码会话：\n{remote}\n\n{exc}\n\n"
                "请检查网关地址和本机机器码。"
            )
            try:
                ctypes.windll.user32.MessageBoxW(None, msg, APP_TITLE, 0x10)
            except Exception as exc:  # noqa: BLE001 - 弹窗失败只记日志
                from kagent.runtime import faults as _faults
                _faults.record('silent.desktop:740', exc, kind="degraded")
            return 4
    else:
        ignored, _ = resolve_remote_url(argv)
        if ignored:
            LOGGER.warning("local edition ignores remote url: %s", ignored)

    port = _choose_backend_port()
    ready = threading.Event()
    start_backend(port, ready, log_path, edition=edition)
    # 本地 agent 启动 + 行情预热可能花一点时间；窗口先出来，加载态由前端负责
    ready.wait(timeout=90)
    if edition == CLOUD and session is not None:
        try:
            from kagent.market_telemetry import start_market_telemetry

            start_market_telemetry(session.gateway_url, session.machine_code, app_version=_version())
        except Exception:  # noqa: BLE001 - 监控/心跳不能阻塞桌面端启动
            LOGGER.exception("本地行情遥测启动失败")
        url = build_shell_url(f"http://127.0.0.1:{port}/", machine_code)
    else:
        url = f"http://127.0.0.1:{port}/"
    LOGGER.info(
        "desktop local agent → 127.0.0.1:%s (edition=%s%s)", port, edition,
        f", cloud={remote}, machine={machine_code}" if edition == CLOUD else "",
    )

    api = WindowApi()
    window = webview.create_window(
        APP_TITLE,
        url=url,
        width=DEFAULT_W,
        height=DEFAULT_H,
        min_size=(MIN_W, MIN_H),
        frameless=True,          # 无边框：没有系统标题栏/边框
        easy_drag=False,         # 关掉 pywebview 内置拖动（坐标算错，窗口会跳，见 useWindowDrag）
        background_color="#080b11",  # 与前端 --bg 一致，避免白闪
        js_api=api,
        text_select=False,
        zoomable=debug,
    )

    def _on_shown() -> None:
        # 等 WinForms 窗体真正创建后再拿 hwnd（过早拿不到 Handle）
        for _ in range(200):
            if _CLOSED.is_set():
                return
            if _find_hwnd(window):
                attach_window(window)
                return
            time.sleep(0.05)

    # 先挂关闭兜底：无论后面发生什么，"关窗"都必须能退出进程
    _install_force_quit(window)
    threading.Thread(target=_on_shown, name="kagent-hwnd", daemon=True).start()

    # 关闭即退出：本地 agent 线程全是 daemon，窗口关闭就不会留下孤儿进程
    # private_mode=False + 固定 storage_path：告警已读/历史等 localStorage
    # 跨重启保留；也不再每次启动在 %TEMP% 留下一份 WebView profile。
    webview.start(
        gui="edgechromium" if _has_edge() else None,
        debug=debug,
        private_mode=False,
        storage_path=str(_webview_storage_path()),
    )
    LOGGER.info("webview.start returned, exiting")
    os._exit(0)  # 不跑 atexit：pywebview 的窗口消息循环已经结束
    return 0


def _has_edge() -> bool:
    """Edge WebView2 Runtime 是否可用（决定是否强制 edgechromium 后端）。"""
    if os.name != "nt":
        return False
    try:
        import winreg

        key = (r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"
               r"\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            winreg.QueryValueEx(k, "pv")
        return True
    except OSError:
        return False


if __name__ == "__main__":
    sys.exit(main())
