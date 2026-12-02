# ============================================================
# 梨最好食小说创作软件 - 纯净绿色免安装便携版打包脚本 (Task 14.3)
# ============================================================
param(
    [switch]$SkipBuild,
    [switch]$SkipZip,
    [string]$OutputDir = "release\lizuihaoshi-portable"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $projectRoot) { $projectRoot = Get-Location }

Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "   梨最好食小说创作软件 - 便携版打包构建工具 (v1.0)   " -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan

# 1. 质量门禁与预构建检查
Write-Host "`n[1/5] 执行全栈质量门禁复核..." -ForegroundColor Yellow

Write-Host "  -> 检查视觉令牌 (verify_style.py)..." -ForegroundColor Gray
python "$projectRoot\verify_style.py"
if ($LASTEXITCODE -ne 0) { throw "verify_style.py 未通过，打包终止！" }

Write-Host "  -> 检查业务逻辑 (verify_logic.py --offline)..." -ForegroundColor Gray
python "$projectRoot\verify_logic.py" --offline
if ($LASTEXITCODE -ne 0) { throw "verify_logic.py 未通过，打包终止！" }

Write-Host "  -> 检查界面文案规范 (verify_ui_copy.py)..." -ForegroundColor Gray
python "$projectRoot\verify_ui_copy.py"
if ($LASTEXITCODE -ne 0) { throw "verify_ui_copy.py 未通过，打包终止！" }

Write-Host "  -> 检查前端 TypeScript 类型系统 (tsc --noEmit)..." -ForegroundColor Gray
Push-Location "$projectRoot\ui-frontend"
try {
    .\node_modules\.bin\tsc.cmd --noEmit
    if ($LASTEXITCODE -ne 0) { throw "tsc --noEmit 存在类型错误，打包终止！" }
} finally {
    Pop-Location
}
Write-Host "  [OK] 所有质量门禁 100% 通过！" -ForegroundColor Green

# 2. 前端生产静态资产编译
Write-Host "`n[2/5] 编译前端生产静态工程 (Vite production build)..." -ForegroundColor Yellow
$distPath = Join-Path $projectRoot "ui-frontend\dist"
if (-not $SkipBuild -or -not (Test-Path $distPath)) {
    Push-Location "$projectRoot\ui-frontend"
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "前端生产构建失败！" }
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path "$distPath\index.html")) {
    throw "未找到构建产物 $distPath\index.html！"
}
Write-Host "  [OK] 前端静态资源就绪 (dist 包含完整 index.html 与 precompressed 资产)！" -ForegroundColor Green

# 3. 编排便携包目录结构
Write-Host "`n[3/5] 编排便携包目录清单与依赖装配..." -ForegroundColor Yellow
$targetRelease = Join-Path $projectRoot $OutputDir
if (Test-Path $targetRelease) {
    Remove-Item -Recurse -Force $targetRelease
}
New-Item -ItemType Directory -Path $targetRelease -Force | Out-Null

# 拷贝核心目录
$copyItems = @(
    @{ Src = "backend\app"; Dest = "$targetRelease\backend\app" },
    @{ Src = "backend\requirements.txt"; Dest = "$targetRelease\backend\requirements.txt" },
    @{ Src = "ui-frontend\dist"; Dest = "$targetRelease\ui-frontend\dist" },
    @{ Src = "skills"; Dest = "$targetRelease\skills" },
    @{ Src = "templates"; Dest = "$targetRelease\templates" },
    @{ Src = "desktop"; Dest = "$targetRelease\desktop" },
    @{ Src = "start-all.ps1"; Dest = "$targetRelease\start-all.ps1" },
    @{ Src = "start-redis.ps1"; Dest = "$targetRelease\start-redis.ps1" },
    @{ Src = "一键启动.bat"; Dest = "$targetRelease\一键启动.bat" },
    @{ Src = "一键停止.bat"; Dest = "$targetRelease\一键停止.bat" }
)

foreach ($item in $copyItems) {
    $srcFullPath = Join-Path $projectRoot $item.Src
    if (Test-Path $srcFullPath) {
        Write-Host "  -> 复制 $($item.Src) -> $($item.Dest)..." -ForegroundColor Gray
        $parentDest = Split-Path -Parent $item.Dest
        if (-not (Test-Path $parentDest)) { New-Item -ItemType Directory -Path $parentDest -Force | Out-Null }
        Copy-Item -Path $srcFullPath -Destination $item.Dest -Recurse -Force
    }
}

# 清理冗余开发与缓存文件，确保便携包极致纯净
Write-Host "  -> 清理便携包内的冗余缓存与临时日志..." -ForegroundColor Gray
Get-ChildItem -Path $targetRelease -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path $targetRelease -Recurse -Directory -Filter ".pytest_cache" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path "$targetRelease\desktop" -Filter "_shell.log" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path "$targetRelease\desktop" -Directory -Filter "tests" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path "$targetRelease\desktop" -Directory -Filter "fixtures" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# 确保本地数据库存储目录存在
$dataDir = Join-Path $targetRelease "backend\data"
if (-not (Test-Path $dataDir)) {
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
    Set-Content -Path (Join-Path $dataDir ".gitkeep") -Value "" -Encoding UTF8
}

# 4. 生成便携免配置启动入口与说明
Write-Host "`n[4/5] 固化启动器与用户说明文档..." -ForegroundColor Yellow
$readmeContent = @"
========================================================================
梨最好食小说创作软件 - 便携版使用指南
========================================================================

【快速启动】
双击运行本目录下的「一键启动.bat」即可自动拉起所有服务并在前台呈现创作工作台。

【服务说明】
- 创作工作台: http://localhost:5200（或主窗口直接呈现）
- 后端数据引擎: http://127.0.0.1:8000
- 内置技能库: skills/ 目录已包含全部创作辅助提示词与世界观设定规范

【退出与安全】
双击「一键停止.bat」可一键优雅关闭后台服务。
小说章节与大纲数据保存在本地数据库中，安全无泄露。

祝您创作愉快！
========================================================================
"@
Set-Content -Path (Join-Path $targetRelease "使用说明.txt") -Value $readmeContent -Encoding UTF8

# 5. 封包为发布 Zip 归档
if (-not $SkipZip) {
    Write-Host "`n[5/5] 生成绿色免安装 Zip 归档..." -ForegroundColor Yellow
    $zipTarget = Join-Path $projectRoot "release\lizuihaoshi-portable.zip"
    if (Test-Path $zipTarget) { Remove-Item -Force $zipTarget }
    Compress-Archive -Path "$targetRelease\*" -DestinationPath $zipTarget -Force
    Write-Host "  [OK] 归档已生成: $zipTarget" -ForegroundColor Green
}

Write-Host "`n========================================================" -ForegroundColor Cyan
Write-Host "   便携版打包构建顺利完成！输出路径: $OutputDir   " -ForegroundColor Green
Write-Host "========================================================" -ForegroundColor Cyan
