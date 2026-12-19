#Requires -Version 5.1
<#
.SYNOPSIS
    构建 Kagent Windows 桌面应用（无边框窗口，one-folder）。

.DESCRIPTION
    一条命令走完：前端构建 → 图标生成 → PyInstaller 打包 → 冒烟检查。

    产物：dist\Kagent\Kagent.exe（双击即用，无需装 Python / Node）。
    用户数据（缓存、记忆、LLM 配置）写到 %LOCALAPPDATA%\Kagent\data，
    删除安装目录不会丢历史。

.PARAMETER SkipFrontend
    跳过 npm 构建（前端产物已是最新时用，省几秒）

.PARAMETER SkipInstall
    不检查/安装打包依赖（PyInstaller / pywebview）

.PARAMETER Clean
    先清掉 build\ 与 dist\Kagent 再打包

.PARAMETER Zip
    打包后额外压成 dist\Kagent-win64.zip（方便发给别人）

.EXAMPLE
    .\scripts\build_win.ps1
    .\scripts\build_win.ps1 -Clean -Zip
#>
[CmdletBinding()]
param(
    [switch]$SkipFrontend,
    [switch]$SkipInstall,
    [switch]$Clean,
    [switch]$Zip
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $Root 'frontend'
$DistOut = Join-Path $Root 'dist\Kagent'

function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "    [OK] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "    [!]  $msg" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 前置检查

Write-Step '检查环境'
try { $pyVersion = (& python --version 2>&1) -join ' ' } catch { throw '找不到 python，请先安装 Python 3.11+ 并加入 PATH' }
Write-Ok "Python: $pyVersion"

if (-not $SkipFrontend) {
    try { $nodeVersion = (& node --version 2>&1) -join ' ' } catch { throw '找不到 node，请先安装 Node 18+（构建前端需要）' }
    Write-Ok "Node: $nodeVersion"
}

if (-not $SkipInstall) {
    # $ErrorActionPreference='Stop' 下，原生程序往 stderr 写内容会被当成终止性错误
    # 抛出来——而"探测某个包没装"本来就是预期内的失败。探测阶段临时放宽。
    $probe = {
        param($module)
        $prev = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $null = & python -c "import $module" 2>&1
            return ($LASTEXITCODE -eq 0)
        } finally { $ErrorActionPreference = $prev }
    }
    $need = @()
    if (-not (& $probe 'PyInstaller')) { $need += 'pyinstaller' }
    if (-not (& $probe 'webview')) { $need += 'pywebview' }
    if ($need.Count -gt 0) {
        Write-Warn "安装打包依赖：$($need -join ', ')"
        & python -m pip install --disable-pip-version-check --no-input @need
        if ($LASTEXITCODE -ne 0) { throw 'pip 安装打包依赖失败' }
    }
    Write-Ok '打包依赖就绪（PyInstaller / pywebview）'
}

# ---------------------------------------------------------------- 清理

if ($Clean) {
    Write-Step '清理旧产物'
    foreach ($p in @((Join-Path $Root 'build'), $DistOut)) {
        if (Test-Path $p) { Remove-Item -Recurse -Force $p; Write-Ok "删除 $p" }
    }
}

# ---------------------------------------------------------------- 前端

if (-not $SkipFrontend) {
    Write-Step '构建前端（vite build）'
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
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw '前端构建失败（见上方 tsc / vite 输出）' }
    } finally { Pop-Location }
    Write-Ok '前端产物：frontend\dist'
}

if (-not (Test-Path (Join-Path $FrontendDir 'dist\index.html'))) {
    throw 'frontend\dist\index.html 不存在，无法打包'
}

# ---------------------------------------------------------------- 图标

Write-Step '生成应用图标'
& python (Join-Path $Root 'scripts\make_icon.py')
if ($LASTEXITCODE -ne 0) { throw '图标生成失败（需要 Pillow：pip install pillow）' }

# ---------------------------------------------------------------- 打包

Write-Step 'PyInstaller 打包（one-folder）'
Push-Location $Root
try {
    & python -m PyInstaller --noconfirm --clean kagent.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败（见上方输出或 build\Kagent\warn-Kagent.txt）' }
} finally { Pop-Location }

$exe = Join-Path $DistOut 'Kagent.exe'
if (-not (Test-Path $exe)) { throw "打包产物缺失：$exe" }

# ---------------------------------------------------------------- 冒烟检查

Write-Step '冒烟检查'
# ① 前端产物确实进了包
$webIndex = Join-Path $DistOut '_internal\web\index.html'
if (Test-Path $webIndex) { Write-Ok '前端产物已随包（_internal\web）' }
else { throw '前端产物未进包，桌面窗口会白屏' }

# ② opentdx 被收全（行情是核心依赖）
$opentdxDir = Join-Path $DistOut '_internal\opentdx'
if (Test-Path $opentdxDir) {
    $n = (Get-ChildItem $opentdxDir -Recurse -File).Count
    Write-Ok "opentdx 已随包（$n 个文件）"
} else { throw 'opentdx 未进包，取数会全部失败' }

# ③ webview 的原生 DLL
$dll = Get-ChildItem $DistOut -Recurse -Filter 'Microsoft.Web.WebView2.Core.dll' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($dll) { Write-Ok "WebView2 绑定已随包（$($dll.Name)）" }
else { Write-Warn '未找到 WebView2 绑定 DLL，窗口可能起不来（检查 pywebview 是否装对）' }

# ④ 分时/区间通道/量能结构/多日推演的运行期依赖必须真的在包里。
#    2026-12-19 遍历：kagent.spec 曾把 numpy/pandas/pyarrow 当“可选库”排除，
#    源码测试全绿，但真 exe 的区间扫描/分钟复盘/量能结构全部 ModuleNotFoundError。
#    只查目录存在也比等发布后用户点开才发现好。
foreach ($dep in @('numpy', 'pandas', 'pyarrow')) {
    $depPath = Join-Path $DistOut "_internal\$dep"
    if (-not (Test-Path $depPath)) {
        throw "运行期依赖未进包：_internal\$dep（检查 kagent.spec 的 excludes 与 hiddenimports）"
    }
    Write-Ok "$dep 已随包（_internal\$dep）"
}

$sizeMb = [math]::Round((Get-ChildItem $DistOut -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Ok "产物大小：$sizeMb MB"

if ($Zip) {
    Write-Step '压缩分发包'
    $zipPath = Join-Path $Root 'dist\Kagent-win64.zip'
    if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
    Compress-Archive -Path $DistOut -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Ok "已生成 $zipPath"
}

Write-Host ''
Write-Host '构建完成' -ForegroundColor Green
Write-Host "  可执行文件：$exe" -ForegroundColor DarkGray
Write-Host "  用户数据：  %LOCALAPPDATA%\Kagent\data" -ForegroundColor DarkGray
Write-Host '' -ForegroundColor DarkGray
Write-Host '直接运行看看：' -ForegroundColor DarkGray
Write-Host "  & `"$exe`"" -ForegroundColor DarkGray
