# backend/start-backend.ps1 - FastAPI 后端稳定启动器
$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$backendDir = $PSScriptRoot
if (-not $backendDir) { $backendDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $backendDir) { $backendDir = Get-Location }

Set-Location -LiteralPath $backendDir
$env:PYTHONPATH = $backendDir
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUNBUFFERED = "1"

try { $host.UI.RawUI.WindowTitle = '梨最好食 - 后端服务 (FastAPI :8000)' } catch {}

$script:PythonProbeCache = Join-Path $backendDir "data\tmp\python-usable.txt"
function Test-PythonUsable([string]$exe) {
    if (-not $exe -or -not (Test-Path $exe)) { return $false }
    # 探针缓存：上次验过同一解释器且文件未变（大小+修改时间一致）则跳过 import 探针
    try {
        $fi = Get-Item $exe
        $stamp = "$exe|$($fi.Length)|$($fi.LastWriteTimeUtc.Ticks)"
        if ((Test-Path $script:PythonProbeCache) -and ((Get-Content $script:PythonProbeCache -Raw -ErrorAction SilentlyContinue).Trim() -eq $stamp)) {
            return $true
        }
    } catch { $stamp = $null }
    try {
        & $exe -c "import uvicorn, fastapi" 2>$null | Out-Null
        $ok = ($LASTEXITCODE -eq 0)
        if ($ok -and $stamp) {
            try {
                $cacheDir = Split-Path -Parent $script:PythonProbeCache
                if (-not (Test-Path $cacheDir)) { New-Item -ItemType Directory -Path $cacheDir -Force | Out-Null }
                Set-Content -Path $script:PythonProbeCache -Value $stamp -Encoding ASCII
            } catch {}
        }
        return $ok
    } catch {
        return $false
    }
}

# venv_win 是唯一官方运行环境（独立 venv，自带全部依赖）；
# backend\venv 是 --system-site-packages 薄壳（16MB，依赖系统 Python），已从候选移除。
$pythonExe = $null
$candidates = @(
    (Join-Path $backendDir "venv_win\Scripts\python.exe"),
    (Join-Path $backendDir "..\runtime\python_env\Scripts\python.exe"),
    (Join-Path $backendDir "..\runtime\python\python.exe"),
    "C:\Users\91537\AppData\Local\Programs\Python\Python312\python.exe",
    (Get-Command "python.exe" -ErrorAction SilentlyContinue).Source
)
foreach ($c in $candidates) {
    if ($c -and ($c -notmatch 'WindowsApps') -and (Test-PythonUsable $c)) {
        $pythonExe = $c
        break
    }
}
if (-not $pythonExe) {
    Write-Host "[ERROR] 未找到可用的 Python 环境：backend\venv_win 缺失或依赖不完整" -ForegroundColor Red
    if ([Environment]::UserInteractive -and $env:LZH_NONINTERACTIVE -ne "1") {
        # 非隐藏交互终端下才短暂等待，避免后台静默启动变成死锁僵尸进程
        Start-Sleep -Seconds 3
    }
    exit 1
}
Write-Host "[backend] Python 运行环境: $pythonExe" -ForegroundColor DarkGray

$appDir = Join-Path $backendDir "app"
$configDir = Join-Path $backendDir "config"
$reloadArgs = @("--reload", "--reload-dir", $appDir, "--reload-dir", $configDir, "--reload-delay", "0.5")
if ($env:DEV_RELOAD -eq "0") {
    $reloadArgs = @()
}

$bindHost = if ($env:LIZUI_LAN_SHARE -eq "1") { "0.0.0.0" } elseif ($env:LZH_BACKEND_HOST) { $env:LZH_BACKEND_HOST } else { "127.0.0.1" }
$env:LZH_BACKEND_HOST = $bindHost

# 启动前自清残留的旧后端进程树（避免多套 uvicorn --reload 抢占 8000 端口）
# 经 start-all.ps1 派发时它已清过，跳过重复扫描；单独跑本脚本仍自清。
if ($env:LZH_SKIP_STALE_CLEAN -ne "1") {
try {
    $staleBackends = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ProcessId -ne $PID -and (
            $_.CommandLine -like '*start-backend.ps1*' -or
            $_.CommandLine -like '*uvicorn*app.main:app*'
        )
    }
    foreach ($sb in $staleBackends) {
        try { & taskkill /F /T /PID $sb.ProcessId 2>$null | Out-Null } catch {}
    }
    if ($staleBackends) { Start-Sleep -Milliseconds 400 }
} catch {}
}

& $pythonExe -m uvicorn app.main:app --host $bindHost --port 8000 @reloadArgs --timeout-keep-alive 5 --loop asyncio.windows_events:ProactorEventLoop
