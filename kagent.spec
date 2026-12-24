# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：Kagent 桌面版（Windows，one-folder）。

构建入口是 ``kagent.desktop:main``（不是 run_backend.py）——桌面版把后端跑在
进程内线程里，外壳是 pywebview 的无边框 WebView2 窗口。产物：

    dist/Kagent-local/Kagent-local.exe ← 无后端桌面版（默认）
    dist/Kagent-cloud/Kagent-cloud.exe ← 云端网关版
    dist/Kagent-<edition>/_internal/ ← 依赖（Python、opentdx/duckdb、前端、tdxview 数据库…）

为什么用 **one-folder 而不是 one-file**：

1. one-file 每次启动都要把上百 MB 解压到临时目录（实测启动 8~15 秒），
   而且 ``__file__`` 指向临时目录——数据一旦写到那里，下次启动就没了；
2. one-folder 的 ``_MEIPASS`` 就是 exe 同级目录，排查问题（看日志、换前端产物）
   都方便；分发给同事时压成一个 zip 即可。

数据目录不与 exe 混放：可写状态在 ``%LOCALAPPDATA%/Kagent/data``（见 kagent/paths.py），
安装目录只读也不影响使用。

构建：``scripts/build_win.ps1 -Edition local|cloud``（会先构建前端、跑图标脚本，
再执行本 spec；两个版本共用同一份 tdxview canonical Parquet 数据库）。
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve()
EDITION = (os.environ.get("KAGENT_BUILD_EDITION") or "local").strip().lower()
if EDITION not in ("local", "cloud"):
    raise SystemExit(f"[spec] KAGENT_BUILD_EDITION 只能是 local / cloud：{EDITION!r}")
APP_NAME = f"Kagent-{EDITION}"

# ─────────────────────────────────────────── 需要 PyInstaller「看见」的模块
# ① 注册表里按字符串 import 的 agent / 工具模块（静态分析看不到字符串参数）。
#    直接从注册表取，避免在 spec 里手抄一份、然后跟源码漂移。
import sys

sys.path.insert(0, str(ROOT))
try:
    from kagent.agents.registry import modules as __registry_modules

    agent_modules = __registry_modules()
except Exception as exc:  # noqa: BLE001 - 打包配置不该因为导入副作用整体失败
    print(f"[spec] 读取 agent 注册表失败，回退为空：{exc}")
    agent_modules = []

hiddenimports = [
    *agent_modules,
    # ② 延迟导入、但一定会在用到时用的
    "kagent.client_cloud",
    "kagent.edition",
    "kagent.data.tdxview_bridge",
    "kagent.data.tdxview.data_service",
    "kagent.live.openkph_source",
    "kagent.strategy.history_dataset",
    "kagent.live.session_archive",
    "kagent.runtime.scheduler",
    "kagent.runtime.driver",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    # ③ webview 的 winforms 后端：pywebview 6 走动态加载，显式列出更稳
    "webview",
    "webview.platforms.winforms",
    "webview.util",
    # ④ pydantic-settings 的 dotenv 源（间接 import）
    "pydantic_settings.sources.providers.dotenv",
    "dotenv",
]

# opentdx 是 editable 安装（源码在仓库外），PyInstaller 只能靠模块扫描收全，
# 这里显式收集子模块，防止某些 parser 在运行时才被点开。
hiddenimports += collect_submodules("opentdx")

# ─────────────────────────────────────────── 随包分发的数据
datas = []

# 前端构建产物：挂到 <bundle>/web（kagent/api/app.py:frontend_dist 第一个候选）
dist_dir = ROOT / "frontend" / "dist"
if not (dist_dir / "index.html").is_file():
    raise SystemExit(
        f"[spec] 缺少前端产物：{dist_dir}/index.html\n"
        "       先执行  cd frontend && npm ci && npm run build，或用 scripts/build_win.ps1"
    )
datas.append((str(dist_dir), "web"))

# 区间扫描规则表：PyInstaller 不会自动读 pyproject 的 package-data。
# 缺了它 kagent.ivchannel.clock import 时找不到 scanner.yaml → 区间扫描 job 注册失败。
scanner_cfg = ROOT / "kagent" / "scanner_core" / "config"
if scanner_cfg.is_dir():
    datas.append((str(scanner_cfg), "kagent/scanner_core/config"))

# 录制行情 fixture：桌面版的「离线数据/接线校验」要用（run_backend 的种子、
# tests 以外暂无强依赖，但体量只有几百 KB，随包带上更完整）
fixtures = ROOT / "data" / "fixtures"
if fixtures.is_dir():
    datas.append((str(fixtures), "data/fixtures"))

# 全称映射：行情简称在除权日会变成 XD贵州茅（且被截短），搜索「贵州茅台」要靠
# 这份 5585 条的 600519→贵州茅台 别名表；体积 ~140KB，随包可忽略。
stock_names = ROOT / "data" / "history" / "names.json"
if stock_names.is_file():
    datas.append((str(stock_names), "data/history"))

# tdxview DataService.health() 会从仓库根的 schema/ 读表目录；冻结后相对
# canonical 仓库上溯三级正好是 _internal，所以 schema 也要挂在 bundle 根。
schema_dir = ROOT / "schema"
if schema_dir.is_dir():
    datas.append((str(schema_dir), "schema"))

# 两个版本共用同一份 tdxview canonical 数据库。本地版必须能在没有后端的机器上
# 直接读取；云版也保留本地历史读取能力（云端另有自己的完整仓库用于公共行情）。
# 不设 KAGENT_BUNDLE_WAREHOUSE=0 时默认随包；4.5GB 数据只在构建机本地存在。
warehouse_dir = ROOT / "data" / "warehouse" / "2026_12_parquet"
if os.environ.get("KAGENT_BUNDLE_WAREHOUSE", "1") != "0" and warehouse_dir.is_dir():
    datas.append((str(warehouse_dir), "data/warehouse/2026_12_parquet"))

# ─────────────────────────────────────────── 一次性收集（含子模块 + 数据 + 二进制）
# pywebview：自带 Microsoft.Web.WebView2.Core.dll / WebView2Loader.dll，必须整包收
pywebview_datas, pywebview_bins, pywebview_hidden = collect_all("webview")
datas += pywebview_datas
binaries = pywebview_bins
hiddenimports += pywebview_hidden

# opentdx 若附带数据文件（协议表/常量）一并带上
opentdx_datas, opentdx_bins, opentdx_hidden = collect_all("opentdx")
datas += opentdx_datas
binaries += opentdx_bins
hiddenimports += opentdx_hidden

# tdxview DataService 的默认后端：进程内 DuckDB 直接读 canonical Parquet。
duckdb_datas, duckdb_bins, duckdb_hidden = collect_all("duckdb")
datas += duckdb_datas
binaries += duckdb_bins
hiddenimports += duckdb_hidden

# opentdx 的协议实现已拆到独立的 ``opentdx_protocol`` 包（本地 opentdx 侧枝
# 2026-12-15 的拆分）。``opentdx.*`` 的兼容层是 ``from opentdx_protocol... import *``，
# PyInstaller 不跟 `import *` —— 不显式整包收，冻结后的 exe 一起动就报
# ``ModuleNotFoundError: No module named 'opentdx_protocol'``。
try:
    opentdx_protocol_datas, opentdx_protocol_bins, opentdx_protocol_hidden = collect_all(
        "opentdx_protocol"
    )
except Exception as exc:  # 旧版 opentdx 没拆出这个包，缺它也能打包
    print(f"[spec] 未找到 opentdx_protocol（旧 opentdx 可忽略）：{exc}")
else:
    datas += opentdx_protocol_datas
    binaries += opentdx_protocol_bins
    hiddenimports += opentdx_protocol_hidden

# ─────────────────────────────────────────── 明确排除
# 这些是 pyproject 里声明但默认路径上**从不导入**的重依赖，以及测试/开发工具：
# 不排除会让产物多出几十 MB，而且没有任何运行时代码会用到。
excludes = [
    "pytest",
    "pytest_asyncio",
    "respx",
    "vcrpy",
    "freezegun",
    "ruff",
    "IPython",
    "tkinter",
    "PIL",  # 只有 scripts/make_icon.py 用到，运行时不需要
    "psycopg2",      # memory/postgres_store 里 try-import，默认用 InMemoryMemoryStore
    "langgraph_checkpoint_postgres",  # 全仓 0 处 import
    "asyncpg",       # 全仓 0 处 import
]

# 科学计算 / AI 全家桶：本机全局 Python 里装着 torch、transformers、scikit-learn、
# sympy、llvmlite、numba…（供别的项目用），而 Kagent 的源码不导入它们。
#
# 但它们的元数据/钩子会在包里被间接拉起：PyInstaller 的 numpy/scipy/pandas 钩子和
# 若干第三方包的可选依赖探测，能顺着把 torch 整棵树拖进来——实测首次打包 5.5 GB，
# 其中 torch 就占 4.6 GB。这类"装在本机 ≠ 本应用依赖"的包必须显式黑名单，
# 否则产物体积完全取决于开发者机器的环境。
#
# ⚠️ numpy / pandas / pyarrow 是**运行期必需**，不是可选包：
#   - kagent/live/volume_structure.py 顶层 import numpy；
#   - kagent/ivchannel/* 与 kagent/live/minute_review.py import pandas；
#   - api_iv_chart / api_iv / snapshot 用 pyarrow 读本地分钟 parquet。
# 2026-12-19 发布前遍历实测：把它们排在这里会让冻结 exe 的区间扫描、分钟复盘、
# 量能结构、多日推演全部因 ModuleNotFoundError 不可用。源码环境能跑 ≠ 冻结包能跑。
_OPTIONAL_LIBS = [
    "torch", "torchvision", "torchaudio", "tensorflow", "jax", "jaxlib",
    "transformers", "diffusers", "accelerate", "peft", "sentencepiece", "tokenizers",
    "sklearn", "scikit_learn", "sympy", "networkx", "numba", "llvmlite",
    "polars", "av", "tables", "h5py", "matplotlib", "seaborn",
    "scipy", "statsmodels",
    "notebook", "jupyter", "jupyter_core", "nbformat", "ipykernel",
    "huggingface_hub", "safetensors", "datasets", "xgboost", "lightgbm", "catboost",
]
excludes += _OPTIONAL_LIBS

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
    # 控制台窗口由 apps/ 决定；桌面应用不留黑框
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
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
    # Windows 文件属性里的版本/产品名/描述（此前均为空；发布物不能没有版本身份）
    version=str(ROOT / "assets" / "kagent_version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
