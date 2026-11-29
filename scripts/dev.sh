#!/usr/bin/env bash
# AlphaPulse macOS/Linux 本地一键启动脚本（后端 uv + Python 3.12，前端 fnm + Node 24 LTS）
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "[AlphaPulse] 同步后端 Python 3.12 依赖 (uv)..."
(cd "$REPO_ROOT/backend" && uv sync)

echo "[AlphaPulse] 切换前端 Node 版本 (fnm)..."
eval "$(fnm env --shell bash)"
(cd "$REPO_ROOT/frontend" && fnm use && { [ -d node_modules ] || npm install; })

echo "[AlphaPulse] 启动后端 (18000) 与前端看板 (15173)..."
(cd "$REPO_ROOT/backend" && uv run alphapulse --reload) &
BACK_PID=$!
trap 'kill $BACK_PID 2>/dev/null || true' EXIT

cd "$REPO_ROOT/frontend"
fnm use
npm run dev
