<#
.SYNOPSIS
    AlphaPulse Windows 本地一键启动脚本（后端 uv + Python 3.12，前端 fnm + Node 24 LTS）。
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "[AlphaPulse] 检查并同步后端 Python 3.12 环境 (uv)..." -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
uv sync
Pop-Location

Write-Host "[AlphaPulse] 切换前端 Node 版本 (fnm) 并检查依赖..." -ForegroundColor Cyan
Push-Location "$RepoRoot\frontend"
fnm env --use-on-cd --shell powershell | Out-String | Invoke-Expression
fnm use
if (-not (Test-Path "node_modules")) {
    npm install
}
Pop-Location

Write-Host "[AlphaPulse] 启动后端 (http://127.0.0.1:18000) 与前端看板 (http://127.0.0.1:15173)..." -ForegroundColor Green
Start-Process pwsh -ArgumentList "-NoExit", "-Command", "Set-Location '$RepoRoot\backend'; uv run alphapulse --reload"
Start-Process pwsh -ArgumentList "-NoExit", "-Command", "Set-Location '$RepoRoot\frontend'; fnm env --shell powershell | Out-String | Invoke-Expression; fnm use; npm run dev"
