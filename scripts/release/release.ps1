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

# ============================================================
# 打包漏带门禁（批3，D-02/D-03/D-06/D-08）：旧链路除 DSH 单包/可选引擎/
# 版本号外全是「存在才带、缺失静默跳过」，bin 整目录照单全收、Skip 复用
# 陈旧产物、dist 内容无人校验。以下门禁缺一即 throw，不许打出功能静默
# 消失或版本号新内容旧的包。
# ============================================================

function Get-LatestWriteTime {
    param([string]$Path, [string[]]$Include)
    $files = Get-ChildItem -Path $Path -Recurse -File -Include $Include -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '__pycache__|node_modules' }
    if (-not $files) { return $null }
    return ($files | Measure-Object -Property LastWriteTime -Maximum).Maximum
}

function Assert-FreshArtifact {
    # D-06：-SkipFrontend/-SkipBackend 复用产物必须比源码新，否则是陈旧包。
    param([string]$Name, [string]$ArtifactPath, [string]$SourcePath, [string[]]$Include)
    if (-not (Test-Path $ArtifactPath)) {
        throw "产物新鲜度门禁拦截：$Name 产物不存在（$ArtifactPath），不能 Skip 复用，请去掉 Skip 重新构建。"
    }
    $artifactTime = (Get-Item $ArtifactPath).LastWriteTime
    $sourceTime = Get-LatestWriteTime -Path $SourcePath -Include $Include
    if ($sourceTime -and $artifactTime -lt $sourceTime) {
        throw "产物新鲜度门禁拦截：$Name 产物（$artifactTime）旧于源码最新改动（$sourceTime），Skip 复用会打出旧内容新版本号的包。请去掉 Skip 重新构建。"
    }
    Write-Host "[release] 产物新鲜度门禁通过：$Name 产物 $artifactTime 不旧于源码。" -ForegroundColor Cyan
}

function Assert-BinManifest {
    # D-02：backend/bin 按 BIN_MANIFEST.md 逐文件校验存在+字节数+sha256 前 16。
    # ollama.exe 按可选引擎口径排除随包（extraResources !ollama.exe），不校验；
    # llama-server 全套 DLL 必带，缺失/对不上直接 throw（本地推理/视觉边车全灭不许静默）。
    $manifestPath = Join-Path $RepoRoot "backend\BIN_MANIFEST.md"
    $binDir = Join-Path $RepoRoot "backend\bin"
    if (-not (Test-Path $manifestPath)) {
        throw "bin 门禁拦截：缺少 backend/BIN_MANIFEST.md，无法校验 backend/bin 内容。"
    }
    $problems = @()
    $checked = 0
    foreach ($line in (Get-Content $manifestPath -Encoding UTF8)) {
        if ($line -match '^\|\s*([A-Za-z0-9_.\-]+)\s*\|\s*([0-9,]+)\s*\|\s*([0-9a-f]{16})\s*\|') {
            $name = $Matches[1]
            if ($name -eq 'ollama.exe' -or $name -eq 'README.md') { continue }
            $expectedSize = [int64]($Matches[2] -replace ',', '')
            $expectedSha = $Matches[3]
            $filePath = Join-Path $binDir $name
            if (-not (Test-Path $filePath)) {
                $problems += "$name 缺失"
                continue
            }
            $item = Get-Item $filePath
            if ($item.Length -ne $expectedSize) {
                $problems += "$name 字节数 $($item.Length) 与清单 $expectedSize 不符（换了构建须同步更新 BIN_MANIFEST）"
                continue
            }
            $sha = (Get-FileHash $filePath -Algorithm SHA256).Hash.Substring(0, 16).ToLower()
            if ($sha -ne $expectedSha) {
                $problems += "$name sha256 前缀 $sha 与清单 $expectedSha 不符（与 llama-server 须同批构建）"
                continue
            }
            $checked++
        }
    }
    if ($checked -eq 0) {
        throw "bin 门禁拦截：BIN_MANIFEST.md 未解析到任何文件行，清单格式已变，请先修清单再打包。"
    }
    if ($problems.Count -gt 0) {
        throw ("bin 门禁拦截：backend/bin 与 BIN_MANIFEST 不符（本地模型/视觉引擎会整块不可用）：" + ($problems -join '；'))
    }
    Write-Host "[release] bin 门禁通过：backend/bin $checked 个 llama.cpp 文件与 BIN_MANIFEST 一致（ollama.exe 按可选引擎排除）。" -ForegroundColor Cyan
    # redis/sd-server 不在 BIN_MANIFEST：缺失只醒目警告（sd 有一键下载兜底；
    # redis 缺失缓存/队列降级），不静默。
    if (-not (Test-Path (Join-Path $binDir "redis-server.exe"))) {
        Write-Host "[release] 警告：backend/bin 无 redis-server.exe，本包缓存/队列将降级（健康页会明示）。" -ForegroundColor Red
    }
    if (-not (Test-Path (Join-Path $binDir "sd-server")) -and -not (Test-Path (Join-Path $binDir "sd-server.exe"))) {
        Write-Host "[release] 警告：backend/bin 无 sd-server，本包本地生图靠设置页一键下载引擎。" -ForegroundColor Yellow
    }
}

function Assert-DistContents {
    # D-01/D-03/D-05/D-06：打包后（进 electron-builder 前）校验 dist_pkg
    # 关键文件清单：contracts 五文件、底座合同、skills、lzh-plugin、PUA 种子、
    # app 包内数据、node 运行时。缺一 throw，不许装进安装包才发现。
    $internal = Join-Path $RepoRoot "backend\dist_pkg\libai-backend\_internal"
    if (-not (Test-Path $internal)) {
        throw "dist 清单门禁拦截：后端产物目录不存在（$internal），请先构建后端。"
    }
    $required = @(
        "contracts\identity.md",
        "contracts\persona\identity-core.md",
        "contracts\persona\mao-method.md",
        "contracts\author-work.md",
        "contracts\memory-index.md",
        "contracts\domain\wangwen-cognition.md",
        "config\contracts\assistant_contract.default.md",
        "dsh\lzh-plugin\tool-face.json",
        "dsh\lzh-plugin\cordis.patch.yml",
        "bundled_data\glyph_coordinate_hash_map.json",
        "bundled_data\pua_mapping_dynamic.json",
        "app\data\models-registry-default.json",
        "app\services\dsh_acl_sandbox.mjs",
        "app\reader_v2\extraction\prompts\extraction_system.txt"
    )
    $missing = @()
    foreach ($rel in $required) {
        $full = Join-Path $internal $rel
        if (-not (Test-Path $full) -or (Get-Item $full).Length -eq 0) {
            $missing += $rel
        }
    }
    $skillsDir = Join-Path $internal "skills"
    if (-not (Test-Path $skillsDir) -or -not (Get-ChildItem $skillsDir -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1)) {
        $missing += "skills\（技能目录为空）"
    }
    $yamlCount = (Get-ChildItem (Join-Path $internal "app\llm\prompt\versions") -Recurse -Filter *.yaml -File -ErrorAction SilentlyContinue | Measure-Object).Count
    if ($yamlCount -lt 1) {
        $missing += "app\llm\prompt\versions\*.yaml（llm prompt 版本文件）"
    }
    if (-not (Test-Path (Join-Path $internal "reportlab"))) {
        $missing += "reportlab\（PDF 数据文件）"
    }
    # D-03：node 运行时必须随包（dist 内 playwright driver 或 backend/bin），
    # 否则没装 Node 的用户机器上 DSH 对话底座整块起不来。
    $nodeInDist = Join-Path $internal "playwright\driver\node.exe"
    $nodeInBin = Join-Path $RepoRoot "backend\bin\node.exe"
    if (-not (Test-Path $nodeInDist) -and -not (Test-Path $nodeInBin)) {
        $missing += "playwright\driver\node.exe（node 运行时未随包，DSH 内核靠系统 node 兜底不可靠）"
    }
    if ($missing.Count -gt 0) {
        throw ("dist 清单门禁拦截：后端产物缺关键文件（装进安装包就是功能静默消失）：" + ($missing -join '；'))
    }
    $fileCount = (Get-ChildItem $internal -Recurse -File | Measure-Object).Count
    Write-Host "[release] dist 清单门禁通过：_internal 共 $fileCount 个文件，contracts 五文件/底座合同/skills/lzh-plugin/PUA 种子/app 数据/node 均在位。" -ForegroundColor Cyan
}

function Write-OptionalComponentWarnings {
    # D-04 可选大件缺失醒目警告（spec 内也打；SkipBackend 时 spec 不跑，这里补）。
    if (-not (Test-Path (Join-Path $RepoRoot "backend\config\update_public_key.txt"))) {
        Write-Host "[release] 警告：无热更新验签公钥 backend/config/update_public_key.txt，这包发出去热更新 fail-closed，用户更新不了！" -ForegroundColor Red
    }
    if (-not (Test-Path (Join-Path $RepoRoot "backend\tools\fq_signer"))) {
        Write-Host "[release] 警告：无番茄签名服务 backend/tools/fq_signer，番茄 App 全文签名不可用、下载/拆书降级。" -ForegroundColor Yellow
    }
    $asrDir = Join-Path $RepoRoot "backend\data\asr\sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20"
    if (-not (Test-Path $asrDir)) {
        Write-Host "[release] 警告：无语音模型目录，本包不内置语音模型，用户首次用语音时一键补齐下载。" -ForegroundColor Yellow
    }
}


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

if (-not $UploadOnly) {
    Assert-BinManifest
    Write-OptionalComponentWarnings
}

# 1. 读取并严格校验版本号（必须为纯 X.Y.Z，禁止带 v 前缀）
$rawPkgOrig = Get-Content $DesktopPkgPath -Raw -Encoding UTF8
$pkgJson = $rawPkgOrig | ConvertFrom-Json
$TargetVersion = if ($Version) { $Version.Trim() } else { [string]$pkgJson.version }
if ($TargetVersion -notmatch '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$') {
    throw "版本号格式非法：'$TargetVersion'。必须为无前导零的纯语义化版本 X.Y.Z（不要带 v 前缀，例如 1.0.35）。"
}

# 防撞号门禁：非 -ForceOverwrite 且非 -UploadOnly 时，校验目标版本必须高于 GitHub 最新 tag 且不覆盖已有 tag
# 注：本机 PowerShell 5.1 的 Invoke-RestMethod / curl schannel 连 api.github.com 会被关连接，
# 改走 venv python httpx（publish/sync 同通道已验证可达），防撞号判定逻辑不变。
if (-not $ForceOverwrite -and -not $UploadOnly) {
    $ghCheckPy = @'
import httpx, os, sys
h = {"Authorization": "Bearer " + os.environ.get("GH_TOKEN", ""), "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "libai-release-script"}
try:
    r1 = httpx.get("https://api.github.com/repos/PEA173/libai/releases/latest", headers=h, timeout=15)
    print("LATEST_STATUS", r1.status_code)
    if r1.status_code == 200:
        print("LATEST_TAG", r1.json().get("tag_name", ""))
    r2 = httpx.get("https://api.github.com/repos/PEA173/libai/git/ref/tags/v" + sys.argv[1], headers=h, timeout=15)
    print("TAG_STATUS", r2.status_code)
except Exception as e:
    print("GH_ERROR", type(e).__name__, e)
    sys.exit(2)
'@
    $ghTmp = Join-Path $RepoRoot ".tmp_gh_version_check.py"
    [System.IO.File]::WriteAllText($ghTmp, $ghCheckPy, (New-Object System.Text.UTF8Encoding($false)))
    try {
        $ghOut = & $PythonExe $ghTmp $TargetVersion 2>&1
        $ghExit = $LASTEXITCODE
    } finally { Remove-Item $ghTmp -ErrorAction SilentlyContinue }
    $ghText = ($ghOut | Out-String)
    if ($ghExit -ne 0) {
        throw "版本门禁拦截：无法连接 GitHub 校验最新版本号（$ghText）。为防撞号已中止，如需强制继续请传入 -ForceOverwrite。"
    }
    $latestStatus = if ($ghText -match 'LATEST_STATUS\s+(\d+)') { [int]$Matches[1] } else { 0 }
    $tagStatus = if ($ghText -match 'TAG_STATUS\s+(\d+)') { [int]$Matches[1] } else { 0 }
    if ($latestStatus -eq 200) {
        $latestVerStr = if ($ghText -match 'LATEST_TAG\s+v?([0-9.]+)') { $Matches[1] } else { "" }
        if ($latestVerStr -match '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$') {
            if ([version]$TargetVersion -le [version]$latestVerStr) {
                throw "版本门禁拦截：目标版本 v$TargetVersion 未高于当前最新线上版本 v$latestVerStr。若确需覆盖同一版本，请显式传入 -ForceOverwrite。"
            }
            Write-Host "[release] 版本门禁通过：目标 v$TargetVersion 高于线上最新 v$latestVerStr。" -ForegroundColor Cyan
        }
    } elseif ($latestStatus -ne 404) {
        throw "版本门禁拦截：无法连接 GitHub 校验最新版本号（HTTP $latestStatus）。为防撞号已中止，如需强制继续请传入 -ForceOverwrite。"
    }
    if ($tagStatus -eq 200) {
        throw "版本门禁拦截：GitHub 上已存在 git tag v$TargetVersion。若确需覆盖重传，请显式传入 -ForceOverwrite。"
    } elseif ($tagStatus -ne 404) {
        throw "版本门禁拦截：无法校验 tag v$TargetVersion 唯一性（HTTP $tagStatus）。如需强制继续请传入 -ForceOverwrite。"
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
        Assert-FreshArtifact -Name "前端" -ArtifactPath (Join-Path $RepoRoot "ui-frontend\dist\index.html") -SourcePath (Join-Path $RepoRoot "ui-frontend\src") -Include @("*.ts", "*.tsx", "*.css", "*.html")
    }

    # 3. 打包后端 PyInstaller 可执行文件 + DSH 瘦身单包
    if (-not $SkipBackend) {
        Write-Host "[release] 2/4 依赖清单门禁 (check_deps.py)..." -ForegroundColor Cyan
        & $PythonExe (Join-Path $RepoRoot "scripts\release\check_deps.py")
        if ($LASTEXITCODE -ne 0) { throw "依赖清单门禁未通过 (exit $LASTEXITCODE)：venv 缺必带依赖或代码 import 未登记进 requirements-full.txt，补齐后再打包。" }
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
        Assert-FreshArtifact -Name "后端" -ArtifactPath (Join-Path $RepoRoot "backend\dist_pkg\libai-backend\libai-backend.exe") -SourcePath (Join-Path $RepoRoot "backend\app") -Include @("*.py")
    }

    # 4. 封装 Electron NSIS 安装包（前置门禁：确保 DSH 单包与校验文件就绪）
    $DshBundleDir = Join-Path $RepoRoot "backend\dist_dsh_bundle"
    if (-not (Test-Path (Join-Path $DshBundleDir "dsh-runtime.tar")) -or -not (Test-Path (Join-Path $DshBundleDir "dsh-runtime.sha256"))) {
        throw "缺少 DSH 瘦身单包 ($DshBundleDir\dsh-runtime.tar/.sha256)，请先不带 -SkipBackend 生成后再打包！"
    }
    Assert-DistContents
    if (-not (Test-Path (Join-Path $RepoRoot "ui-frontend\dist\index.html"))) {
        throw "dist 清单门禁拦截：前端产物 ui-frontend/dist/index.html 不存在，请先构建前端。"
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
