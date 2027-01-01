# AlphaPulse 后端生产镜像（Python 3.12 + uv + 非 root 用户运行 + 内置健康探针）
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app/backend

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/app ./app
COPY plugins /app/plugins
RUN uv sync --frozen --no-dev


FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PATH="/app/backend/.venv/bin:${PATH}" \
    ALPHAPULSE_ENV=production \
    ALPHAPULSE_HOST=0.0.0.0 \
    ALPHAPULSE_PORT=18000 \
    ALPHAPULSE_V1_DATA_DIR=/app/data \
    ALPHAPULSE_V1_PLUGINS_DIR=/app/plugins \
    ALPHAPULSE_V1_HOME_DIR=/app/home

RUN apt-get update && apt-get install -y --no-install-recommends tzdata ca-certificates gosu \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 alphapulse \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin alphapulse

WORKDIR /app/backend

COPY backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
    && chmod +x /usr/local/bin/docker-entrypoint.sh

COPY --from=builder --chown=alphapulse:alphapulse /app/backend/.venv /app/backend/.venv
COPY --from=builder --chown=alphapulse:alphapulse /app/backend/app /app/backend/app
COPY --chown=alphapulse:alphapulse plugins /app/backend/app/_bundled_plugins

RUN mkdir -p /app/data/lake-v1/parquet /app/home \
    && chown alphapulse:alphapulse /app /app/backend /app/data /app/data/lake-v1 /app/data/lake-v1/parquet /app/home

EXPOSE 18000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18000/api/v1/system/health', timeout=4)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
# 因内置 APScheduler 定时调度与盘中 24 帧内存环形队列，生产保持单进程运行
CMD ["alphapulse", "--host", "0.0.0.0", "--port", "18000", "--log-level", "info"]
