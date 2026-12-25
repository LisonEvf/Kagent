#Requires -Version 5.1
<#
.SYNOPSIS
    Kagent 一键启动：默认 Electron 桌面开发（Vite + Electron + Python sidecar）

.DESCRIPTION
    desktop（默认）：`npm run dev:desktop` 同时拉起 Vite 与 Electron；
      Electron 自己 spawn Python 后端子进程（stdio JSON-RPC），不需要 8000 端口。
    dev / prod：保留的浏览器调试路径，仍起 FastAPI(8000) + Vite(5173)。
    启动前会检查 Python / Node 依赖；desktop 与 browser 共用同一套后端。

.PARAMETER Mode
    desktop = Electron 桌面开发（Vite 热更新 + Electron 壳）—— 默认
    dev  = 浏览器开发服务器（Vite 热更新，仍需后端 8000）
    prod = 构建后由 vite preview 提供静态产物（更接近真实部署，但无热更新）

.PARAMETER NoBrowser
    启动后不自动打开浏览器

.PARAMETER Rebuild
    prod 模式下强制重新构建前端

.EXAMPLE
    .\start.ps1                 # Electron 桌面开发
    .\start.ps1 -Mode dev       # 浏览器调试（需要本地 FastAPI 8000）
    .\start.ps1 -Mode prod      # 构建 + 预览
    .\start.ps1 -NoBrowser      # 只启动，不开浏览器
#>
[CmdletBinding()]
param(
    [ValidateSet('desktop', 'dev', 'prod')]
    [string]$Mode = 'desktop',
    [switch]$NoBrowser,
    [switch]$Rebuild
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$LogDir = Join-Path $Root 'logs'
$BackendScript = Join-Path $Root 'run_backend.py'
$FrontendDir = Join-Path $Root 'frontend'

$BackendPort = 8000
$FrontendPort = if ($Mode -eq 'prod') { 4173 } else { 5173 }

# ---------------------------------------------------------------- 工具函数

function Write-Step($msg) { Write-Host "  $msg" -ForegroundColor DarkGray }
function Write-Ok($msg)   { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  [!]  $msg" -ForegroundColor Yellow }
function Write-Fail($msg) { Write-Host "  [X]  $msg" -ForegroundColor Red }

function Test-PortInUse([int]$Port) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Get-PortOwner([int]$Port) {
    $c = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { return $null }
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue
    return [pscustomobject]@{
        PID = $c.OwningProcess
        Name = $p.Name
        Cmd = if ($p.CommandLine) { $p.CommandLine } else { '' }
    }
}

function Wait-HttpOk([string]$Url, [int]$TimeoutSec = 90) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 800
    }
    return $false
}

# ---------------------------------------------------------------- 前置检查

Write-Host "`n=== Kagent 启动 ($Mode) ===`n" -ForegroundColor Cyan

Write-Step '检查运行环境…'
try { $pyVersion = (& python --version 2>&1) -join ' ' } catch { Write-Fail '找不到 python，请确认已安装并加入 PATH'; exit 1 }
Write-Ok "Python: $pyVersion"

# 版本下限：pyproject.toml 声明 requires-python>=3.11。早一步报错，
# 好过在 import 阶段抛一个 SyntaxError/ImportError 让人猜。
$pyMajorMinor = [int[]](((& python -c "import sys;print(f'{sys.version_info[0]}.{sys.version_info[1]}')") -split '\.'))
if ($pyMajorMinor[0] -lt 3 -or ($pyMajorMinor[0] -eq 3 -and $pyMajorMinor[1] -lt 11)) {
    Write-Fail "需要 Python >= 3.11，当前为 $($pyVersion)"
    exit 1
}

if ($Mode -eq 'desktop' -or $Mode -eq 'dev' -or $Mode -eq 'prod') {
    if (-not (Test-Path (Join-Path $FrontendDir 'node_modules'))) {
        Write-Warn 'frontend/node_modules 不存在，正在安装依赖（首次较慢）…'
        Push-Location $FrontendDir
        try { & npm install --no-fund --no-audit } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { Write-Fail 'npm install 失败'; exit 1 }
    }
    Write-Ok '前端依赖已就绪'
}

# 后端依赖：缺失时**自动安装**，与上面的 npm install 保持对称。
#
# 早先这里只报错退出（「请先执行 pip install -e .」），而前端却会自动装 ——
# 新人 clone 后直接跑 start.ps1，前端过了、后端卡住，等于「一键启动」不成立。
#
# ⚠️ 探测必须用 ``$ErrorActionPreference = 'Continue'`` 包起来：
# 脚本顶部是 ``'Stop'``，而 PowerShell 5.1 在 *Stop 模式下会把原生命令写到
# stderr 的内容当成终止性错误抛出*（`2>$null` 拦不住）。探测一个「预期会失败」
# 的 import 时，stderr 必然有内容，于是探测本身把脚本炸掉 —— 这正是
# 「明明写了 TryInstall，却仍以 Traceback 退出」的根因。
function Test-BackendDeps {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & python -c "import fastapi, uvicorn, opentdx" *> $null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $prev
    }
}

if (-not (Test-BackendDeps)) {
    Write-Warn '后端依赖缺失，正在安装（pip install -e .，首次较慢）…'
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & python -m pip install -e . --no-input
        $pipOk = ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $prev
    }
    if (-not $pipOk) {
        Write-Fail 'pip install -e . 失败'
        Write-Host '        可尝试手动执行：python -m pip install -e .' -ForegroundColor DarkGray
        Write-Host '        若卡在编译，请确认已安装 Python 开发头文件或改用预编译 wheel。' -ForegroundColor DarkGray
        exit 1
    }
    if (-not (Test-BackendDeps)) {
        Write-Fail '安装后仍无法导入 fastapi / uvicorn / opentdx'
        exit 1
    }
}
Write-Ok '后端依赖已就绪'

# ---------------------------------------------------------------- Electron 桌面

if ($Mode -eq 'desktop') {
    Write-Step '启动 Electron 桌面开发（Vite + Electron + Python sidecar）…'
    Push-Location $FrontendDir
    try {
        & npm run dev:desktop
        exit $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

# ---------------------------------------------------------------- 端口检查

Write-Step '检查端口占用…'
$backendRunning = Test-PortInUse $BackendPort
$frontendRunning = Test-PortInUse $FrontendPort

if ($backendRunning) {
    $owner = Get-PortOwner $BackendPort
    if ($owner.Cmd -match 'run_backend') {
        Write-Warn "后端已在运行 (PID $($owner.PID))，跳过启动"
    } else {
        Write-Fail "端口 $BackendPort 被其它程序占用：PID $($owner.PID) $($owner.Name)"
        Write-Host "        $($owner.Cmd)" -ForegroundColor DarkGray
        Write-Host '        请先关闭它，或修改 run_backend.py 的端口' -ForegroundColor DarkGray
        exit 1
    }
} else {
    Write-Ok "端口 $BackendPort 可用"
}

if ($frontendRunning) {
    Write-Warn "端口 $FrontendPort 已占用（可能前端已在运行），跳过启动"
}

New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backendLog = Join-Path $LogDir "backend-$stamp.log"
$frontendLog = Join-Path $LogDir "frontend-$stamp.log"

# ---------------------------------------------------------------- 启动后端

if (-not $backendRunning) {
    Write-Step "启动后端 (:$BackendPort)…"
    # 独立窗口 + 输出重定向：进程崩溃时日志仍保留，便于排查
    $bArgs = @{
        FilePath         = 'python'
        ArgumentList     = @('-u', 'run_backend.py', "$BackendPort")
        WorkingDirectory = $Root
        RedirectStandardOutput = $backendLog
        RedirectStandardError  = "$backendLog.err"
        NoNewWindow      = $true
        PassThru         = $true
    }
    $backendProc = Start-Process @bArgs
    Write-Ok "后端已启动 (PID $($backendProc.Id))"

    Write-Step '等待后端就绪…'
    if (Wait-HttpOk "http://127.0.0.1:$BackendPort/api/v2/pulse" 120) {
        Write-Ok '后端就绪'
    } else {
        Write-Fail "后端启动超时。日志：$backendLog"
        if (Test-Path "$backendLog.err") { Get-Content "$backendLog.err" -Tail 20 | ForEach-Object { "        $_" } }
        exit 1
    }
}

# ---------------------------------------------------------------- 启动前端

$frontendReady = $false
if (-not $frontendRunning) {
    if ($Mode -eq 'prod') {
        $distIndex = Join-Path $FrontendDir 'dist\index.html'
        if ($Rebuild -or -not (Test-Path $distIndex)) {
            Write-Step '构建前端…'
            Push-Location $FrontendDir
            try {
                & npm run build
                if ($LASTEXITCODE -ne 0) { Write-Fail '前端构建失败'; exit 1 }
            } finally { Pop-Location }
            Write-Ok '前端构建完成'
        }
    }

    Write-Step "启动前端 (:$FrontendPort)…"
    # 用 node 直接执行 vite 的入口脚本，而不是 `npx vite` / `cmd /c vite`：
    #   - npx 是 .cmd 包装脚本，Start-Process 不能直接执行（"%1 不是有效的 Win32 应用程序"）
    #   - cmd /c vite 也找不到：vite 只在 node_modules/.bin 里，cmd 不解析该目录
    # 直接给出 vite.js 路径最稳，且不依赖 PATH。
    $viteJs = Join-Path $FrontendDir 'node_modules\vite\bin\vite.js'
    if (-not (Test-Path $viteJs)) {
        Write-Fail "找不到 $viteJs，请先在 frontend 目录执行 npm install"
        exit 1
    }
    $viteArgs = if ($Mode -eq 'prod') {
        @($viteJs, 'preview', '--port', "$FrontendPort", '--strictPort')
    } else {
        @($viteJs, '--port', "$FrontendPort", '--strictPort')
    }
    $fArgs = @{
        FilePath         = 'node'
        ArgumentList     = $viteArgs
        WorkingDirectory = $FrontendDir
        RedirectStandardOutput = $frontendLog
        RedirectStandardError  = "$frontendLog.err"
        NoNewWindow      = $true
        PassThru         = $true
    }
    $frontendProc = Start-Process @fArgs
    Write-Ok "前端已启动 (PID $($frontendProc.Id))"

    Write-Step '等待前端就绪…'
    # ⚠️ Vite 默认只绑定 localhost，在部分 Windows 上解析为 IPv6 (::1)，
    # 此时用 http://127.0.0.1 探测会连不上（表现为"90s 超时"但端口其实是通的）。
    # 所以两个地址都试，任一通即算就绪。
    $frontendReady = (Wait-HttpOk "http://localhost:$FrontendPort/" 90) -or
                     (Wait-HttpOk "http://127.0.0.1:$FrontendPort/" 10)
    if ($frontendReady) { Write-Ok '前端就绪' }
    else {
        Write-Warn "前端未就绪，请检查日志：$frontendLog"
        if (Test-Path "$frontendLog.err") {
            Get-Content "$frontendLog.err" -Tail 10 | ForEach-Object { "        $_" }
        }
    }
}

# ---------------------------------------------------------------- 汇总

$url = "http://127.0.0.1:$FrontendPort"
Write-Host "`n=== 启动完成 ===" -ForegroundColor Cyan
Write-Host "  看板    : $url" -ForegroundColor White
Write-Host "  后端 API: http://localhost:$BackendPort/api/v2/pulse" -ForegroundColor DarkGray
Write-Host "  日志目录: $LogDir" -ForegroundColor DarkGray
Write-Host "  停止服务: .\stop.ps1" -ForegroundColor DarkGray
Write-Host "`n  提示：浏览器若显示旧界面，按 Ctrl+F5 强制刷新`n" -ForegroundColor DarkGray

if (-not $NoBrowser -and $frontendReady) {
    Start-Process $url
}
