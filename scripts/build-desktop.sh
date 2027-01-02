#!/usr/bin/env bash
# [实验性 / 未在 macOS & Linux 实机验证] AlphaPulse macOS / Linux 桌面端源码构建参考脚本
# macOS 打包前需先在 desktop/ 目录运行 `npx tauri icon src-tauri/icons/icon.png` 补齐 .icns 图标
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

for cmd in uv npm cargo; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "错误：未检测到必需构建工具 '$cmd'，请先安装后再执行打包（参见 desktop/README.md）。" >&2
    exit 1
  fi
done

uv run --python 3.12 "$REPO_ROOT/scripts/sync-version.py"
echo "[AlphaPulse Desktop] 1/4 检查并同步后端运行环境..."
(cd "$REPO_ROOT/backend" && uv sync --locked)

echo "[AlphaPulse Desktop] 2/4 组装全量独立后端运行时（内嵌 CPython 3.12 + 生产依赖 + 官方插件）..."
uv run --project "$REPO_ROOT/backend" python "$REPO_ROOT/scripts/bundle-backend.py" "$@"

echo "[AlphaPulse Desktop] 3/4 安装前端与桌面端依赖..."
if command -v fnm >/dev/null 2>&1; then
  eval "$(fnm env --shell bash)"
fi
(cd "$REPO_ROOT/frontend" && { command -v fnm >/dev/null 2>&1 && fnm use --install-if-missing || true; } && { [ -d node_modules ] || npm ci; })

echo "[AlphaPulse Desktop] 4/4 编译前端产物并打包全量一体原生桌面客户端..."
cd "$REPO_ROOT/desktop"
if [ ! -d node_modules ]; then
  if [ -f package-lock.json ]; then npm ci; else npm install; fi
fi
npx tauri build

echo "[AlphaPulse Desktop] 全量一体打包完成！安装包位于：desktop/src-tauri/target/release/bundle/"
