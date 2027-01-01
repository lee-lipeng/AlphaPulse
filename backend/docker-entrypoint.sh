#!/bin/sh
set -eu

DATA_DIR="${ALPHAPULSE_V1_DATA_DIR:-/app/data}"
HOME_DIR="${ALPHAPULSE_V1_HOME_DIR:-/app/home}"

# 默认以 root 进入入口时，自动创建宿主机挂载目录并赋权给非 root 运行用户 alphapulse，随后无缝降权
if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR/lake-v1/parquet" "$HOME_DIR"
    chown -R alphapulse:alphapulse "$DATA_DIR" "$HOME_DIR"
    exec gosu alphapulse "$@"
fi

mkdir -p "$DATA_DIR/lake-v1/parquet" "$HOME_DIR" 2>/dev/null || true
exec "$@"
