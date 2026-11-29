#!/usr/bin/env bash
# AlphaPulse macOS / Linux 桌面端一键打包脚本（输出 .dmg / .app / .AppImage / .deb）
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "[AlphaPulse Desktop] 1/3 检查并同步后端运行环境..."
(cd "$REPO_ROOT/backend" && uv sync)

echo "[AlphaPulse Desktop] 2/3 安装前端与桌面端依赖..."
if command -v fnm >/dev/null 2>&1; then
  eval "$(fnm env --shell bash)"
fi
(cd "$REPO_ROOT/frontend" && { command -v fnm >/dev/null 2>&1 && fnm use || true; } && { [ -d node_modules ] || npm ci; })

echo "[AlphaPulse Desktop] 3/3 编译前端产物并打包原生桌面客户端..."
cd "$REPO_ROOT/desktop"
[ -d node_modules ] || npm install
npm run build

echo "[AlphaPulse Desktop] 打包完成！安装包位于：desktop/src-tauri/target/release/bundle/"
