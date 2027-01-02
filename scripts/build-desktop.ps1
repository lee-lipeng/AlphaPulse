<#
.SYNOPSIS
    AlphaPulse Windows 桌面端全量一体打包脚本（内嵌独立 Python 后端与官方插件，输出免 Python 环境的 .msi 与 .exe 安装包）。
#>
param(
    [switch]$ForceBackendBundle
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

foreach ($cmd in @("uv", "npm", "cargo")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "未检测到必需构建工具 '$cmd'，请先安装后再执行打包（参见 desktop/README.md）。"
    }
}

uv run --python 3.12 "$RepoRoot/scripts/sync-version.py"
if ($LASTEXITCODE -ne 0) { throw "应用版本同步失败" }

Write-Host "[AlphaPulse Desktop] 1/4 校验并同步后端依赖..." -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
try {
    uv sync --locked
    if ($LASTEXITCODE -ne 0) { throw "后端 uv sync 失败（退出码 $LASTEXITCODE）" }
} finally {
    Pop-Location
}

Write-Host "[AlphaPulse Desktop] 2/4 组装全量独立后端运行时（内嵌 CPython 3.12 + 生产依赖 + 官方插件）..." -ForegroundColor Cyan
$BundleArgs = @("run", "--locked", "--project", "$RepoRoot\backend", "python", "$RepoRoot\scripts\bundle-backend.py")
if ($ForceBackendBundle) {
    $BundleArgs += "--force"
}
& uv @BundleArgs
if ($LASTEXITCODE -ne 0) { throw "独立后端运行时打包失败（退出码 $LASTEXITCODE）" }

Write-Host "[AlphaPulse Desktop] 3/4 安装前端与桌面端依赖..." -ForegroundColor Cyan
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

    Write-Host "[AlphaPulse Desktop] 4/4 编译前端产物并打包全量一体 Windows 桌面客户端..." -ForegroundColor Green
    npx tauri build
    if ($LASTEXITCODE -ne 0) { throw "桌面端 Tauri 编译打包失败（退出码 $LASTEXITCODE）" }
} finally {
    Pop-Location
}

$BundleDir = Join-Path $RepoRoot 'desktop\src-tauri\target\release\bundle'
$Version = (Get-Content -LiteralPath "$RepoRoot\desktop\src-tauri\tauri.conf.json" -Raw | ConvertFrom-Json).version
# 只对本次构建的两个目标生成校验清单，避免把同目录的历史产物带进发布包。
$Checksums = foreach ($File in @("nsis\AlphaPulse_${Version}_x64-setup.exe", "msi\AlphaPulse_${Version}_x64_zh-CN.msi")) {
    $Hash = Get-FileHash -LiteralPath (Join-Path $BundleDir $File) -Algorithm SHA256
    "$($Hash.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($Hash.Path))"
}
[IO.File]::WriteAllText((Join-Path $BundleDir 'SHA256SUMS.txt'), ($Checksums -join "`n") + "`n", [Text.UTF8Encoding]::new($false))
Write-Host "[AlphaPulse Desktop] 已生成安装包和校验清单 $BundleDir" -ForegroundColor Green
