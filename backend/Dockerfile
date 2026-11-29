# AlphaPulse 后端生产镜像（Python 3.12 + uv + 非 root 用户运行 + 内置健康探针）
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app/backend

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/app ./app
RUN uv sync --frozen --no-dev


FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PATH="/app/backend/.venv/bin:${PATH}" \
    ALPHAPULSE_ENV=production \
    ALPHAPULSE_HOST=0.0.0.0 \
    ALPHAPULSE_PORT=18000 \
    ALPHAPULSE_DATA_DIR=/app/data \
    ALPHAPULSE_PLUGINS_DIR=/app/plugins \
    ALPHAPULSE_HOME_DIR=/app/home

RUN apt-get update && apt-get install -y --no-install-recommends tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system alphapulse \
    && useradd --system --gid alphapulse --create-home alphapulse

WORKDIR /app/backend

COPY --from=builder --chown=alphapulse:alphapulse /app/backend/.venv /app/backend/.venv
COPY --from=builder --chown=alphapulse:alphapulse /app/backend/app /app/backend/app
COPY --chown=alphapulse:alphapulse plugins /app/plugins

RUN mkdir -p /app/data/lake/parquet /app/home && chown -R alphapulse:alphapulse /app

USER alphapulse

EXPOSE 18000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18000/api/v1/system/health', timeout=4)" || exit 1

# 因内置 APScheduler 定时调度与盘中 24 帧内存环形队列，生产保持单进程运行
CMD ["alphapulse", "--host", "0.0.0.0", "--port", "18000", "--log-level", "info"]
