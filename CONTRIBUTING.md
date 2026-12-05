# 参与 AlphaPulse 开源贡献

感谢你关注并愿意参与 **AlphaPulse** 的共建！在提交 Issue 或 Pull Request 之前，请先阅读以下工程约定。

---

## 1. 工程红线（必读）

1. **零伪造数据与交易日历严密对齐原则（Zero-Fake & Calendar-Exact）**：
   - 严禁使用涨跌幅线性伪造主力资金、使用盘中成交额反推 `09:25` 集合竞价成交额、或用静态模板伪造龙虎榜与历史情绪序列；
   - 个股 `1m` 分时必须严格限定于 `09:30–11:30` 与 `13:00–15:00` 标准 241 分钟槽位（禁止 `.tail(240)` 截断早盘，指数禁止绘制股数 VWAP 均价线，科创板 `688` 须完成股/手量纲校准）；
   - 盘中机会信号与复盘次日观察池必须严格按 `trading_calendar.effective_data_trading_day()` 单交易日隔离，非交易时段严禁将拉取挂钟时间伪造为行情时间或信号触发时间；
   - 上游数据源暂不可用时，必须如实返回 `data_status="unavailable"` 或 `"partial"` 与清晰说明，绝不编造假数。
2. **零付费数据源与反封禁原则**：
   - 默认核心能力必须 100% 基于免费公开渠道可运行；
   - 严禁对 5,000+ 只股票并发循环请求外部逐票分钟 K 线或详情接口，全市场分析必须复用 `MarketUniverseEngine` 的批量横截面与 24 帧内存环形队列；
   - `AppContainer` 必须保持实例级 `PluginManager` 与 `MemoryTTLCache` 隔离，禁止模块级全局可变单例污染并发测试。
3. **合规与安全边界**：
   - 本项目严格定位为本地投研与风险控制辅助工具，**不接受任何接入实盘券商自动交易/自动下单的 PR**；
   - 所有用户可配置的外部 URL（Webhook、自定义 API Base 等）必须调用 `app.core.net_guard.validate_outbound_url()` 执行 SSRF 防护校验；
   - 严禁在代码中硬编码 API Key、Webhook URL、本地个人路径或敏感数据。
4. **前端一致性规范**：
   - 界面组件统一复用 `frontend/src/components/ui/primitives.tsx` 与 `frontend/src/lib/chartTheme.ts`（`useEChart`）；
   - 页面与组件中**禁止硬编码 Hex 色值**，统一使用 `index.css` 语义变量（`--color-up`、`--color-down`、`--color-accent`、`--color-warn`、`--color-danger`、`--color-ok`）；
   - 所有外部链接必须经过 `sanitizeExternalUrl()` 校验并附带 `rel="noopener noreferrer"`。

---

## 2. 开发环境搭建

- **后端**：Python 3.12（推荐使用 `uv`）
  ```bash
  cd backend
  uv sync
  uv run alphapulse --reload
  ```
- **前端**：Node 24 LTS（推荐使用 `fnm` 读取根目录 `.node-version`）
  ```bash
  cd frontend
  fnm use
  npm install
  npm run dev
  ```

---

## 3. 提交前必须通过的校验清单

提交 Pull Request 前，请在本地运行并确保以下命令全部退出码为 `0`：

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
```

---

## 4. 插件扩展贡献

AlphaPulse 支持六大外部热插拔扩展点（无需修改内核代码），位于仓库根目录 `plugins/`：
- `plugins/providers/`：自定义零付费行情/公告数据源
- `plugins/indicators/`：自定义技术指标计算公式（自动支持 K 线主图叠加与副图切换）
- `plugins/strategies/`：自定义量化选股与组合回测策略
- `plugins/notifiers/`：自定义通知推送通道
- `plugins/agents/`：自定义多智能体分析师角色
- `plugins/tools/`：自定义统一数据工具（自动同时暴露至 AI 副驾驶、MCP Server 与 REST 工具网关）

具体插件协议与示例代码请参见 [plugins/README.md](plugins/README.md)。
