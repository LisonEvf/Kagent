"""桌面打包相关的基础设施测试：数据根目录、静态托管、注册表模块清单。

这些用例保护的是「打包后才会炸、源码态看不出来」的那几处假设：

- 冻结后 ``__file__``/相对路径不再指向仓库 → 只能走 ``kagent.paths``；
- 前端产物必须由后端自己发出去（桌面版只有一个端口）；
- 注册表里按字符串加载的模块必须能被打包工具看见。
"""

from __future__ import annotations

import sys

import pytest
from fastapi.testclient import TestClient

from kagent import paths
from kagent.agents import registry
from kagent.api import app as app_module

# ---------------------------------------------------------------- paths


def test_data_root_honors_env_override(tmp_path, monkeypatch):
    """``KAGENT_DATA_ROOT``（及桌面分支的别名 ``KAGENT_DATA_DIR``）优先。

    ⚠️ 侧枝原版调的是 ``paths.data_dir()``；合并进 main 后统一到
    ``paths.data_root()`` —— main 已有 ``data_root/intraday_dir/kline_dir/...``
    一整套数仓解析，双入口会让「哪个才是权威」再次变模糊。
    """
    override = tmp_path / "portable"
    monkeypatch.setenv("KAGENT_DATA_ROOT", str(override))
    assert paths.data_root() == override
    monkeypatch.delenv("KAGENT_DATA_ROOT")
    monkeypatch.setenv("KAGENT_DATA_DIR", str(override))
    assert paths.data_root() == override, "桌面分支的别名 KAGENT_DATA_DIR 也必须认"


def test_data_root_frozen_points_to_localappdata(tmp_path, monkeypatch):
    """冻结态：可写数据必须落在 ``%LOCALAPPDATA%/Kagent``，不能写进 exe 目录。"""
    for k in ("KAGENT_DATA_ROOT", "KAGENT_DATA_DIR", "OPENTDX_DATA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert paths.data_root() == tmp_path / "Kagent" / "data"
    assert paths.var_dir() == tmp_path / "Kagent" / "var"


def test_data_root_source_mode_is_repo_data(monkeypatch):
    for k in ("KAGENT_DATA_ROOT", "KAGENT_DATA_DIR", "OPENTDX_DATA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert paths.data_root() == paths.REPO_ROOT / "data"
    assert paths.data_root().name == "data"


def test_bundle_dir_uses_meipass(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.bundle_dir() == tmp_path


@pytest.mark.parametrize(
    "module_name",
    [
        "kagent.live.archive",
        "kagent.live.memory_mirror",
        "kagent.strategy.ledger",
    ],
)
def test_relative_paths_are_anchored_to_data_dir(module_name, monkeypatch, tmp_path):
    """这几个模块的落盘路径必须是**绝对路径**，且落在 data/ 下。

    原本用 ``Path("data/...")``（相对 CWD），冻结后 CWD 变成任意目录，
    数据就散落到各处。改用 ``kagent.paths.data_root()`` 后恒为绝对路径。
    """
    import importlib

    for k in ("KAGENT_DATA_ROOT", "KAGENT_DATA_DIR", "OPENTDX_DATA"):
        monkeypatch.delenv(k, raising=False)
    mod = importlib.import_module(module_name)
    importlib.reload(mod)
    try:
        attr = "DIR" if module_name.endswith("archive") else (
            "LEDGER_PATH" if module_name.endswith("ledger") else "HISTORY_PATH")
        value = getattr(mod, attr)
        assert value.is_absolute(), f"{module_name}.{attr} 仍是相对路径：{value}"
        assert "data" in value.parts or "var" in value.parts, (
            f"{module_name}.{attr} 不在 data/ 或 var/ 下：{value}")
    finally:
        importlib.reload(mod)


def test_data_root_is_absolute_even_from_relative_override(monkeypatch, tmp_path):
    """``KAGENT_DATA_ROOT=data`` 这种相对值不能把「随 CWD 漂移」的问题带回来。

    注意：``kagent.paths`` 目前对相对值只是 ``Path(x).expanduser()``，
    **没有** 强制 resolve。所以这里断言的是「调用方拿到的路径稳定」这个契约：
    源码态下 ``data_root()`` 是绝对路径。相对覆盖值的绝对化属于 P4 卫生项，
    不在这里假装已经做了。
    """
    monkeypatch.chdir(tmp_path)
    for k in ("KAGENT_DATA_ROOT", "KAGENT_DATA_DIR", "OPENTDX_DATA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert paths.data_root().is_absolute()


# ---------------------------------------------------------------- 静态托管


def _make_app(serve: bool):
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    return app_module.create_app(InMemoryMemoryStore(), EventBus(), serve_frontend=serve)


@pytest.fixture()
def web_dist(tmp_path, monkeypatch):
    dist = tmp_path / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=root>SPA</div>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "favicon.ico").write_bytes(b"\x00\x01")
    monkeypatch.setenv("KAGENT_WEB_DIST", str(dist))
    return dist


def test_frontend_dist_prefers_env(web_dist):
    assert app_module.frontend_dist() == web_dist


def test_frontend_dist_none_when_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_WEB_DIST", str(tmp_path / "nope"))
    monkeypatch.setattr(app_module, "bundle_dir", lambda: tmp_path / "empty")
    assert app_module.frontend_dist() is None


def test_spa_served_and_api_not_swallowed(web_dist):
    with TestClient(_make_app(serve=True)) as client:
        # 首页 + 任意前端路由都回 index.html
        for path in ("/", "/index.html", "/history/2026-12-07"):
            r = client.get(path)
            assert r.status_code == 200
            assert "SPA" in r.text

        # 真实静态文件
        r = client.get("/assets/app.js")
        assert r.status_code == 200
        assert "console.log" in r.text
        assert client.get("/favicon.ico").status_code == 200

        # API 前缀不被 SPA 回退吃掉：仍是 JSON 404，而不是 HTML
        r = client.get("/api/v2/definitely-not-a-route")
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/json")

        # 后端自身端点照常
        assert client.get("/health").status_code == 200
        assert client.get("/openapi.json").status_code == 200


def test_frontend_not_served_when_disabled(web_dist):
    with TestClient(_make_app(serve=False)) as client:
        assert client.get("/").status_code == 404


def test_path_traversal_does_not_escape(web_dist, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")
    with TestClient(_make_app(serve=True)) as client:
        r = client.get("/..%2f..%2fsecret.txt")
        assert "TOP-SECRET" not in r.text


# ---------------------------------------------------------------- 打包可见性


def test_registry_modules_cover_all_specs():
    mods = registry.modules()
    expected = {m for m, _ in (*registry._SPECS.values(), *registry._UTIL_SPECS.values())}
    assert set(mods) == expected
    assert len(mods) == len(set(mods))  # 去重


def test_registry_modules_are_importable():
    import importlib

    for mod in registry.modules():
        importlib.import_module(mod)


def test_registry_selfcheck_clean():
    assert registry.AgentRegistry().selfcheck() == []


def test_desktop_window_api_contract():
    """WindowApi 是前后端约定的边界：命令名与返回结构不能悄悄改。"""
    from kagent.desktop import WindowApi

    api = WindowApi()
    # 窗口还没建：所有命令都必须"失败但返回结构化结果"，不能抛
    r = api.kagent_window("minimize")
    assert r == {"ok": False, "error": "window not ready"}
    info = api.kagent_info()
    assert info["desktop"] is True
    assert "version" in info


def test_desktop_window_api_rejects_unknown_cmd():
    from kagent import desktop

    api = desktop.WindowApi()
    desktop._WINDOW[0] = object()  # 非 None 即可进入分发
    try:
        r = api.kagent_window("explode")
    finally:
        desktop._WINDOW[0] = None
    assert r["ok"] is False and "unknown cmd" in r["error"]


def test_js_api_object_holds_no_object_refs():
    """pywebview 会递归遍历 js_api 的属性来生成 JS 桥接。

    如果实例上挂了 Window / Event 之类的对象引用，就会**无限递归**（实测：
    窗口能开、但桥接注入不完，窗口不响应也关不掉）。这里把这条约束钉死。
    """
    from kagent.desktop import WindowApi

    assert vars(WindowApi()) == {}, "WindowApi 必须是空壳：状态一律放模块级"


def test_drag_api_reports_not_ready_without_window():
    from kagent import desktop

    api = desktop.WindowApi()
    desktop._WINDOW[0] = None
    desktop._HWND[0] = None
    assert api.kagent_drag(10, 10) == {"ok": False, "error": "window not ready"}
    assert api.kagent_drag_start() == {"ok": False, "error": "window not ready"}
    assert api.kagent_selftest_drag() == {"ok": False, "error": "window not ready"}


def test_move_window_accumulates_physical_offset(monkeypatch):
    """拖动必须按**增量**平移，而不是"把窗口放到指针处"。

    这是修掉"拖一半卡住"的关键：pywebview 的两种内置拖动都按绝对坐标/减掉
    元素内偏移来算，只有增量能让窗口跟手。这里用假的 GetWindowRect/SetWindowPos
    验证「每次调用都在当前位置上加 dx/dy，且不动 z 序/大小/焦点」。
    """
    import ctypes

    from kagent import desktop

    pos = {"left": 100, "top": 200}
    calls: list[tuple] = []

    def fake_rect(hwnd):
        return pos["left"], pos["top"], pos["left"] + 800, pos["top"] + 600

    def fake_set_window_pos(hwnd, after, x, y, w, h, flags):
        pos["left"] = x
        pos["top"] = y
        calls.append((x, y, w, h, flags))

    monkeypatch.setattr(desktop, "_window_rect", fake_rect)
    monkeypatch.setattr(ctypes.windll.user32, "SetWindowPos", fake_set_window_pos)
    desktop._HWND[0] = 12345
    try:
        desktop._move_window(30, -15)
        desktop._move_window(5, 5)
    finally:
        desktop._HWND[0] = None

    assert (pos["left"], pos["top"]) == (135, 190)
    for _x, _y, w, h, flags in calls:
        assert (w, h) == (0, 0), "不能改窗口大小"
        assert flags & desktop.SWP_NOZORDER, "不能动 z 序（传 NULL 会把窗口打到最底层）"
        assert flags & desktop.SWP_NOACTIVATE, "拖动不该抢焦点"


def test_drag_start_reports_scale(monkeypatch):
    """拖动坐标换算依赖窗口真实 DPI：125% 缩放时返回 1.25。"""
    import ctypes

    from kagent import desktop

    monkeypatch.setattr(ctypes.windll.user32, "GetDpiForWindow", lambda hwnd: 120)
    desktop._HWND[0] = 1
    try:
        assert desktop._device_scale() == 1.25
    finally:
        desktop._HWND[0] = None


def test_frozen_default_paths_are_not_cwd_relative(tmp_path, monkeypatch):
    """冻结态的默认落盘路径必须跟着 data_root() 走，不能相对 CWD。

    2026-12-18 打包实测：从仓库根目录启动 exe 时，校准样本写进了仓库的
    ``data/calibration.json``（mtime 跟着 exe 启动变），而不是
    ``%LOCALAPPDATA%/Kagent/data`` —— 换成桌面快捷方式启动就会写到
    安装目录或别处。这三个默认值是桌面化时漏掉的。
    """
    import importlib
    from pathlib import Path

    from kagent.config import Settings
    from kagent.data import calendar as cal
    from kagent.memory import history as mh

    with monkeypatch.context() as m:
        for k in ("KAGENT_DATA_ROOT", "KAGENT_DATA_DIR", "OPENTDX_DATA", "CALIBRATION_STORE_PATH"):
            m.delenv(k, raising=False)
        m.setenv("LOCALAPPDATA", str(tmp_path))
        m.setattr(sys, "frozen", True, raising=False)

        # 每次构造 Settings 都按当时的 data_root() 解析（default_factory）
        s = Settings(_env_file=None)
        assert Path(s.calibration_store_path) == tmp_path / "Kagent" / "data" / "calibration.json"

        importlib.reload(cal)
        importlib.reload(mh)
        assert Path(cal.CALENDAR_FILE) == tmp_path / "Kagent" / "data" / "market_calendar.txt"
        assert mh.JUDGEMENT_PATH == (
            tmp_path / "Kagent" / "data" / "memory" / "judgement_history.jsonl"
        )

    # 退出冻结态上下文后把模块级常量 reload 回源码态，别污染后面的用例
    importlib.reload(cal)
    importlib.reload(mh)
    assert Path(cal.CALENDAR_FILE).is_absolute()
    assert mh.JUDGEMENT_PATH.is_absolute()


def test_no_data_paths_derived_from_dunder_file():
    """模块里不能再有 ``Path(__file__)... / "data"`` 的常量。

    冻结后 ``__file__`` 是 ``_internal/kagent/xxx.py``，parents[2] 就是
    ``_internal`` —— 写进去的 holdings / watchlist / llm.json / cache 在升级
    换 exe 时全丢（2026-12-18 打包实测：首启就往 ``_internal/data`` 写了 10MB）。
    统一走 :func:`kagent.paths.data_root`（冻结态 → %LOCALAPPDATA%/Kagent/data）。
    """
    from pathlib import Path

    root = Path(paths.REPO_ROOT) / "kagent"
    offenders = []
    for p in root.rglob("*.py"):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if "__file__" in line and "data" in line and "data_root" not in line:
                offenders.append(f"{p.relative_to(root)}:{i}: {line.strip()}")
    assert not offenders, "仍有 __file__ 推导的数据路径（冻结后会写进安装目录）：\n" + "\n".join(
        offenders
    )


def test_packaged_runtime_deps_are_not_excluded():
    """分时/区间通道/量能结构的运行期依赖不能进打包黑名单。

    2026-12-19 发布前遍历：kagent.spec 把 numpy/pandas/pyarrow 当可选库排除，
    源码 pytest 全绿，真 exe 却让区间扫描/分钟复盘/量能结构/多日推演全部
    ModuleNotFoundError。这里把「包里需要」和「excludes 不排」钉死。
    """
    import ast
    import tomllib

    root = paths.REPO_ROOT
    required = {"numpy", "pandas", "pyarrow", "duckdb"}
    spec_tree = ast.parse((root / "kagent.spec").read_text(encoding="utf-8"))
    optional_libs: list[str] = []
    for node in spec_tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_OPTIONAL_LIBS" for t in node.targets
        ):
            optional_libs = list(ast.literal_eval(node.value))
            break
    assert not (required & set(optional_libs)), (
        f"运行期依赖被 kagent.spec 排除了：{sorted(required & set(optional_libs))}"
    )

    meta = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    deps = [d.lower() for d in meta["project"]["dependencies"]]
    for lib in required:
        assert any(d.startswith(lib) for d in deps), f"pyproject 未声明运行期依赖 {lib}"


def test_packaging_ships_tdxview_database_and_two_edition_names():
    """两个版本共用 tdxview：DuckDB、schema、canonical Parquet 与版本名都要进 spec。"""
    text = (paths.REPO_ROOT / "kagent.spec").read_text(encoding="utf-8")
    assert 'collect_all("duckdb")' in text
    assert '"schema"' in text
    assert '"data/warehouse/2026_12_parquet"' in text
    assert 'APP_NAME = f"Kagent-{EDITION}"' in text
    build = (paths.REPO_ROOT / "scripts" / "build_win.ps1").read_text(encoding="utf-8")
    assert "ValidateSet('local', 'cloud')" in build
    assert "KAGENT_BUILD_EDITION" in build
    # PyInstaller 的 EXE 名跟 APP_NAME 一致；脚本不能再检查旧的 Kagent.exe。
    assert 'Join-Path $DistOut "Kagent-$Edition.exe"' in build
    # 4.5GB+ 的分发包不能用 Windows PowerShell 5.1 的 Compress-Archive；用 bsdtar。
    assert "tar.exe -a -c --options zip:compression=store" in build


def test_windows_version_resource_matches_package_version():
    """exe 的 FileVersion/ProductVersion 必须跟 kagent.__version__ 同源不漂移。"""
    from kagent import __version__ as version

    text = (paths.REPO_ROOT / "assets" / "kagent_version_info.txt").read_text(encoding="utf-8")
    assert f"StringStruct('FileVersion', '{version}')" in text
    assert f"StringStruct('ProductVersion', '{version}')" in text
    parts = tuple(int(x) for x in version.split(".")) + (0, 0)
    assert f"filevers=({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]})" in text


def test_webview_storage_path_is_persistent_under_app_root(tmp_path, monkeypatch):
    """WebView profile 必须固定落盘；旧实现用 private tmp profile + os._exit 泄漏。"""
    import sys

    from kagent import desktop

    with monkeypatch.context() as m:
        m.setenv("LOCALAPPDATA", str(tmp_path))
        m.setattr(sys, "frozen", True, raising=False)
        p = desktop._webview_storage_path()
    assert p == tmp_path / "Kagent" / "webview"
    assert p.is_dir()


def test_backend_port_is_reused_for_stable_origin(tmp_path, monkeypatch):
    """localStorage 以 origin（含端口）隔离：首启端口要落盘，下次复用。"""
    import sys

    from kagent import desktop

    with monkeypatch.context() as m:
        m.setenv("LOCALAPPDATA", str(tmp_path))
        m.delenv("KAGENT_DESKTOP_PORT", raising=False)
        m.setattr(sys, "frozen", True, raising=False)
        root = tmp_path / "Kagent"
        root.mkdir()
        (root / desktop.BACKEND_PORT_FILE).write_text("54321", encoding="utf-8")
        m.setattr(desktop, "_port_is_free", lambda p: p == 54321)
        assert desktop._choose_backend_port() == 54321
        assert (root / desktop.BACKEND_PORT_FILE).read_text(encoding="utf-8") == "54321"
        # 被占用时顺延，并更新端口文件，下次继续复用新端口。
        m.setattr(desktop, "_port_is_free", lambda p: p == 54322)
        assert desktop._choose_backend_port() == 54322
        assert (root / desktop.BACKEND_PORT_FILE).read_text(encoding="utf-8") == "54322"


def test_single_instance_mutex_rejects_second_instance():
    """同一命名互斥体第二次 GetLastError=ERROR_ALREADY_EXISTS → 拒绝第二实例。"""
    import ctypes
    import os
    import time

    import pytest

    if os.name != "nt":
        pytest.skip("Windows only")
    from kagent import desktop

    name = f"Local\\Kagent.Test.{os.getpid()}.{time.time_ns()}"
    handle = 0
    try:
        assert desktop._acquire_single_instance(name) is True
        handle = desktop._INSTANCE_MUTEX[0]
        assert handle
        assert desktop._acquire_single_instance(name) is False
    finally:
        if handle:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        desktop._INSTANCE_MUTEX[0] = 0
