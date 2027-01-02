#!/usr/bin/env bash
# AlphaPulse macOS/Linux 本地一键启动脚本（后端 uv + Python 3.12，前端 fnm + Node 24 LTS）
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

uv run --python 3.12 "$REPO_ROOT/scripts/sync-version.py"
echo "[AlphaPulse] 同步后端 Python 3.12 依赖 (uv)..."
(cd "$REPO_ROOT/backend" && uv sync)

echo "[AlphaPulse] 检查前端 Node 环境与依赖..."
if command -v fnm >/dev/null 2>&1; then
  eval "$(fnm env --shell bash)"
fi
(cd "$REPO_ROOT/frontend" && { command -v fnm >/dev/null 2>&1 && fnm use --install-if-missing || true; } && { [ -d node_modules ] || npm ci; })

echo "[AlphaPulse] 启动后端与前端看板，请以服务输出的地址为准..."
(cd "$REPO_ROOT/backend" && uv run alphapulse --reload) &
BACK_PID=$!
trap 'kill $BACK_PID 2>/dev/null || true' EXIT

cd "$REPO_ROOT/frontend"
if command -v fnm >/dev/null 2>&1; then
  fnm use
fi
npm run dev
