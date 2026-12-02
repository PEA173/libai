<#
.SYNOPSIS
    梨白 · 笔最好使 — 形态 A 一键打包与 GitHub Releases 零源码推送脚本
.DESCRIPTION
    1. 编译前端生产包（ui-frontend/dist，无 sourcemap）
    2. 可选：使用 Nuitka 将后端核心编译为原生二进制（防反编译）
    3. 调用 electron-builder 生成 Windows NSIS 标准安装版（含 @electron/fuses 防逆向熔断）
    4. 若传入 -Publish 且已设置 GH_TOKEN，自动将 .exe + latest.yml + .blockmap 发布到
       https://github.com/PEA173/libai 的 Releases（绝不上传任何源码文件）
.EXAMPLE
    # 仅本地打包测试
    .\scripts\release.ps1 -Version "1.0.0"

    # 打包并推送新版到 GitHub Releases（所有已安装设备将自动收到更新）
    $env:GH_TOKEN = "ghp_你的GitHubToken"
    .\scripts\release.ps1 -Version "1.0.1" -Publish
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,

    [switch]$CompileBackendNuitka,
    [switch]$Publish
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$FrontendDir = Join-Path $RepoRoot "ui-frontend"
$DesktopDir = Join-Path $RepoRoot "desktop"
$BackendDir = Join-Path $RepoRoot "backend"

Write-Host "=== [1/4] 同步版本号 -> v$Version ===" -ForegroundColor Cyan
$pkgPath = Join-Path $DesktopDir "package.json"
$pkgJson = Get-Content $pkgPath -Raw -Encoding UTF8 | ConvertFrom-Json
$pkgJson.version = $Version
$pkgJson | ConvertTo-Json -Depth 10 | Set-Content $pkgPath -Encoding UTF8

Write-Host "=== [2/4] 构建前端生产包（关闭 sourcemap） ===" -ForegroundColor Cyan
Push-Location $FrontendDir
try {
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
} finally {
    Pop-Location
}

if ($CompileBackendNuitka) {
    Write-Host "=== [2.5/4] Nuitka 原生编译后端（防反编译） ===" -ForegroundColor Cyan
    $py = Join-Path $BackendDir "venv_win\Scripts\python.exe"
    if (-not (Test-Path $py)) { $py = "python" }
    Push-Location $BackendDir
    try {
        & $py -m nuitka --standalone --follow-imports --output-dir=dist_nuitka --output-filename=libai-backend.exe app/main.py
        if ($LASTEXITCODE -ne 0) { throw "Nuitka 编译失败（请先 pip install nuitka）" }
    } finally {
        Pop-Location
    }
}

Write-Host "=== [3/4] 安装桌面端依赖并执行 Electron 打包（含 Fuses 防逆向） ===" -ForegroundColor Cyan
Push-Location $DesktopDir
try {
    if (-not (Test-Path (Join-Path $DesktopDir "node_modules\electron-updater"))) {
        npm install
        if ($LASTEXITCODE -ne 0) { throw "desktop npm install 失败" }
    }

    if ($Publish) {
        if (-not $env:GH_TOKEN) {
            throw "发布到 GitHub Releases 需要先设置环境变量 `$env:GH_TOKEN"
        }
        Write-Host "=== [4/4] 打包并推送至 https://github.com/PEA173/libai/releases ===" -ForegroundColor Green
        npx electron-builder --win --publish always
    } else {
        Write-Host "=== [4/4] 仅本地打包（不推送 GitHub） ===" -ForegroundColor Green
        npx electron-builder --win --publish never
    }
    if ($LASTEXITCODE -ne 0) { throw "electron-builder 失败" }
} finally {
    Pop-Location
}

Write-Host "`n完成！产物目录：$DesktopDir\release" -ForegroundColor Green
