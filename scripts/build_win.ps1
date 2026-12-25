#Requires -Version 5.1
<#
.SYNOPSIS
    构建 Kagent Electron 桌面应用（无边框窗口，one-folder）的 local 或 cloud 版。

.DESCRIPTION
    一条命令走完：
      Vite 7 + React 19 构建 → 图标生成
      → PyInstaller 打 Python 后端子进程（Kagent-backend.exe）
      → electron-builder 组装 Electron 壳 + renderer + resources/backend
      → 移动到 dist\Kagent-<edition>\ 并做结构冒烟。

    产物：dist\Kagent-local\Kagent-local.exe 或 dist\Kagent-cloud\Kagent-cloud.exe
    （双击即用，无需装 Python / Node）。local 使用本机配置的 LLM；cloud 连接
    Sub2API 的模型/账户（agent 与个人 workspace 仍在本机）。

.PARAMETER SkipFrontend
    跳过 npm 构建（前端产物已是最新时用）

.PARAMETER SkipInstall
    不检查/安装打包依赖（PyInstaller / npm 依赖）

.PARAMETER Clean
    先清 build 与 dist 下的相关产物再打包

.PARAMETER Zip
    打包后额外压成 dist\Kagent-<edition>-win64.zip

.PARAMETER Edition
    local（默认）或 cloud

.PARAMETER NoWarehouse
    不把 data\warehouse\2026_12_parquet（约 4.5GB）打进包；只建议临时排查时用

.EXAMPLE
    .\scripts\build_win.ps1
    .\scripts\build_win.ps1 -Edition local -Clean -Zip
    .\scripts\build_win.ps1 -Edition cloud -Clean -Zip
#>
[CmdletBinding()]
param(
    [ValidateSet('local', 'cloud')]
    [string]$Edition = 'local',
    [switch]$SkipFrontend,
    [switch]$SkipInstall,
    [switch]$Clean,
    [switch]$Zip,
    [switch]$NoWarehouse
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $Root 'frontend'
$DistRoot = Join-Path $Root 'dist'
$DistOut = Join-Path $DistRoot "Kagent-$Edition"
$BackendOut = Join-Path $DistRoot 'backend'
$BackendDir = Join-Path $BackendOut 'Kagent-backend'
$ElectronBuildOut = Join-Path $DistRoot 'electron'
$WorkBackend = Join-Path $Root 'build\backend'
$WarehouseSrc = Join-Path $Root 'data\warehouse\2026_12_parquet'

function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "    [OK] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "    [!]  $msg" -ForegroundColor Yellow }

function Remove-Tree([string]$Path) {
    if (-not (Test-Path $Path)) { return }
    $full = [IO.Path]::GetFullPath($Path)
    $rootFull = [IO.Path]::GetFullPath($Root)
    if (-not $full.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)) {
        throw "拒绝删除仓库外路径：$full"
    }
    Remove-Item -Recurse -Force $full
}

# ---------------------------------------------------------------- 前置检查

Write-Step '检查环境'
if ($NoWarehouse) { $env:KAGENT_BUNDLE_WAREHOUSE = '0' } else { $env:KAGENT_BUNDLE_WAREHOUSE = '1' }
Write-Ok "发行版：$Edition"
try { $pyVersion = (& python --version 2>&1) -join ' ' } catch { throw '找不到 python，请先安装 Python 3.11+ 并加入 PATH' }
Write-Ok "Python: $pyVersion"

try { $nodeText = (& node --version 2>&1) -join ' ' } catch { throw '找不到 node，请先安装 Node.js 22.12+（Vite 7 / Electron 45 需要）' }
$nodeVersion = $nodeText.Trim().TrimStart('v')
$nodeParts = $nodeVersion.Split('.')
$nodeMajor = [int]$nodeParts[0]
$nodeMinor = if ($nodeParts.Length -gt 1) { [int]$nodeParts[1] } else { 0 }
if ($nodeMajor -lt 22 -or ($nodeMajor -eq 22 -and $nodeMinor -lt 12)) {
    throw "Node.js 版本过低：$nodeText；需要 Node >= 22.12（Vite 7 / Electron 45）"
}
Write-Ok "Node: $nodeText"

if (-not $SkipInstall) {
    # PyInstaller 仍是后端打包工具；pywebview 已移除，不再安装。
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $null = & python -c "import PyInstaller" 2>&1
        $hasPyInstaller = ($LASTEXITCODE -eq 0)
    } finally { $ErrorActionPreference = $prev }
    if (-not $hasPyInstaller) {
        Write-Warn '安装打包依赖：pyinstaller'
        & python -m pip install --disable-pip-version-check --no-input pyinstaller
        if ($LASTEXITCODE -ne 0) { throw 'pip 安装 pyinstaller 失败' }
    }

    # 依赖清单有更新（package-lock 比 node_modules/.package-lock.json 新）就
    # 重新 npm ci；Electron 运行时由 postinstall/ensure-electron 兜底下载。
    $lock = Join-Path $FrontendDir 'package-lock.json'
    $installedLock = Join-Path $FrontendDir 'node_modules\.package-lock.json'
    $needNpm = -not (Test-Path $installedLock)
    if (-not $needNpm) {
        $needNpm = (Get-Item $lock).LastWriteTimeUtc -gt (Get-Item $installedLock).LastWriteTimeUtc
    }
    if ($needNpm) {
        Write-Warn '前端依赖缺失或已更新，执行 npm ci …'
        Push-Location $FrontendDir
        try {
            & npm ci --no-fund --no-audit
            if ($LASTEXITCODE -ne 0) { throw 'npm ci 失败' }
        } finally { Pop-Location }
    }
    Push-Location $FrontendDir
    try {
        & node scripts/ensure-electron.cjs
        if ($LASTEXITCODE -ne 0) { throw 'Electron 运行时准备失败' }
    } finally { Pop-Location }
    Write-Ok '打包依赖就绪（PyInstaller / Electron / electron-builder）'
}

# ---------------------------------------------------------------- 清理

if ($Clean) {
    Write-Step '清理旧产物'
    foreach ($p in @($WorkBackend, $BackendOut, $ElectronBuildOut, $DistOut)) {
        if (Test-Path $p) { Remove-Tree $p; Write-Ok "删除 $p" }
    }
}

if (-not $NoWarehouse -and -not (Test-Path $WarehouseSrc)) {
    throw "缺少 tdxview canonical 数据库：$WarehouseSrc。可从 tdxview 迁入，或加 -NoWarehouse 临时跳过。"
}

# ---------------------------------------------------------------- 前端

if (-not $SkipFrontend) {
    Write-Step '构建前端（React 19 / Vite 7 / Lightweight Charts 5.4）'
    if (-not (Test-Path (Join-Path $FrontendDir 'node_modules'))) {
        Write-Warn 'node_modules 不存在，先 npm ci …'
        Push-Location $FrontendDir
        try {
            & npm ci --no-fund --no-audit
            if ($LASTEXITCODE -ne 0) { throw 'npm ci 失败' }
        } finally { Pop-Location }
    }
    Push-Location $FrontendDir
    try {
        # build:electron 会设置 KAGENT_ELECTRON_BUILD=1，让 Vite 注入
        # connect-src 'none' 的生产 CSP；普通 npm run build 不注入。
        & npm run build:electron
        if ($LASTEXITCODE -ne 0) { throw '前端构建失败（见上方 tsc / vite 输出）' }
    } finally { Pop-Location }
    Write-Ok '前端产物：frontend\dist（Electron CSP 已注入）'
}

if (-not (Test-Path (Join-Path $FrontendDir 'dist\index.html'))) {
    throw 'frontend\dist\index.html 不存在，无法打包'
}

# ---------------------------------------------------------------- 图标

Write-Step '生成应用图标'
& python (Join-Path $Root 'scripts\make_icon.py')
if ($LASTEXITCODE -ne 0) { throw '图标生成失败（需要 Pillow：pip install pillow）' }

# ---------------------------------------------------------------- Python 后端

Write-Step 'PyInstaller 打包 Python 后端（one-folder，无监听端口）'
Push-Location $Root
try {
    & python -m PyInstaller --noconfirm --clean --distpath $BackendOut --workpath $WorkBackend kagent.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败（见上方输出或 $WorkBackend\warn-kagent.txt）" }
} finally { Pop-Location }

$backendExe = Join-Path $BackendDir 'Kagent-backend.exe'
if (-not (Test-Path $backendExe)) { throw "后端产物缺失：$backendExe" }
Write-Ok "后端产物：$backendExe"

# ---------------------------------------------------------------- Electron

Write-Step 'electron-builder 组装 Electron 应用（win dir）'
$env:KAGENT_EDITION = $Edition
$env:CSC_IDENTITY_AUTO_DISCOVERY = 'false'
Push-Location $FrontendDir
try {
    & npm run dist:win
    if ($LASTEXITCODE -ne 0) { throw 'electron-builder 打包失败（见上方输出）' }
} finally { Pop-Location }

$builtExe = Get-ChildItem -Path $ElectronBuildOut -Recurse -Filter "Kagent-$Edition.exe" -File -ErrorAction SilentlyContinue |
    Select-Object -First 1
if (-not $builtExe) { throw "electron-builder 产物缺失：$ElectronBuildOut 下找不到 Kagent-$Edition.exe" }
$unpacked = $builtExe.Directory.FullName
Write-Ok "Electron 产物：$($builtExe.FullName)"

if (Test-Path $DistOut) { Remove-Tree $DistOut }
Move-Item -Path $unpacked -Destination $DistOut
Set-Content -Path (Join-Path $DistOut 'edition.txt') -Value $Edition -Encoding ASCII -NoNewline

$exe = Join-Path $DistOut "Kagent-$Edition.exe"
if (-not (Test-Path $exe)) { throw "最终产物缺失：$exe" }

# ---------------------------------------------------------------- 冒烟检查

Write-Step '冒烟检查（Electron + Python 后端 + 数据随包）'
$resources = Join-Path $DistOut 'resources'
$appAsar = Join-Path $resources 'app.asar'
if (Test-Path $appAsar) { Write-Ok 'renderer 已随包（resources\app.asar）' }
else { throw 'app.asar 未进包，Electron 会白屏' }

$packagedBackend = Join-Path $resources 'backend'
$packagedBackendExe = Join-Path $packagedBackend 'Kagent-backend.exe'
if (Test-Path $packagedBackendExe) { Write-Ok 'Python 后端已随包（resources\backend）' }
else { throw 'Python 后端未进包，Electron 启动会弹错误' }

$internal = Join-Path $packagedBackend '_internal'
$opentdxDir = Join-Path $internal 'opentdx'
if (Test-Path $opentdxDir) {
    $n = (Get-ChildItem $opentdxDir -Recurse -File).Count
    Write-Ok "opentdx 已随包（$n 个文件）"
} else { throw 'opentdx 未进包，取数会全部失败' }

$opentdxProtocolDir = Join-Path $internal 'opentdx_protocol'
if (Test-Path $opentdxProtocolDir) {
    $n = (Get-ChildItem $opentdxProtocolDir -Recurse -File).Count
    Write-Ok "opentdx_protocol 已随包（$n 个文件）"
} else { throw 'opentdx_protocol 未进包，实时行情解析会失败（检查 kagent.spec 的 collect_all）' }

foreach ($dep in @('numpy', 'pandas', 'pyarrow')) {
    $depPath = Join-Path $internal $dep
    if (-not (Test-Path $depPath)) { throw "运行期依赖未进包：resources\backend\_internal\$dep" }
    Write-Ok "$dep 已随包"
}

$duck = Get-ChildItem $internal -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like '*duckdb*.pyd' } | Select-Object -First 1
if (-not $duck) { throw 'DuckDB 原生扩展未进包（检查 kagent.spec 的 collect_all("duckdb")）' }
Write-Ok "DuckDB 已随包（$($duck.Name)）"

$schemaOut = Join-Path $internal 'schema'
if (-not (Test-Path $schemaOut)) { throw 'tdxview schema 未随包（resources\backend\_internal\schema）' }
Write-Ok 'tdxview schema 已随包'

if (-not $NoWarehouse) {
    $warehouseOut = Join-Path $internal 'data\warehouse\2026_12_parquet'
    if (-not (Test-Path (Join-Path $warehouseOut 'md'))) {
        throw 'tdxview canonical 数据库未随包（resources\backend\_internal\data\warehouse\2026_12_parquet\md）'
    }
    Write-Ok 'tdxview canonical 数据库已随包'
}

$sizeMb = [math]::Round((Get-ChildItem $DistOut -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Ok "产物大小：$sizeMb MB"

if ($Zip) {
    Write-Step '压缩分发包'
    $zipPath = Join-Path $DistRoot "Kagent-$Edition-win64.zip"
    if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
    # 4.5GB+ 的分发包不能用 Windows PowerShell 5.1 的 Compress-Archive；
    # 用系统自带 bsdtar 以 store 方式写 Zip64（几秒完成、可校验）。
    & tar.exe -a -c --options zip:compression=store -f $zipPath -C $DistRoot "Kagent-$Edition"
    if ($LASTEXITCODE -ne 0) { throw "压缩分发包失败（tar.exe exit $LASTEXITCODE）" }
    Write-Ok "已生成 $zipPath"
}

Write-Host ''
Write-Host "构建完成（$Edition）" -ForegroundColor Green
Write-Host "  可执行文件：$exe" -ForegroundColor DarkGray
Write-Host "  用户数据：  %LOCALAPPDATA%\Kagent\data" -ForegroundColor DarkGray
Write-Host ''
Write-Host '直接运行看看：' -ForegroundColor DarkGray
Write-Host "  & `"$exe`"" -ForegroundColor DarkGray
