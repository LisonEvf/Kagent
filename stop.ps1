#Requires -Version 5.1
<#
.SYNOPSIS
    停止 Kagent 的前后端服务

.DESCRIPTION
    只停止**确认属于本项目**的进程（按命令行匹配），
    不会碰占用同端口的其它程序——杀错进程的代价远大于多问一句。

.EXAMPLE
    .\stop.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Ports = @(8000, 5173, 4173)

function Write-Step($m) { Write-Host "  $m" -ForegroundColor DarkGray }
function Write-Ok($m)   { Write-Host "  [OK] $m" -ForegroundColor Green }
function Write-Warn($m) { Write-Host "  [!]  $m" -ForegroundColor Yellow }
function Write-Fail($m) { Write-Host "  [X] $m" -ForegroundColor Red }

Write-Host "`n=== Kagent 停止 ===`n" -ForegroundColor Cyan

$stopped = 0
foreach ($port in $Ports) {
    $conn = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $conn) { continue }

    $procId = $conn.OwningProcess
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
    $cmd = if ($proc.CommandLine) { $proc.CommandLine } else { '' }

    # 归属判定：只认本项目的启动特征
    $isOurs = $cmd -match 'run_backend\.py' -or $cmd -match 'vite'

    if (-not $isOurs) {
        Write-Warn "端口 $port 被非本项目进程占用 (PID $procId $($proc.Name))，跳过"
        Write-Host "        $cmd" -ForegroundColor DarkGray
        continue
    }

    Write-Step "停止端口 $port (PID $procId)…"
    try {
        Stop-Process -Id $procId -Force -ErrorAction Stop
        $stopped++
        Write-Ok "已停止 PID $procId"
    } catch {
        Write-Fail "停止失败：$($_.Exception.Message)"
    }
}

Start-Sleep -Seconds 2

# Electron 桌面无监听端口：按「可执行文件位于本仓库下」判定归属，只停止
# Electron 壳 / 打包的 Kagent-*.exe / Python sidecar，不碰其它程序。
$rootPrefix = ([IO.Path]::GetFullPath($Root)).TrimEnd('\') + '\'
$desktopProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and
    $_.ExecutablePath.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase) -and
    $_.Name -match '^(electron|Kagent-local|Kagent-cloud|Kagent-backend)\.exe$'
}
foreach ($proc in $desktopProcs) {
    Write-Step "停止桌面进程 (PID $($proc.ProcessId) $($proc.Name))…"
    try {
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction Stop
        $stopped++
        Write-Ok "已停止 PID $($proc.ProcessId)"
    } catch {
        if ($_.Exception.Message -notmatch 'no process|找不到进程') {
            Write-Warn "停止失败：$($_.Exception.Message)"
        }
    }
}
# 本机 opentdxd：正常退出由 Python sidecar 的 lifespan/atexit 回收；强制停止
# 桌面进程后这里兜底，避免遗留 tdx_server.exe 继续占用 socket 和状态库。
$daemonProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and
    $_.ExecutablePath.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase) -and
    $_.Name -eq 'tdx_server.exe'
}
foreach ($proc in $daemonProcs) {
    Write-Step "停止 opentdxd (PID $($proc.ProcessId))…"
    try {
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction Stop
        $stopped++
        Write-Ok "已停止 PID $($proc.ProcessId)"
    } catch {
        if ($_.Exception.Message -notmatch 'no process|找不到进程') {
            Write-Warn "停止失败：$($_.Exception.Message)"
        }
    }
}
Start-Sleep -Seconds 1

Write-Host ''
if ($stopped -gt 0) {
    Write-Ok "已停止 $stopped 个进程"
} else {
    Write-Step '没有需要停止的进程'
}

$left = foreach ($port in $Ports) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) { $port }
}
if ($left) { Write-Warn "端口仍被占用：$($left -join ', ')" }
Write-Host ''
