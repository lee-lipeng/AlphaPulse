# Web 部署与数据管理

[项目首页](../README.md) · [桌面端](../desktop/README.md) · [业务接口](AI_OPERATIONS.md)

个人电脑可以直接使用桌面端。需要通过浏览器访问时，可选 Compose 或单进程托管。两种方式使用同一套后端，一个数据目录只启动一个主服务。

## Docker Compose

在仓库根目录准备 `.env.v1`。首次部署从 [.env.example](../.env.example) 复制，已有配置请保留。

```sh
cp -n .env.example .env.v1
```

Compose 由 Nginx 转发页面请求。先在 `.env.v1` 中设置独立的 `ALPHAPULSE_UI_KEY`，浏览器提示时录入。需要向外部客户端提供只读接口时，另设 `ALPHAPULSE_EXTERNAL_API_KEY`。两者必须不同。启用外部密钥后，工作台同时需要这两种密钥。

```sh
docker compose --env-file .env.v1 up -d --build
docker compose --env-file .env.v1 ps
curl -fsS http://127.0.0.1:15173/api/v1/system/health
```

打开 [本机工作台](http://127.0.0.1:15173)。健康接口返回 `status=ok` 后，再从页面确认个人数据和任务中心可访问。默认只在宿主机环回地址上开放端口。

| 需要调整 | 配置 |
| --- | --- |
| Web 入口 | `ALPHAPULSE_WEB_BIND_HOST` 和 `ALPHAPULSE_WEB_PORT`，默认 `127.0.0.1:15173` |
| 后端宿主机端口 | `ALPHAPULSE_BACKEND_BIND_PORT`，默认 `18000`。容器内部端口保持不变 |
| 宿主机数据卷 | `ALPHAPULSE_V1_DATA_VOLUME`，默认仓库下的 `data-v1/` |
| 来源与通知链接 | `ALPHAPULSE_CORS_ORIGINS` 使用 JSON 数组，`ALPHAPULSE_WEB_BASE_URL` 填实际访问地址 |
| 自动补齐 | `ALPHAPULSE_AUTO_SYNC_ENABLED` 控制启动及定时补数，不影响手动发起任务 |

配置变更后重新执行启动命令。查看日志用 `docker compose --env-file .env.v1 logs --tail 100 backend frontend`。停止用 `docker compose --env-file .env.v1 stop`。保留配置卷，避免丢失本地主密钥。

离线部署可在相同目标架构的机器上执行 `docker compose --env-file .env.v1 build`，再用 `docker save -o alphapulse.tar alphapulse-backend:latest alphapulse-frontend:latest` 导出两个镜像。目标机准备相同的 [Compose 文件](../docker-compose.yml) 和本机配置后，执行 `docker load -i alphapulse.tar` 及 `docker compose --env-file .env.v1 up -d --no-build`。镜像不包含个人数据。

## 单进程托管

安装 Python 3.12、uv 和项目指定的 Node.js 后，从仓库根目录在 POSIX 终端运行以下命令。

```sh
(cd frontend && npm ci && npm run build)
cd backend
ALPHAPULSE_ENV=production ALPHAPULSE_STATIC_DIR=../frontend/dist \
  uv run --locked --no-dev --python 3.12 alphapulse --host 127.0.0.1 --port 18000
```

浏览器直接打开 [本机服务](http://127.0.0.1:18000)。如需文件配置，后端从启动工作目录读取 `.env.v1`，以上命令对应 `backend/.env.v1`。开发模式的前后端分开运行，见[首页](../README.md#快速开始)。

## 数据目录

| 运行方式 | 业务与行情数据 | 配置与凭据 | 用户插件 |
| --- | --- | --- | --- |
| 桌面端 | `~/.alphapulse-v1/data/` | `~/.alphapulse-v1/` | `~/.alphapulse-v1/plugins/` |
| 源码运行 | 仓库下的 `data-v1/` | `~/.alphapulse-v1/` | `~/.alphapulse-v1/plugins/` |
| Compose | 宿主机 `./data-v1/` 挂载至 `/app/data` | 命名卷 `alphapulse_v1_home` 挂载至 `/app/home` | `./plugins-v1/` 挂载至 `/app/plugins` |

- **路径覆盖**　进程分别读取 `ALPHAPULSE_V1_DATA_DIR`、`ALPHAPULSE_V1_HOME_DIR` 和 `ALPHAPULSE_V1_PLUGINS_DIR`。隔离测试时三项一起指定。Compose 的容器内路径由服务配置设置。
- **默认存储**　SQLite 业务库为 `alphapulse-v1.db`，DuckDB 行情库和 Parquet 归档位于 `lake-v1/`。文件未做整库加密。配置目录中的 `.master-v1.key` 用于解密受保护的凭据，模型配置保存在 `llm-v1.json`。
- **PostgreSQL**　通过 `ALPHAPULSE_V1_DATABASE_URL` 指定 `postgresql+asyncpg` 连接。账号的有效搜索路径只指向一个专用且非 `public` 的 schema，首次初始化时须为空。一个 schema 同时只允许一个主服务。行情库仍在本地。
- **个人备份**　在设置页导出带独立口令的 `.apbak`。它只包含[允许备份的业务字段](../backend/app/core/backup.py)，不含行情、凭据、审批会话和后台作业。合并保留本机同键记录，覆盖仅替换清单范围内的数据。还原失败会回滚。
- **完整备份**　停止服务后复制数据目录、配置目录和用户插件。使用 PostgreSQL 时另行备份对应数据库。密钥与密文分开保护，勿将个人数据、配置或备份提交到仓库。

### 历史成交价补数

组合回测使用复权 K 线生成信号，使用独立的不复权行情模拟成交、股数、现金、止损与持仓估值。若回测提示缺少不复权成交价，先停止使用同一数据目录的服务，在 `backend/` 下按需补录目标证券和已结束交易日的数据：

```sh
uv run --locked alphapulse backfill-execution 600519.SH 000858.SZ --start 2014-01-01 --end 2014-12-31
```

该命令仅写入独立成交行情表，不覆盖图表 K 线数据。

## 远程访问与排障

工作台按单用户设计。远程访问应使用受信网络或带认证的 HTTPS 反向代理，覆盖页面、API 和 WebSocket。代理需转发 `/ws/` 升级请求，并为 `/api/` 的事件流关闭响应缓冲。可参考[随包 Nginx 配置](../frontend/nginx.conf)。

| 现象 | 优先检查 |
| --- | --- |
| 健康检查成功，业务请求返回 401 | 检查 API 密钥是否与服务配置匹配 |
| 私有数据或审批请求返回 403 | 检查交互密钥、页面来源和当前标签页的会话 |
| 助手输出延迟或行情连接中断 | 检查代理缓冲、读取超时及 WebSocket 升级头 |
| 备份上传返回 413 | 检查各层代理的请求体上限，随包 Nginx 默认限制为 20 MiB |
| 主服务无法启动 | 排查端口占用、数据目录写权限、数据库锁和 schema 配置 |
