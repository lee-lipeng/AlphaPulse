# 生产环境部署与运维指南

> [返回项目首页](../README.md) · [Windows 桌面端指南](../desktop/README.md) · [环境变量模板](../.env.example)

本文档面向准备在**本地工作站、私有 Linux 云服务器或家庭 NAS** 上长期稳定运行 **AlphaPulse** 的用户。

**目录**：[部署前必读](#1-部署前必读要点) · [部署方式选型](#2-部署方式选型) · [Docker Compose 部署](#3-方式一docker-compose-双容器部署推荐) · [低配服务器离线导入](#31-低配云服务器--网络受限环境本机构建离线导入) · [单进程一体化托管](#4-方式二单进程一体化托管免-nginx) · [环境变量速查](#5-关键环境变量速查) · [备份与安全](#6-数据备份与凭据安全) · [外部反向代理](#7-外部反向代理与-https-配置) · [故障排查](#8-常见云端部署故障排查)

---

## 1. 部署前必读要点

> [!IMPORTANT]
> **后端必须保持单进程运行（`workers = 1`）**
> AlphaPulse 内置交易日历与跨市场感知的全时段定时调度（`07:20/16:20` 全球宏观同步与每 `2h` 黑天鹅巡检、`08:35` 巨潮证券目录刷新、`08:45` 盘前个人战术简报、`09:15–09:25` 每 10 秒竞价微结构曲线、`09:19/09:20/09:25` 集合竞价三时点定格、`09:26` 竞价简报、盘中每 10 秒高频微观防炸/止损预警、每 15 秒自选股价格检测、每 30 秒四源快讯 S 级催化推送、每 60 秒综合结构风控与板块情绪分时采样、`14:45` 尾盘归档、`15:08` 核心梯队 1m 分时与股性基因归档、`15:25` 概念同步、`15:35` 全市场落湖与每日复盘推送、`15:40` AI 研报回填、`15:42` 快环自进化、`16:05` 期权与中金所落湖、`18:30` 龙虎榜全量落湖与五态席位动力学重算、`19:00` 慢环深度进化）与盘中内存微结构队列。多进程会导致定时推送重复、内存队列分裂及自进化状态不一致，保持默认单进程即可。

> [!WARNING]
> **公网访问保护与安全边界**
> 本项目定位为本地优先的个人投研终端，无内置多租户登录鉴权。如需公网访问，**务必**执行以下加固：
> 1. 在 `.env.v1` 中设置 `ALPHAPULSE_ENABLE_DOCS=false` 关闭 `/docs` 与 `/openapi.json`；
> 2. 在云安全组限制仅放行个人来源 IP，或在外部 Nginx / Caddy / Tailscale / Cloudflare Tunnel 前置层开启访问控制（如 Basic Auth 或 VPN）。

- **硬件与 Swap 规划**：运行态后端容器约占 `300–500 MiB` 内存、前端容器 `< 10 MiB`；全市场 DuckDB/Parquet 历史数据湖会随交易日逐步增长。建议预留 **`>= 5 GB` 可用磁盘**；在 **`2 GB` 等低配轻量云服务器**上，强烈建议配置至少 **`2 GB` Swap** 防 OOM，并采用下方 **3.1 节离线导出导入镜像** 方式部署。
- **国内直连与全球宏观双通道策略**：默认 `ALPHAPULSE_HTTP_TRUST_ENV=false`，主动绕开系统代理直连国内财经/交易所节点，避免代理引发超时或 403；若位于必须经代理出网的企业内网，请在 `.env.v1` 显式设为 `true`。全球宏观海外官方源（FRED / NY Fed / US Treasury / BIS / CFTC / IMF）严格优先无代理直连，如需在受限网络下为海外宏观源单独配置代理或免费 FRED Key，可通过 `ALPHAPULSE_GLOBAL_MACRO_PROXY` / `ALPHAPULSE_FRED_API_KEY`（或在前端「全球宏观 → 网络配置」中加密设置），绝不影响国内行情通道。

---

## 2. 部署方式选型

| 部署方式 | 适用场景 | 内存要求 | 特点 |
| :--- | :--- | :--- | :--- |
| **Docker Compose 标准构建** | 4 GB+ 内存 Linux 服务器 / NAS / 工作站 | `>= 2 GB` 可用 | 一条命令完成编译与双容器启停，内置健康探针与 Nginx 反代 |
| **Docker 离线导入（`--no-build`）** | `2 GB` 低配轻量云服务器 / 无法直连 `ghcr.io` | `>= 512 MB` 可用 | 开发机本机编译后传压缩镜像包，云端零编译内存峰值、杜绝 OOM |
| **单进程一体化托管** | 已有 Python 3.12 环境、希望极简免 Docker | `>= 512 MB` 可用 | 由 FastAPI 直接托管 `frontend/dist`，单端口 `18000` 同时提供页面与 API |

---

## 3. 方式一：Docker Compose 双容器部署（推荐）

仓库根目录已提供生产级 [docker-compose.yml](../docker-compose.yml)、[.dockerignore](../.dockerignore)、[backend/Dockerfile](../backend/Dockerfile) 与 [frontend/Dockerfile](../frontend/Dockerfile)：

- **非 root 自适应降权**：后端镜像内置 [docker-entrypoint.sh](../backend/docker-entrypoint.sh) 与 `gosu`，启动时自动初始化挂载卷目录（`/app/data`、`/app/home`）并修复属主权限，随后降权至非 root 用户 `alphapulse (1000:1000)` 运行，全新 Linux/NAS 无需手动 `chown`。
- **生产级 Nginx 代理**：内置 Gzip、静态 Hash 资源强缓存、全路径安全响应头、`20 MB` 请求体上限（导入更大的备份前请调整代理限制）、Docker 内置 DNS 动态上游解析（`resolver 127.0.0.11`，后端重启换 IP 不报错）、SSE 流式非缓冲代理与 WebSocket 长连接转发。
- **干净构建隔离**：`.dockerignore` 自动排除宿主机跨平台 `node_modules`、`desktop/src-tauri/target`、数据湖及 `.env.v1`/`.master-v1.key` 敏感文件。

```bash
# 1. 复制环境变量模板并按需修改
#    需要远程访问时先配置私有 VPN 或带认证的 HTTPS 反向代理；
#    将实际访问地址写入 ALPHAPULSE_WEB_BASE_URL 与 ALPHAPULSE_CORS_ORIGINS
cp .env.example .env.v1

# 2. 构建并后台启动（如当前用户未加入 docker 组，在命令前加 sudo）
docker compose --env-file .env.v1 up -d --build

# 3. 核验双容器健康状态与启动日志
docker compose --env-file .env.v1 ps
docker compose --env-file .env.v1 logs -f backend
```

默认访问地址：`http://127.0.0.1:15173`。Web 和后端宿主机端口默认仅绑定环回。不要把工作台直接开到公网；隐藏 API 文档或配置 CORS 不能替代身份认证。远程使用时，应在受信网络内访问，或在宿主机上用带认证的 HTTPS 反向代理保护页面和 API（包括 SSE / WebSocket）。健康探针：`http://127.0.0.1:15173/api/v1/system/health`（本机后端：`http://127.0.0.1:18000/api/v1/system/health`）。

日常版本升级（容器默认配置 `20s` 优雅停机窗口，保障 DuckDB / SQLite 安全落盘）：

```bash
git pull
docker compose --env-file .env.v1 up -d --build
```

> [!TIP]
> 如需前后端分离部署至不同域名，构建前端镜像时可注入自定义后端地址：
> `docker build -f frontend/Dockerfile --build-arg VITE_API_BASE_URL=https://api.example.com .`

### 3.1 低配云服务器 / 网络受限环境：本机构建离线导入

当目标服务器物理内存紧张（如 `2 GB` 轻量机且与其他数据库混部，直接在云端编译 Node/Vite/Python 易触发 OOM）或访问 `ghcr.io` / Docker Hub 受限时，推荐在开发机本机编译与服务器同架构（`linux/amd64`）的生产镜像后直接导入：

```bash
# 1. 在开发机本机构建镜像（ARM Mac 部署至 x86_64 服务器时可加 DOCKER_DEFAULT_PLATFORM=linux/amd64）
docker compose --env-file .env.v1 build

# 2. 导出并压缩两个生产镜像（压缩后约 350 MB）
docker save alphapulse-backend:latest alphapulse-frontend:latest | gzip > alphapulse-images.tar.gz

# 3. 上传压缩包至云服务器（同时确保远端目录已同步最新 docker-compose.yml、plugins-v1/ 与 .env.v1）
scp alphapulse-images.tar.gz <user>@<server-ip>:/tmp/
```

登录云服务器导入镜像并直接启动（**免去云端编译阶段，零构建缓存与额外内存消耗**）：

```bash
cd /path/to/AlphaPulse
docker load -i /tmp/alphapulse-images.tar.gz
rm -f /tmp/alphapulse-images.tar.gz

docker compose --env-file .env.v1 up -d --no-build
docker compose --env-file .env.v1 ps
```

---

## 4. 方式二：单进程一体化托管（免 Nginx）

若希望仅通过单个 Python 进程同时提供 Web 界面与后端 API：

```bash
# 1. 构建前端静态产物
cd frontend && npm ci && npm run build

# 2. 启动后端并直接托管 frontend/dist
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

## 5. 关键环境变量速查

完整清单与默认示例见 [.env.example](../.env.example)：

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `ALPHAPULSE_ENV` | `development` | 生产环境设为 `production`（屏蔽未捕获异常内部堆栈） |
| `ALPHAPULSE_DEBUG` | `false` | 生产环境保持 `false` |
| `ALPHAPULSE_ENABLE_DOCS` | `true` | 公网部署建议设为 `false` 关闭 `/docs` 与 `/openapi.json` |
| `ALPHAPULSE_CORS_ORIGINS` | 本地及桌面端白名单 | 自定义 IP / 域名访问时按 JSON 数组格式加入对应来源 |
| `ALPHAPULSE_WEB_BASE_URL` | `http://127.0.0.1:15173` | 飞书/钉钉/企微推送卡片中的「查看详情」外链基址 |
| `ALPHAPULSE_V1_DATABASE_URL` | 空（默认本地 SQLite） | PostgreSQL 连接用户的 search_path 只指向一个专用非 public schema，首次使用须为空 |
| `ALPHAPULSE_STATIC_DIR` | 空 | 可选指向 `frontend/dist` 启用单进程一体化静态托管 |
| `ALPHAPULSE_AUTO_SYNC_ENABLED` | `true` | 是否启用启动自检、盘后静默全市场数据湖自动追赶同步及后台日线/龙虎榜/全球宏观水合 |
| `ALPHAPULSE_GLOBAL_MACRO_PROXY` | 空（默认无代理直连） | 可选独立海外宏观 HTTP/SOCKS 代理地址，仅作用于海外官方宏观源失败回退（也可在「全球宏观」页加密保存） |
| `ALPHAPULSE_FRED_API_KEY` | 空（默认 `fredgraph.csv` 免密直连） | 可选圣路易斯联储免费 FRED API Key（也可在「全球宏观」页加密保存） |
| `ALPHAPULSE_UI_KEY` | 空 | 经反向代理、远程连接或启用外部密钥时，交互会话需要独立密钥。请在设置页录入。详见 [业务操作与 AI 接入](AI_OPERATIONS_V1.md) |
| `ALPHAPULSE_EXTERNAL_API_KEY` | 空 | 可选为工具网关、MCP、插件、备份、数据源、AI 配置、通知自动化、持仓/作战计划/自选/复盘、全球宏观写操作及自进化路由开启 Bearer / `X-API-Key` 鉴权；不是完整的远程用户认证；远程通过 Web 端访问时可在「系统设置 → 远程外部访问密钥（X-API-Key）」填入以自动随 REST/SSE 注入 |
| `ALPHAPULSE_WEB_BIND_HOST` | `127.0.0.1` | Docker Compose 宿主机 Web 绑定地址，默认不对外开放 |
| `ALPHAPULSE_WEB_PORT` | `15173` | Docker Compose 宿主机 Web 访问端口映射 |
| `ALPHAPULSE_BACKEND_BIND_PORT` | `18000` | Docker Compose 宿主机本机环回后端调试/MCP 端口映射 |
| `ALPHAPULSE_V1_DATA_VOLUME` | `./data-v1` | Docker Compose 宿主机持久化数据湖挂载目录（NAS 可指向独立大容量存储卷） |

---

## 6. 数据备份与凭据安全

1. **界面一键端到端加密备份（推荐跨机迁移）**：
   - 进入 **「系统设置 → 数据源与本地数据 → 本地隐私数据加密备份与还原」**，用独立口令导出 `.apbak`。备份包含自选及动态分组、模拟持仓、本金与交割、日志与复盘、策略与回测摘要、告警规则、作战计划、黑名单、席位标签和联盯分组。应用密钥、通知凭据、审批会话、后台任务和行情库不在备份范围内。
   - 仅接受同代备份。合并时保留本机同键记录，覆盖时只替换清单中的业务数据。还原前校验清单和字段，写入失败会回滚整个事务。未压缩数据上限为 64 MiB，代理还需允许实际上传的 JSON 请求体。
2. **目录级全量定期归档**（以下两处**严禁提交至 Git**）：
   - **业务与行情数据湖（`./data-v1` 或 `ALPHAPULSE_V1_DATA_VOLUME`）**：`alphapulse-v1.db` 与 `lake-v1/` DuckDB/Parquet 量化数据湖；
   - **用户凭据与 AI 配置（`~/.alphapulse-v1` 或 Docker 卷 `alphapulse_v1_home`）**：`.master-v1.key`（权限 `0600`，损坏时系统主动阻断报错，绝不静默覆盖旧密文）与 `llm-v1.json`。
3. **安全基线与运维诊断**：
   - 所有通知 Webhook、反代地址与网关探测均通过出站 SSRF 校验；
   - 可通过 `GET /api/v1/system/diagnostics` 导出自动脱敏的系统诊断快照，停机维护前可调用 `POST /api/v1/system/shutdown-prepare` 执行 DuckDB `CHECKPOINT` 刷盘。

---

## 7. 外部反向代理与 HTTPS 配置

如在前端容器外再套一层主站 Nginx / Caddy 终结 HTTPS，请确保配置以下关键项：
- **调大请求体上限**：设置 `client_max_body_size 20m;`，避免导入大体积 `.apbak` 备份包或多年交割单触发 `413 Request Entity Too Large`；
- **关闭 API 流式缓冲**：对 `/api/` 路径设置 `proxy_buffering off;` 与较长超时（`300s`），保障 AI 诊股、多空辩论与每日复盘流式输出不卡顿；
- **透传 WebSocket 协议头**：对 `/ws/` 路径透传 `Upgrade`、`Connection "upgrade"` 与 `X-Forwarded-Proto $scheme`，前端在 `https://` 下会自动切换至 `wss://`。

---

## 8. 常见云端部署故障排查

| 现象 | 常见原因 | 处理方式 |
| :--- | :--- | :--- |
| 执行 `docker compose` 报 `permission denied ... docker.sock` | 当前 Linux 用户未加入 `docker` 组 | 使用 `sudo docker compose ...`，或执行 `sudo usermod -aG docker $USER` 后重新登录 |
| 报 `Out of diskspace` / `no space left on device` | 历史 Docker 构建缓存或 `/var/log/journal`、`/var/log/syslog` 占满根分区 | 用 `docker system df` 与 `df -h /` 排查；执行 `sudo docker builder prune -af`（仅清无引用构建缓存）与 `sudo journalctl --vacuum-size=100M` 安全释放空间；长期建议用 `ALPHAPULSE_V1_DATA_VOLUME` 挂载独立数据盘 |
| 旧版镜像启动报 `PermissionError: '/app/data/lake'` | 宿主机首次挂载空目录时由 Docker 以 `root:root` 创建，旧版非 root 镜像无写权限 | 拉取最新代码并重建或导入新版 `alphapulse-backend` 镜像，内置 `docker-entrypoint.sh` 启动时自动修复目录属主 |
| 前端容器报 `host not found in upstream "backend"` | 后端未就绪或重启换 IP 导致旧版静态 Nginx 上游校验失败 | 升级至新版 `frontend/nginx.conf`（已启用 `resolver 127.0.0.11` 动态 DNS 解析），并通过 `docker logs alphapulse-backend` 排查后端状态 |
| `2 GB` 内存服务器构建卡死或容器无故退出（`Exit 137`） | 物理内存耗尽且无 Swap，触发 Linux OOM Killer | 改用 **3.1 节本机构建离线导入方案**，并为服务器配置 `2 GB` Swap：`sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile` |
