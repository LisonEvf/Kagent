"""Windows 桌面客户端（无边框窗口）。

把 Kagent 打包成"双击就开"的桌面应用：后端在**进程内**（线程里的 uvicorn）跑，
前端产物由后端自己托管，外壳是 pywebview 的**无边框** WebView2 窗口——
没有系统标题栏和边框，标题栏由前端自绘（见 ``frontend/src/components/TitleBar.tsx``）。

## 为什么是进程内后端

早期形态是"两个进程 + 浏览器"，打包后会多出一堆问题：端口冲突、子进程在
PyInstaller 里 ``sys.executable`` 变成 exe 自己、关窗口后残留孤儿进程。
改成同进程后，窗口关了 = 进程退 = 后端停，没有僵尸；端口从固定的 8000
改成**临时端口**（系统分配），不会和已在跑的开发后端打架。

## 线程模型

- uvicorn 跑在守护线程里（独立事件循环）；
- 主线程必须留给 pywebview（WinForms 消息循环只能在主线程）；
- 前后端通过 HTTP 通信，与浏览器访问完全同构——UI 代码一行都不用改。

## 无边框的取舍

``frameless=True`` 会连 ``WS_THICKFRAME`` 一起去掉，窗口**不可拖动、不可缩放**。
所以这里做了两件事：

1. 由前端用 CSS ``-webkit-app-region: drag`` 提供拖动区（标题栏整条）；
2. 起窗后把 ``WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX`` 加回去——
   只加"能缩放/能最大化"的语义位、不加 ``WS_CAPTION``，所以仍然没有标题栏，
   但四边可以拖拽改大小、Aero Snap 也能用。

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

LOGGER = logging.getLogger("kagent.desktop")

APP_TITLE = "Kagent"
MIN_W, MIN_H = 1024, 640
DEFAULT_W, DEFAULT_H = 1480, 920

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


# ---------------------------------------------------------------- 后端线程


def _free_port() -> int:
    """向系统要一个空闲端口（绑 0 再释放，避免与开发中的 8000 撞车）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def start_backend(port: int, ready: threading.Event, log_path: Path) -> threading.Thread:
    """在守护线程里启动 uvicorn（与 ``run_backend.py`` 同装配，额外托管前端）。"""

    def run() -> None:
        try:
            from kagent.api.app import create_app
            from kagent.api.event_bus import EventBus
            from kagent.memory.store import InMemoryMemoryStore

            store = InMemoryMemoryStore()
            bus = EventBus()
            app = create_app(store, bus, serve_frontend=True)

            import uvicorn

            config = uvicorn.Config(
                app, host="127.0.0.1", port=port, log_level="warning", access_log=False
            )
            server = uvicorn.Server(config)

            def _watch() -> None:
                # 轮询 /health：就绪即放行主线程建窗（比猜固定 sleep 可靠）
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
                ready.set()  # 超时也放行：窗口里会显示错误而不是永远白屏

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
    LOGGER.info("Kagent desktop starting (frozen=%s, log=%s)", getattr(sys, "frozen", False),
                log_path)

    try:
        import webview
    except ImportError:
        LOGGER.exception("pywebview 未安装；桌面模式需要 `pip install pywebview`")
        return 2

    port = _free_port()
    ready = threading.Event()
    start_backend(port, ready, log_path)
    # 预热行情 + 建窗并行：窗口先出来（显示加载态），数据到了前端自己轮询
    ready.wait(timeout=90)
    url = f"http://127.0.0.1:{port}/"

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

    # 关闭即退出：守护线程（后端）会随主线程结束而终止
    webview.start(gui="edgechromium" if _has_edge() else None, debug=debug)
    LOGGER.info("webview.start returned, exiting")
    os._exit(0)  # 不跑 atexit：后端线程里的 APScheduler 会卡住进程退出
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
