<#
.SYNOPSIS
    AlphaPulse Windows 桌面端一键打包脚本（输出 .msi 与 .exe 安装包）。
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "[AlphaPulse Desktop] 1/3 检查并同步后端运行环境..." -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
uv sync
Pop-Location

Write-Host "[AlphaPulse Desktop] 2/3 安装前端与桌面端依赖..." -ForegroundColor Cyan
Push-Location "$RepoRoot\frontend"
if (Get-Command fnm -ErrorAction SilentlyContinue) {
    fnm env --use-on-cd --shell powershell | Out-String | Invoke-Expression
    fnm use
}
if (-not (Test-Path "node_modules")) { npm ci }
Pop-Location

Push-Location "$RepoRoot\desktop"
if (-not (Test-Path "node_modules")) { npm install }

Write-Host "[AlphaPulse Desktop] 3/3 编译前端产物并打包 Windows 桌面客户端..." -ForegroundColor Green
npm run build
Pop-Location

Write-Host "[AlphaPulse Desktop] 打包完成！安装包位于：desktop\src-tauri\target\release\bundle\" -ForegroundColor Green
