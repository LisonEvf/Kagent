# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：Kagent 桌面 **壳**（Windows，one-folder）。

前后端已拆分：行情 / LLM / 账户 / 余额都在远程云端网关
（``python -m kagent.cloud``）；exe 只保留 pywebview 的 WebView2 壳 +
机器码 + 窗口控制 API。**不再打包** uvicorn、FastAPI、opentdx、前端产物或
任何 ``kagent.api`` / ``kagent.live`` 业务模块。

产物：

    dist/Kagent/Kagent.exe          ← 双击启动（加载 KAGENT_REMOTE_URL）
    dist/Kagent/_internal/          ← Python 运行时 + pywebview/WebView2

首次使用：``Kagent.exe --remote-url https://你的云端网关``（会落盘记住）。
机器码在每次启动时由 Windows 硬件指纹生成并用于远程激活 / 充值。

构建：``scripts/build_win.ps1``（仍会先构建 frontend/dist 供云端网关部署，
但前端产物**不会**进这个 exe）。
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve()

# 显式列 webview 的 winforms 后端：pywebview 6 走动态加载，静态分析看不到。
hiddenimports = ["webview", "webview.platforms.winforms", "webview.util"]

# pywebview 自带 Microsoft.Web.WebView2.Core.dll / WebView2Loader.dll，必须整包收。
pywebview_datas, pywebview_bins, pywebview_hidden = collect_all("webview")
datas = list(pywebview_datas)
binaries = list(pywebview_bins)
hiddenimports += list(pywebview_hidden)

# 明确排除「以前本地后端」的一切：壳不 imports 它们，但把清单写死，
# 防止某天一个 import 误触又把几百 MB 科学家当拖回来。
excludes = [
    # 后端 / 业务层（现在跑在云端）
    "kagent.api",
    "kagent.agents",
    "kagent.live",
    "kagent.strategy",
    "kagent.runtime",
    "kagent.llm",
    "kagent.ivchannel",
    "kagent.scanner_core",
    "kagent.memory",
    "kagent.contracts",
    "kagent.data",
    "kagent.metrics",
    "kagent.rules",
    "fastapi",
    "starlette",
    "uvicorn",
    "pydantic",
    "pydantic_settings",
    "opentdx",
    "opentdx_protocol",
    "langgraph",
    "apscheduler",
    "httpx",
    "psycopg2",
    "asyncpg",
    "redis",
    # 开发 / 测试工具
    "pytest",
    "pytest_asyncio",
    "respx",
    "vcrpy",
    "freezegun",
    "ruff",
    "IPython",
    "tkinter",
    "PIL",  # 只有 scripts/make_icon.py 用到，运行时不需要
    # 科学计算 / AI 全家桶（本机全局环境有，应用不用）
    "torch", "torchvision", "torchaudio", "tensorflow", "jax", "jaxlib",
    "transformers", "diffusers", "accelerate", "peft", "sentencepiece", "tokenizers",
    "sklearn", "scikit_learn", "sympy", "networkx", "numba", "llvmlite",
    "pyarrow", "polars", "av", "tables", "h5py", "matplotlib", "seaborn",
    "numpy", "pandas", "scipy", "statsmodels",
    "notebook", "jupyter", "jupyter_core", "nbformat", "ipykernel",
    "huggingface_hub", "safetensors", "datasets", "xgboost", "lightgbm", "catboost",
]

a = Analysis(
    [str(ROOT / "kagent" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
    # 控制台窗口由 EXE(console=False) 决定；桌面应用不留黑框
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Kagent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,             # UPX 压 Windows exe 容易被杀软误报，关掉
    console=False,         # 无控制台窗口（日志写 %LOCALAPPDATA%/Kagent/logs）
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "kagent.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Kagent",
)
