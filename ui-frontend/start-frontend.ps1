# ui-frontend/start-frontend.ps1 - Vite 前端稳定启动器
$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$frontendDir = $PSScriptRoot
if (-not $frontendDir) { $frontendDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $frontendDir) { $frontendDir = Get-Location }

Set-Location -LiteralPath $frontendDir
$env:VITE_USE_POLLING = "0"

try { $host.UI.RawUI.WindowTitle = '梨最好食 - 前端界面 (Vite :5200)' } catch {}

& npm.cmd run dev
