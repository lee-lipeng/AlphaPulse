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
   - 本项目定位为本地优先的个人投研工作台，无内置多租户账号鉴权。如需公网访问，务必在 Nginx / Caddy / Tailscale / Cloudflare Tunnel 前置层开启访问控制或 VPN，避免直接裸奔暴露端口。

---

## 2. 方式一：Docker Compose 生产双容器部署（推荐）

根目录已提供生产级 [docker-compose.yml](../docker-compose.yml)、[backend/Dockerfile](../backend/Dockerfile) 与 [frontend/Dockerfile](../frontend/Dockerfile)（内置健康探针、Gzip、SSE 流式非缓冲代理与 WebSocket 支持）。

```bash
# 1. 复制并按需编辑环境变量模板
cp .env.example .env

# 2. 构建并后台启动
docker compose up -d --build

# 3. 查看服务健康状态与日志
docker compose ps
docker compose logs -f backend
```

默认访问地址：`http://<server-ip>:15173`，健康检查：`http://127.0.0.1:18000/api/v1/system/health`。

版本升级：

```bash
git pull
docker compose up -d --build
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
- 对 `/api/` 路径设置 `proxy_buffering off;` 与较长超时（如 `300s`），保障 AI 诊股、每日 AI 复盘与多空辩论流式输出不被缓冲阻塞；
- 对 `/ws/` 路径透传 `Upgrade` 与 `Connection "upgrade"` 头，前端在 `https://` 下会自动切换至 `wss://`。
