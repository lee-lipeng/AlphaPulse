<#
.SYNOPSIS
    AlphaPulse Windows 桌面端一键打包脚本（输出 .msi 与 .exe 安装包）。
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

foreach ($cmd in @("uv", "npm", "cargo")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "未检测到必需构建工具 '$cmd'，请先安装后再执行打包（参见 desktop/README.md）。"
    }
}

Write-Host "[AlphaPulse Desktop] 1/3 检查并同步后端运行环境..." -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
try {
    uv sync
    if ($LASTEXITCODE -ne 0) { throw "后端 uv sync 失败（退出码 $LASTEXITCODE）" }
} finally {
    Pop-Location
}

# 记录本机工作区后端可执行文件路径至 ~/.alphapulse/backend_bin（不打入安装包），使本机安装版客户端免配置自动拉起
$BackendExe = Join-Path $RepoRoot "backend\.venv\Scripts\alphapulse.exe"
if (Test-Path $BackendExe) {
    $AlphaHome = Join-Path $HOME ".alphapulse"
    New-Item -ItemType Directory -Force -Path $AlphaHome | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $AlphaHome "backend_bin"), $BackendExe)
}

Write-Host "[AlphaPulse Desktop] 2/3 安装前端与桌面端依赖..." -ForegroundColor Cyan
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

Push-Location "$RepoRoot\desktop"
try {
    if (-not (Test-Path "node_modules")) {
        if (Test-Path "package-lock.json") { npm ci } else { npm install }
        if ($LASTEXITCODE -ne 0) { throw "桌面端依赖安装失败（退出码 $LASTEXITCODE）" }
    }

    Write-Host "[AlphaPulse Desktop] 3/3 编译前端产物并打包 Windows 桌面客户端..." -ForegroundColor Green
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "桌面端 Tauri 编译打包失败（退出码 $LASTEXITCODE）" }
} finally {
    Pop-Location
}

Write-Host "[AlphaPulse Desktop] 打包完成！安装包位于：desktop\src-tauri\target\release\bundle\" -ForegroundColor Green
