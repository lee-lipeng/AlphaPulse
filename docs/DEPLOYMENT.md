# 生产环境部署与运维指南

本文档面向准备在本地工作站、私有 Linux 服务器或家庭 NAS 上长期稳定运行 **AlphaPulse** 的用户。

---

## 1. 部署前必读要点

1. **后端保持单进程运行（`workers = 1`）**：
   - AlphaPulse 内置交易日历感知的定时任务（08:35 证券目录刷新、09:19/09:20/09:25 集合竞价定格、09:26 竞价简报、60 秒盘中动态预警、14:45 尾盘信号归档、15:12 全市场落湖、15:20 AI 研报 `T+3/5/10` 复权收益回填、15:25 概念同步、15:35 每日复盘推送）以及盘中 24 帧内存微结构队列。
   - 多进程会造成定时任务重复推送与内存队列分裂，保持默认单进程即可流畅支撑日常使用。
2. **网络直连策略**：
   - 默认 `ALPHAPULSE_HTTP_TRUST_ENV=false`，主动绕开系统代理直连国内财经与交易所接口，防止代理节点引发超时或 403。
   - 若服务器位于公司内网且必须经代理访问公网，请在 `.env` 中显式设置 `ALPHAPULSE_HTTP_TRUST_ENV=true`。
3. **公网访问保护**：
   - 本项目定位为本地优先的个人投研工作台，无内置多租户账号鉴权。如需公网访问，务必在云安全组限制来源 IP，或在 Nginx / Caddy / Tailscale / Cloudflare Tunnel 前置层开启访问控制或 VPN，避免直接裸奔暴露端口。
4. **主机内存、Swap 与磁盘规划**：
   - 正常运行态后端容器约占 `300–500 MiB` 内存、前端容器 `< 10 MiB`；全市场 DuckDB/Parquet 历史数据湖会随交易日逐步增长。
   - 建议宿主机预留至少 **`5 GB` 可用磁盘空间**；在 **`2 GB` 等低配轻量云服务器**（尤其与 MySQL / Redis / 对象存储等混部）上，强烈建议配置至少 **`2 GB` Swap**，防止盘中计算峰值触发 Linux OOM Killer，并优先使用下文 **2.1 节离线导出导入镜像方式** 避免云端本地编译爆内存。

---

## 2. 方式一：Docker Compose 生产双容器部署（推荐）

根目录已提供生产级 [docker-compose.yml](../docker-compose.yml)、[.dockerignore](../.dockerignore)、[backend/Dockerfile](../backend/Dockerfile) 与 [frontend/Dockerfile](../frontend/Dockerfile)：
- **非 root 自适应降权**：后端镜像内置 `docker-entrypoint.sh` 与 `gosu`，启动时自动初始化宿主机挂载卷目录（`/app/data`、`/app/home`）并修复属主权限，随后无缝降权至非 root 用户 `alphapulse (1000:1000)` 单进程运行，在全新 Linux 服务器或 NAS 上无需手动 `chown`；
- **全链路反向代理与安全头**：前端 Nginx 镜像内置 Gzip、静态 Hash 资源强缓存、全路径安全响应头、`20MB` 请求体上限（支持大体积 `.apbak` 加密备份包导入）、Docker 内置 DNS 动态上游解析（避免后端重启换 IP 或未就绪时 Nginx 启动报错）、SSE 流式非缓冲代理与 WebSocket 长连接转发；
- **干净隔离构建**：`.dockerignore` 自动隔离宿主机跨平台 `node_modules`、`desktop/src-tauri/target`、本地数据湖与 `.env`/`.master.key` 敏感文件。

```bash
# 1. 复制并按需编辑环境变量模板
#    公网服务器建议设置 ALPHAPULSE_ENABLE_DOCS=false，
#    并将实际访问地址（如 http://<server-ip>:15173 或正式域名）写入 ALPHAPULSE_WEB_BASE_URL 与 ALPHAPULSE_CORS_ORIGINS
cp .env.example .env

# 2. 构建并后台启动（如当前用户未加入 docker 组，在命令前加 sudo）
docker compose up -d --build

# 3. 查看服务健康状态与日志
docker compose ps
docker compose logs -f backend
```

默认访问地址：`http://<server-ip>:15173`；全链路反代健康检查：`http://127.0.0.1:15173/api/v1/system/health`（本机后端环回探针：`http://127.0.0.1:18000/api/v1/system/health`）。

版本升级与优雅重启（默认配置 `20s` 优雅停机窗口以确保 DuckDB / SQLite 安全落盘）：

```bash
git pull
docker compose up -d --build
```

> 如需前后端分离部署至不同域名，构建前端镜像时可注入 `--build-arg VITE_API_BASE_URL=https://api.example.com`。

### 2.1 低配云服务器 / 网络受限环境：本机构建离线导入部署（零 OOM 推荐）

当目标服务器内存较小（例如 `2 GB` 轻量应用服务器，在云端直接编译 Node/TypeScript 与 Python 易触发 OOM），或服务器直连 `ghcr.io` / Docker Hub 受限时，推荐在**开发机本机构建与目标服务器同架构（通常为 `linux/amd64`）的生产镜像**后直接导入启动：

```bash
# 1. 在开发机本机构建镜像（Apple Silicon 等 ARM 机器部署至 x86_64 服务器时可加 DOCKER_DEFAULT_PLATFORM=linux/amd64）
docker compose build

# 2. 导出并压缩两个生产镜像（压缩后约 350 MB）
docker save alphapulse-backend:latest alphapulse-frontend:latest | gzip > alphapulse-images.tar.gz

# 3. 上传压缩包至云服务器（同时确保远端目录已同步最新 docker-compose.yml、plugins/ 与 .env）
scp alphapulse-images.tar.gz <user>@<server-ip>:/tmp/
```

随后登录云服务器导入镜像并直接启动（**免去云端编译阶段，零额外构建内存与缓存层占用**）：

```bash
cd /path/to/AlphaPulse
docker load -i /tmp/alphapulse-images.tar.gz
rm -f /tmp/alphapulse-images.tar.gz

# 显式使用 --no-build 直接基于已导入镜像启动
docker compose up -d --no-build
docker compose ps
```

---

## 3. 方式二：单进程一体化托管（免 Nginx）

若希望仅用单个后台服务同时提供界面与接口：

```bash
# 1. 构建前端静态文件
cd frontend && npm ci && npm run build

# 2. 启动服务并托管 frontend/dist
cd ../backend
uv sync --frozen --no-dev
ALPHAPULSE_ENV=production \
ALPHAPULSE_STATIC_DIR=../frontend/dist \
ALPHAPULSE_HOST=127.0.0.1 \
ALPHAPULSE_PORT=18000 \
uv run alphapulse --host 127.0.0.1 --port 18000
```

启动后直接访问 `http://127.0.0.1:18000`。

---

## 4. 关键环境变量

完整清单与注释见 [.env.example](../.env.example)：

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `ALPHAPULSE_ENV` | `development` | 生产环境设为 `production`（屏蔽未捕获异常内部堆栈） |
| `ALPHAPULSE_DEBUG` | `false` | 生产环境保持 `false` |
| `ALPHAPULSE_ENABLE_DOCS` | `true` | 公网部署建议设为 `false` 关闭 `/docs` 与 `/openapi.json` |
| `ALPHAPULSE_CORS_ORIGINS` | 本地及桌面端白名单 | 如有自定义域名访问，按 JSON 数组格式加入对应 `https://...` |
| `ALPHAPULSE_WEB_BASE_URL` | `http://127.0.0.1:15173` | 飞书/钉钉/企微推送卡片中的「查看详情」跳转地址 |
| `ALPHAPULSE_DATABASE_URL` | 空（默认本地 SQLite） | 可选切换外部 PostgreSQL 数据库 |
| `ALPHAPULSE_STATIC_DIR` | 空 | 可选指向 `frontend/dist` 启用单进程一体化静态托管 |
| `ALPHAPULSE_AUTO_SYNC_ENABLED` | `true` | 是否启用启动自检与盘后静默数据湖自动补齐同步 |
| `ALPHAPULSE_EXTERNAL_API_KEY` | 空 | 可选开启对外 MCP / Open Tool Gateway (`/api/v1/tools/*`) 的 Bearer / `X-API-Key` 常量时间鉴权 |
| `ALPHAPULSE_WEB_PORT` | `15173` | Docker Compose 宿主机 Web 访问端口映射 |
| `ALPHAPULSE_BACKEND_BIND_PORT` | `18000` | Docker Compose 宿主机本机环回后端调试/MCP 端口映射 |
| `ALPHAPULSE_DATA_VOLUME` | `./data` | Docker Compose 宿主机持久化数据湖目录（NAS 可指向大容量存储卷路径） |

---

## 5. 数据备份与凭据安全

系统提供**界面一键加密备份**与**目录级全量备份**两种方式：

1. **界面一键端到端加密备份（推荐跨机迁移）**：
   - 进入 **「系统配置 → 本地隐私数据加密备份与还原」**，设置口令即可将自选股、模拟持仓、买卖流水、交易错题本、复盘手记、自定义策略与预警规则通过 `PBKDF2-HMAC-SHA256` + `AES-256-GCM` 导出为 `.apbak` 加密包（刻意排除外部 API Key 与通知密钥，支持幂等合并或覆盖还原）。
2. **完整本地目录定期归档**（以下两处目录**严禁提交至 Git 仓库**）：
   - **业务与行情数据目录（`./data` 或 `ALPHAPULSE_DATA_DIR`）**：`alphapulse.db` 与 `lake/` 本地 DuckDB/Parquet 量化数据湖；
   - **用户凭据与 AI 配置目录（`~/.alphapulse` 或 Docker 卷 `alphapulse_home`）**：`.master.key`（本地对称加密主密钥，权限 `0600`，若检测到文件损坏系统将主动阻断报错，绝不静默生成新密钥覆盖旧密文）与 `llm.json`（AI 网关配置）。
3. **安全加固与运维诊断**：
   - **出站 SSRF 防护**：所有通知渠道 Webhook、反代 API Base 与网关探测地址均强制通过私网/回环/云元数据地址校验（仅本地显式回环网关如 Ollama / Magpie 按白名单策略放行）。
   - **脱敏诊断与优雅停机**：可通过 `GET /api/v1/system/diagnostics`（或在「系统设置」页）一键导出自动脱敏的系统健康、数据源熔断、插件加载与数据湖覆盖快照；容器或桌面端退出前可调用 `POST /api/v1/system/shutdown-prepare` 执行 SQLite WAL / DuckDB `CHECKPOINT` 刷盘。

---

## 6. 反向代理与 HTTPS 注意事项

如在外部再套一层主站 Nginx / Caddy 终结 HTTPS：
- 将请求体上限调大（如 `client_max_body_size 20m;`），避免导入大体积 `.apbak` 本地加密备份包或多年交割单时触发 `413 Request Entity Too Large`；
- 对 `/api/` 路径设置 `proxy_buffering off;` 与较长超时（如 `300s`），保障 AI 诊股、每日 AI 复盘与多空辩论流式输出不被缓冲阻塞；
- 对 `/ws/` 路径透传 `Upgrade`、`Connection "upgrade"` 与 `X-Forwarded-Proto $scheme` 头，前端在 `https://` 下会自动切换至 `wss://`。

---

## 7. 常见云端部署故障排查

| 现象 | 常见原因 | 处理方式 |
| :--- | :--- | :--- |
| 执行 `docker compose` 报 `permission denied ... docker.sock` | 当前 Linux 登录用户未加入 `docker` 用户组 | 使用 `sudo docker compose ...`，或执行 `sudo usermod -aG docker $USER` 后重新登录生效 |
| 报 `Out of diskspace` / `no space left on device` | 长期积累的 Docker 构建缓存或 `/var/log/journal`、`/var/log/syslog` 占满系统盘 | 先执行 `docker system df` 与 `df -h /` 定位，使用 `sudo docker builder prune -af`（仅清理无引用构建缓存，不影响运行中容器）与 `sudo journalctl --vacuum-size=100M` 安全释放空间；如磁盘长期吃紧，可在 `.env` 中通过 `ALPHAPULSE_DATA_VOLUME` 将数据湖挂载至独立数据盘 |
| 历史旧镜像启动报 `PermissionError: '/app/data/lake'` | Docker 首次挂载空宿主机目录 `./data` 时自动以 `root:root` 创建，导致旧版镜像非 root 用户无写权限 | 升级至最新仓库代码并重建/重新导入 `alphapulse-backend` 镜像，内置 `docker-entrypoint.sh` 会在启动时自动完成目录赋权并降权运行 |
| 前端容器报 `host not found in upstream "backend"` | 后端容器未正常启动或重启后 IP 变更导致旧版静态 Nginx 校验失败 | 升级至最新版 `frontend/nginx.conf`（已启用 `resolver 127.0.0.11` 动态 DNS 解析），并先通过 `docker logs alphapulse-backend` 排查后端健康状态 |
| `2 GB` 内存服务器构建卡死或容器无故重启（`Exit 137`） | 物理内存耗尽且无 Swap，触发 Linux OOM Killer | 改用 **2.1 节本机构建离线导入方案**，并为服务器配置 `2 GB` Swap：`sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile`（持久化可追加 `/swapfile none swap sw 0 0` 至 `/etc/fstab`） |
