#!/usr/bin/env bash
# 协作空间一键验收/演示（v4）：
#   构建前端静态产物 → 写入演示工程与记忆数据 → 启动后端服务
#
# 用法：
#   scripts/accept-workspace-preview.sh                  # 完整流程
#   SKIP_BUILD=1 scripts/accept-workspace-preview.sh     # 已有 frontend/out 时跳过构建
#   PORT=18080 DATA_HOME=/tmp/my-demo scripts/accept-workspace-preview.sh
#
# 打开页面：http://127.0.0.1:${PORT}/desktop/workspace/?projectId=demo-1
# 说明：YULEOSH_AUTH_DISABLED=1 仅用于本机免登录验收；数据默认落在 /tmp，不入仓库。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8080}"
HOST="${HOST:-0.0.0.0}"
DATA_HOME="${DATA_HOME:-/tmp/yuleosh-accept}"

if [ "${SKIP_BUILD:-0}" != "1" ]; then
  if [ ! -d "$ROOT/frontend/node_modules" ]; then
    echo "[1/3] 安装前端依赖"
    (cd "$ROOT/frontend" && npm ci --no-audit --no-fund)
  fi
  echo "[1/3] 构建前端静态产物"
  (cd "$ROOT/frontend" && CODEBUDDY_SAFE_DELETE_ENABLED=0 npm run build)
else
  echo "[1/3] SKIP_BUILD=1，跳过前端构建"
fi

export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
export DATA_HOME OSH_HOME="$DATA_HOME"
export YULEOSH_DB="$DATA_HOME/.yuleosh/store.db"
export YULEOSH_MEMORY_DB="$DATA_HOME/.yuleosh/memory.db"
export YULEOSH_AUTH_DISABLED=1

echo "[2/3] 写入演示数据（幂等）"
python3 "$ROOT/scripts/seed_workspace_demo.py"

echo "[3/3] 启动后端 ${HOST}:${PORT}"
echo "打开: http://127.0.0.1:${PORT}/desktop/workspace/?projectId=demo-1"
export OSH_HOST="$HOST" OSH_PORT="$PORT"
exec python3 -m yuleosh.ui.server
