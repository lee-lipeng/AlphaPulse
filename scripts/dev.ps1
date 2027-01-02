<#
.SYNOPSIS
    AlphaPulse Windows 本地一键启动脚本（后端 uv + Python 3.12，前端 fnm + Node 24 LTS）。
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

uv run --python 3.12 "$RepoRoot/scripts/sync-version.py"
if ($LASTEXITCODE -ne 0) { throw "应用版本同步失败" }

Write-Host "[AlphaPulse] 检查并同步后端 Python 3.12 环境 (uv)..." -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
try {
    uv sync
    if ($LASTEXITCODE -ne 0) { throw "后端 uv sync 失败（退出码 $LASTEXITCODE）" }
} finally {
    Pop-Location
}

Write-Host "[AlphaPulse] 检查前端 Node 环境与依赖..." -ForegroundColor Cyan
Push-Location "$RepoRoot\frontend"
try {
    if (Get-Command fnm -ErrorAction SilentlyContinue) {
        fnm env --use-on-cd --shell powershell | Out-String | Invoke-Expression
        fnm use --install-if-missing
    }
    if (-not (Test-Path "node_modules")) {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw "前端 npm ci 失败（退出码 $LASTEXITCODE）" }
    }
} finally {
    Pop-Location
}

Write-Host "[AlphaPulse] 启动后端与前端看板，请以服务输出的地址为准..." -ForegroundColor Green
Start-Process pwsh -ArgumentList "-NoExit", "-Command", "Set-Location '$RepoRoot\backend'; uv run alphapulse --reload"
Start-Process pwsh -ArgumentList "-NoExit", "-Command", "Set-Location '$RepoRoot\frontend'; if (Get-Command fnm -ErrorAction SilentlyContinue) { fnm env --shell powershell | Out-String | Invoke-Expression; fnm use }; npm run dev"
