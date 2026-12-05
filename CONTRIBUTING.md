# 参与 AlphaPulse 开源贡献

> [返回项目首页](README.md) · [系统架构设计](docs/HLD.md) · [插件开发指南](plugins/README.md)

感谢你关注并参与 **AlphaPulse** 的共建！提交 Issue 或 Pull Request 前，请花 2 分钟阅读以下工程约定与验证清单。

---

## 1. 工程红线（必读）

> [!IMPORTANT]
> **零伪造数据与交易日历严密对齐（Zero-Fake & Calendar-Exact）**
> - 严禁使用涨跌幅线性伪造主力资金、用盘中成交额反推 `09:25` 集合竞价成交额，或用静态模板伪造龙虎榜与历史情绪序列；
> - 个股 `1m` 分时必须严格对齐 `09:30–11:30` 与 `13:01–15:00` 标准 `241` 分钟槽位（禁止 `.tail(240)` 截断早盘，指数禁止绘制股数 VWAP 均价线，科创板 `688` 须完成股/手量纲校准）；
> - 盘中机会信号与复盘观察池必须按 `trading_calendar.effective_data_trading_day()` 单交易日隔离，非交易时段严禁将拉取挂钟时间伪造为行情时间或信号触发时间；
> - 上游源不可用时必须如实返回 `data_status="unavailable"` 或 `"partial"` 与清晰原因。

- **零付费数据源与反封禁原则**：默认核心能力必须 100% 基于免费公开渠道运行；严禁对 5,000+ 只股票并发循环请求外部逐票详情接口，全市场分析须复用 `MarketUniverseEngine` 的批量横截面与 24 帧内存队列；`AppContainer` 必须保持实例级 `PluginManager` 与 `MemoryTTLCache` 隔离。
- **合规与安全边界**：
  - 本项目严格定位为本地投研与风控辅助终端，**不接受任何接入实盘券商自动下单/委托交易的 PR**；
  - 所有用户可配置的外部 URL（Webhook、自定义反代等）必须调用 `app.core.net_guard.validate_outbound_url()` 执行出站 SSRF 校验；
  - 严禁在代码中硬编码 API Key、服务器公网 IP、Webhook URL、本地个人路径或任何敏感凭据。
- **前端一致性规范**：
  - 统一复用 `frontend/src/components/ui/primitives.tsx` 与 `frontend/src/lib/chartTheme.ts`（`useEChart`）；
  - 页面与组件中**禁止硬编码 Hex 色值**，统一使用 `index.css` 语义变量（`--color-up`、`--color-down`、`--color-accent`、`--color-warn`、`--color-danger`、`--color-ok`）；
  - 所有外部链接须经 `sanitizeExternalUrl()` 校验并附带 `rel="noopener noreferrer"`。

---

## 2. 本地开发环境搭建

- **后端（Python 3.12 + `uv`）**：
  ```bash
  cd backend
  uv sync
  uv run alphapulse --reload
  ```
- **前端（Node 24 LTS + `fnm`）**：
  ```bash
  cd frontend
  fnm use          # 若未安装 fnm，确保系统 Node >= 24 即可
  npm ci
  npm run dev
  ```
- **桌面端（可选，Windows x64 + Rust 工具链）**：参见 [desktop/README.md](desktop/README.md)。

---

## 3. PR 工作流与提交前校验清单

1. 从 `main` 切出清晰的功能/修复分支（如 `feat/etf-premium-alert`、`fix/auction-slot`）；
2. Commit 信息推荐使用约定式前缀：`feat:`、`fix:`、`docs:`、`refactor:`、`test:`、`chore:`；
3. 提交 Pull Request 前，请确保以下检查**全部退出码为 `0`**：

```bash
# 1. 后端代码规范检查（Ruff）
cd backend
uv run ruff check app tests ../plugins

# 2. 后端自动化测试套件（Pytest）
uv run pytest -q

# 3. 前端 TypeScript 严格类型检查与生产构建
cd ../frontend
npm run typecheck
npm run build

# 4. 若修改了桌面端或容器配置，追加校验
cd ../desktop && npm run check
cd .. && docker compose config -q
```

---

## 4. 通过插件扩展贡献能力

如需新增数据源、技术指标、选股策略、社交推送通道、AI 辩论角色或统一数据工具，推荐优先以热插拔插件形式提交至 `plugins/` 目录，无需侵入内核源码，详见 [第三方插件开发指南](plugins/README.md)。
