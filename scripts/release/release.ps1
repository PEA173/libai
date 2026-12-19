<#
.SYNOPSIS
  梨白 · 笔最好使 一键打包并发布至私有 GitHub Releases (PEA173/libai)

.EXAMPLE
  # 全量打包并发布 v1.0.3（需已设置 $env:GH_TOKEN）
  .\scripts\release\release.ps1 -Version "1.0.3" -NotesFile "docs\release_notes.md"

.EXAMPLE
  # 仅后端有改动，跳过前端构建，覆盖发布当前版本
  .\scripts\release\release.ps1 -SkipFrontend

.EXAMPLE
  # 上传中断时，仅重试上传（不重打前端/后端/安装包）
  .\scripts\release\release.ps1 -UploadOnly
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Notes = "",
    [string]$NotesFile = "",
    [string]$DeleteTags = "",
    [switch]$SkipFrontend,
    [switch]$SkipBackend,
    [switch]$SkipSourceSync,
    [switch]$ForceOverwrite,
    [switch]$UploadOnly
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$DesktopPkgPath = Join-Path $RepoRoot "desktop\package.json"
$PythonExe = Join-Path $RepoRoot "backend\venv_win\Scripts\python.exe"
$PublishScript = Join-Path $RepoRoot "scripts\release\publish_gh_release.py"
$SyncSourceScript = Join-Path $RepoRoot "scripts\release\sync_source_to_gh.py"

if (-not $env:GH_TOKEN) {
    throw "未检测到环境变量 GH_TOKEN。请先在当前会话设置 `$env:GH_TOKEN='...' 或配置 Windows 用户环境变量 GH_TOKEN。"
}

# 0. 可选引擎瘦身门禁（2026-12-19 用户拍板）：ollama.exe（约 35MB）与 LibreOffice WASM
#    文档预览引擎（约 145MB）不再随包内置，改首次安装勾选 / 设置页一键下载。
#    门禁从「必须内置」翻转为「必须排除干净 + 下载链路配置在位」，防瘦身悄悄回潮或打出装了也下不了的包。
if (-not $UploadOnly -and -not $SkipBackend) {
    $DesktopPkgRaw = Get-Content $DesktopPkgPath -Raw -Encoding UTF8
    if ($DesktopPkgRaw -notmatch '"!ollama\.exe"') {
        throw "可选引擎门禁拦截：desktop/package.json 的 backend/bin extraResources 缺少 !ollama.exe 排除规则，ollama.exe 会被塞回安装包。"
    }
    $PackDshRaw = Get-Content (Join-Path $RepoRoot "scripts\release\pack_dsh_runtime.py") -Raw -Encoding UTF8
    if ($PackDshRaw -notmatch 'libreoffice-kit-wasm') {
        throw "可选引擎门禁拦截：pack_dsh_runtime.py 缺少 libreoffice-kit-wasm 排除规则，约 145MB 文档预览引擎会被塞回 DSH 单包。"
    }
    $OptionalEnginesPy = Join-Path $RepoRoot "backend\app\services\optional_engines.py"
    if (-not (Test-Path $OptionalEnginesPy)) {
        throw "可选引擎门禁拦截：缺少 backend/app/services/optional_engines.py 下载服务，瘦身后用户将无处下载引擎。"
    }
    Write-Host "[release] 可选引擎瘦身门禁通过：ollama.exe / LibreOffice WASM 不随包内置，首次安装勾选或设置页一键下载。" -ForegroundColor Cyan
}

# 1. 读取并严格校验版本号（必须为纯 X.Y.Z，禁止带 v 前缀）
$rawPkgOrig = Get-Content $DesktopPkgPath -Raw -Encoding UTF8
$pkgJson = $rawPkgOrig | ConvertFrom-Json
$TargetVersion = if ($Version) { $Version.Trim() } else { [string]$pkgJson.version }
if ($TargetVersion -notmatch '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$') {
    throw "版本号格式非法：'$TargetVersion'。必须为无前导零的纯语义化版本 X.Y.Z（不要带 v 前缀，例如 1.0.35）。"
}

# 防撞号门禁：非 -ForceOverwrite 且非 -UploadOnly 时，校验目标版本必须高于 GitHub 最新 tag 且不覆盖已有 tag
if (-not $ForceOverwrite -and -not $UploadOnly) {
    $ghHeaders = @{
        "Authorization"        = "Bearer $env:GH_TOKEN"
        "Accept"               = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent"           = "libai-release-script"
    }
    try {
        $latestRel = Invoke-RestMethod -Uri "https://api.github.com/repos/PEA173/libai/releases/latest" -Headers $ghHeaders -TimeoutSec 15
        $latestVerStr = ([string]$latestRel.tag_name) -replace '^v', ''
        if ($latestVerStr -match '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$') {
            if ([version]$TargetVersion -le [version]$latestVerStr) {
                throw "版本门禁拦截：目标版本 v$TargetVersion 未高于当前最新线上版本 v$latestVerStr。若确需覆盖同一版本，请显式传入 -ForceOverwrite。"
            }
        }
    } catch {
        if ($_.Exception.Message -like "版本门禁拦截*") { throw }
        $statusCode = $_.Exception.Response.StatusCode.value__
        if ($statusCode -ne 404) {
            throw "版本门禁拦截：无法连接 GitHub 校验最新版本号（HTTP $statusCode / $($_.Exception.Message)）。为防撞号已中止，如需强制继续请传入 -ForceOverwrite。"
        }
    }
    try {
        $null = Invoke-RestMethod -Uri "https://api.github.com/repos/PEA173/libai/git/ref/tags/v$TargetVersion" -Headers $ghHeaders -TimeoutSec 15
        throw "版本门禁拦截：GitHub 上已存在 git tag v$TargetVersion。若确需覆盖重传，请显式传入 -ForceOverwrite。"
    } catch {
        if ($_.Exception.Message -like "版本门禁拦截*") { throw }
        $statusCode = $_.Exception.Response.StatusCode.value__
        if ($statusCode -ne 404) {
            throw "版本门禁拦截：无法校验 tag v$TargetVersion 唯一性（HTTP $statusCode / $($_.Exception.Message)）。如需强制继续请传入 -ForceOverwrite。"
        }
    }
}

$pkgModified = $false
if ($pkgJson.version -ne $TargetVersion) {
    $updatedPkg = [regex]::Replace($rawPkgOrig, '("version"\s*:\s*)"[^"]+"', "`$1`"$TargetVersion`"", 1)
    [System.IO.File]::WriteAllText($DesktopPkgPath, $updatedPkg, (New-Object System.Text.UTF8Encoding($false)))
    $pkgModified = $true
    Write-Host "[release] desktop/package.json 版本号已更新为 $TargetVersion" -ForegroundColor Cyan
}
Write-Host "[release] 目标发布版本: v$TargetVersion" -ForegroundColor Green

try {
if (-not $UploadOnly) {
    # 2. 构建前端
    if (-not $SkipFrontend) {
        Write-Host "[release] 1/4 构建前端 (ui-frontend)..." -ForegroundColor Cyan
        Push-Location (Join-Path $RepoRoot "ui-frontend")
        try {
            npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw "前端构建失败 (exit $LASTEXITCODE)" }
        } finally { Pop-Location }
    } else {
        Write-Host "[release] 1/4 跳过前端构建 (-SkipFrontend)" -ForegroundColor Yellow
    }

    # 3. 打包后端 PyInstaller 可执行文件 + DSH 瘦身单包
    if (-not $SkipBackend) {
        Write-Host "[release] 2/4 校验并应用 DSH P-09 实时流式补丁..." -ForegroundColor Cyan
        & $PythonExe (Join-Path $RepoRoot "scripts\release\patch_dsh_json_stream.py")
        if ($LASTEXITCODE -ne 0) { throw "DSH P-09 实时流式补丁校验失败 (exit $LASTEXITCODE)" }
        Write-Host "[release] 2/4 打包 DSH 瘦身单包 (dsh-runtime.tar + sha256)..." -ForegroundColor Cyan
        & $PythonExe (Join-Path $RepoRoot "scripts\release\pack_dsh_runtime.py")
        if ($LASTEXITCODE -ne 0) { throw "DSH 单包生成失败 (exit $LASTEXITCODE)" }
        Write-Host "[release] 2/4 打包后端 (PyInstaller libai-backend.exe)..." -ForegroundColor Cyan
        Push-Location (Join-Path $RepoRoot "backend")
        try {
            & $PythonExe -m PyInstaller --noconfirm --distpath dist_pkg --workpath build_pkg libai-backend.spec
            if ($LASTEXITCODE -ne 0) { throw "后端 PyInstaller 打包失败 (exit $LASTEXITCODE)" }
        } finally { Pop-Location }
    } else {
        Write-Host "[release] 2/4 跳过后端构建 (-SkipBackend)" -ForegroundColor Yellow
    }

    # 4. 封装 Electron NSIS 安装包（前置门禁：确保 DSH 单包与校验文件就绪）
    $DshBundleDir = Join-Path $RepoRoot "backend\dist_dsh_bundle"
    if (-not (Test-Path (Join-Path $DshBundleDir "dsh-runtime.tar")) -or -not (Test-Path (Join-Path $DshBundleDir "dsh-runtime.sha256"))) {
        throw "缺少 DSH 瘦身单包 ($DshBundleDir\dsh-runtime.tar/.sha256)，请先不带 -SkipBackend 生成后再打包！"
    }
    Write-Host "[release] 3/4 封装 Windows 安装包 (electron-builder)..." -ForegroundColor Cyan
    Push-Location (Join-Path $RepoRoot "desktop")
    try {
        npx.cmd electron-builder --win --publish never
        if ($LASTEXITCODE -ne 0) { throw "electron-builder 打包失败 (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
} else {
    Write-Host "[release] -UploadOnly：跳过构建，直接上传已有安装包" -ForegroundColor Yellow
}

# 5. 生成 latest.yml 并上传私有 GitHub Releases
Write-Host "[release] 4/4 上传 v$TargetVersion 至私有 GitHub Releases..." -ForegroundColor Cyan
$env:RELEASE_VERSION = $TargetVersion
if ($Notes) { $env:RELEASE_NOTES = $Notes }
if ($NotesFile) { $env:RELEASE_NOTES_FILE = $NotesFile }
if ($DeleteTags) { $env:DELETE_TAGS = $DeleteTags }

Push-Location $RepoRoot
try {
    if (-not $SkipSourceSync) {
        Write-Host "[release] 同步脱敏完整源码至 GitHub (PEA173/libai)..." -ForegroundColor Cyan
        & $PythonExe $SyncSourceScript -m "chore: release v$TargetVersion source"
        if ($LASTEXITCODE -ne 0) { throw "源码脱敏扫描或同步失败 (exit $LASTEXITCODE)" }
    } else {
        Write-Host "[release] 跳过源码同步 (-SkipSourceSync)" -ForegroundColor Yellow
    }

    & $PythonExe $PublishScript
    if ($LASTEXITCODE -ne 0) { throw "GitHub Release 上传失败 (exit $LASTEXITCODE)" }
} finally { Pop-Location }
} catch {
    if ($pkgModified) {
        [System.IO.File]::WriteAllText($DesktopPkgPath, $rawPkgOrig, (New-Object System.Text.UTF8Encoding($false)))
        Write-Host "[release] 检测到失败，已自动回滚 desktop/package.json 版本号。" -ForegroundColor Yellow
    }
    throw
}
