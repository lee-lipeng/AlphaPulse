# AlphaPulse 业务操作与 AI 接入

新增能力的接入约定见[新业务接入](#新业务接入)。[首轮验收](AI_OPERATIONS_PREVIEW_ACCEPTANCE.md)与[交叉复核](AI_OPERATIONS_PREVIEW_CROSSCHECK.md)保留预览阶段的测试记录。下载正式版时请使用同一 [GitHub Release](https://github.com/lee-lipeng/AlphaPulse/releases/latest) 的校验文件。

## 架构与职责

| 模块 | 负责的工作 | 变更时需要检查 |
| --- | --- | --- |
| [领域操作](../backend/app/operations/__init__.py) | 发现业务声明，将同一个处理函数接入 HTTP 和助手。每个操作声明输入、输出、执行方式与可见范围 | 对外公开的查询须审核所有返回字段。计算与变更只能由交互会话发起 |
| [审批](../backend/app/operations/actions.py)与[作业](../backend/app/operations/jobs.py) | 将预览、确认与执行分开。后台任务由主服务统一消费 | 校验会话、目标与版本。重试前区分提交未确认、任务失败和执行结果未知 |
| [前端生成器](../backend/scripts/generate_operations.py) | 从业务契约生成请求参数、返回值、路径和缓存刷新标签 | 页面可补充开放字典的展示类型。字段变更后重新生成并运行类型检查 |
| [存储](../backend/app/storage/db.py)与[个人备份](../backend/app/core/backup.py) | 业务数据按代际隔离，个人备份显式选择可导出的表和列 | 增加业务字段时同步审核备份清单。历史成交与上市证据见[上市区间说明](security-listings.md) |
| [桌面宿主](../desktop/src-tauri/src/lib.rs)与[运行时](../desktop/src-tauri/src/runtime_bundle.rs) | 校验本次发行的后端清单，托管后端进程并在退出或更新时收回 | 检查安装准备、重启和长连接关闭。版本字段由[测试](../backend/tests/test_release_contract.py)统一核对 |

## 首次启动

本版使用独立数据空间。API 前缀为 `/api/v1`，普通请求返回业务 JSON，行情 WebSocket 为 `/ws/v1/market`。系统健康接口返回 `schema_epoch=1`。协议代际与发行包版本号独立。前端、主服务和桌面宿主应从同一提交构建。

- 本地源码启动时，从后端工作目录读取 `.env.v1`。Compose 在仓库根目录运行，见 [部署说明](DEPLOYMENT.md)。旧库、旧插件目录与旧备份不参与启动，无需删除。
- 源码默认使用仓库 `data-v1/alphapulse-v1.db` 和 `data-v1/lake-v1/`。用户目录为 `~/.alphapulse-v1/`，包含 `llm-v1.json`、`.master-v1.key` 与用户插件。可用 `ALPHAPULSE_V1_DATA_DIR`、`ALPHAPULSE_V1_HOME_DIR`、`ALPHAPULSE_V1_PLUGINS_DIR` 分别覆盖。
- 可用 `ALPHAPULSE_V1_DATABASE_URL` 指向独立 PostgreSQL 库。连接的有效搜索路径仅允许一个业务 schema，首次使用须为空，禁止使用 public。没有 V1 标记的非空库会被拒绝。
- 每个数据目录运行一个主服务。PostgreSQL 驱动 `asyncpg` 已纳入后端生产依赖、锁文件和桌面运行时。主服务通过数据库会话持有独立 schema 的互斥锁。已有主服务在线时，其他进程即使使用不同本地目录也会拒绝启动。stdio 转发到本机主服务，需先启动后端。
- 远程、反向代理或配置了 `ALPHAPULSE_EXTERNAL_API_KEY` 的部署，请另设 `ALPHAPULSE_UI_KEY` 并在页面设置中输入。交互密钥仅存于浏览器标签页会话。不要交给模型或 MCP 客户端。当前工作台按单用户部署，访问控制仍需由受信网络或带身份认证的反向代理负责。

首页从第一次业务读取开始，在 4 秒内分别合并个人和市场请求。聚合失败时可分项重试。自选查询为行情预留 2 秒，超时或所有来源失败仍返回本地分组与标的，此时 `quote_source=unavailable`，缺失报价为 `null`。页面收到后续行情推送后更新报价。

## 能力范围

当前 230 个 OpenAPI 操作都有明确归属。152 个通过统一操作目录装配，其中查询 106 个、受预算约束的计算 2 个、命令 18 个、后台作业 26 个。其余 78 个按实际用途登记在[专用入口清单](../backend/scripts/dedicated_routes.txt)。WebSocket 和静态文件挂载不计入 OpenAPI。

配置外部密钥后，除健康探针外的业务请求都需要此密钥。仅持有外部密钥时，可以访问显式公开的查询、只读工具与行情推送。私有查询、计算、模型调用和运行控制、作业、审批、写入与管理接口都需要交互身份。只配置交互密钥时，公开查询与行情连接也须验证交互身份。站内告警仅发送给交互连接。

浏览器为每个标签页创建随机会话标识，刷新页面可找回本会话的有效审批和作业。审批编号与过期时间只保存在该标签页，会话变化后旧对话只显示历史提示。对话中止和插话必须同时匹配会话和运行编号。会话标识不能替代用户账号体系。

| 场景 | 业务实现 | 助手与页面行为 |
| --- | --- | --- |
| 宏观指标与历史 | [macro.py](../backend/app/domains/macro.py) | 同一目录检索 131 个指标。查询返回来源、观测与发布日期、样本数和覆盖状态。宏观页使用生成客户端 |
| 市场、资金、新闻、ETF、期权、研究和盘中分析 | [analysis.py](../backend/app/domains/analysis.py) 与各模块的 QueryRouter | 按公开字段提供检索和结果。自然语言选股禁止助手嵌套调用模型，回测按已校验参数限制计算量 |
| 自选分组、批量添加、预警与备注 | [watchlist.py](../backend/app/domains/watchlist.py) | 模型仅提议。页面展示差异，可改参再预览、确认或拒绝。同证券跨组必须定位唯一记录 |
| 交易日志、复盘笔记、作战计划、盘中信号、预警和选股策略 | [变化预览](../backend/app/domains/changes.py) | 按目标生成差异。确认时核对数据版本。动态自选的保存与后续扫描回执在同一事务中写入 |
| 新闻、ETF、情绪、期权、采集、回测及进化模拟 | [持久作业队列](../backend/app/operations/jobs.py) | 读取不触发自动落库。显式刷新、同步或计算返回任务回执。策略提案仍须通过独立的治理流程 |
| 作业跟踪和运行摘要 | [任务查询](../backend/app/domains/work.py)、[系统摘要](../backend/app/domains/system.py) | 助手只能查询本会话作业，按原操作投影读取摘要。系统摘要只提供可用性、熔断状态与数量 |
| 资金、删除、审批、回滚、外发、凭据、备份与停机 | [专用入口清单](../backend/scripts/dedicated_routes.txt) | 用户在业务页面操作。助手只能建议登记过的页面，跳转由用户点击，客户端按本地导航表解析，不接受模型提供的 URL |

外部 MCP 目前发布宏观目录、宏观历史、宏观日历、COT 历史、核心指数、批量行情、成交分项、证券检索和期权链。其余内部查询不会因能在页面显示而自动出现在 MCP。外部只读扩展另外提供 `/api/v1/extensions/{tool_name}/read` 与 `/api/v1/extensions/batch`，用于已开放的内置查询及已安装的只读扩展。不要把工作台的通用 API 密钥作为公开服务的多租户隔离机制。

工作台的「开放 API 与双向 MCP」分别展示两份目录。`GET /api/v1/mcp/status` 的 `tools` 对应 MCP，`extension_tools` 列出当前身份获准通过 REST 单独读取的扩展。只读扩展不会隐式成为 MCP 工具，私有复盘、审批、通知和配置写入均不在这两份公开目录中。

## 新业务接入

在 `backend/app/domains/` 新建文件或带 `__init__.py` 的包，导出一个 `domain`。以下示例利用已有数据湖统计，生成 `POST /api/v1/operations/sample_counts`、类型化客户端及助手工具。生产代码已有 `system_coverage`，无需再复制此示例。

```python
from pydantic import BaseModel, Field
from app.operations import Domain, Input

domain = Domain("sample")

class Counts(BaseModel):
    total: int = Field(description="本地行情覆盖证券数")

@domain.query("counts", "查询本地行情样本数量")
async def counts(ctx, args: Input) -> Counts:
    stats = await ctx.lake.run_async(ctx.lake.get_stats_cached)
    return Counts(total=stats.get("total_symbols") or 0)
```

1. 查询用 `domain.query`。只有允许外部读取的查询才声明 `external=True`。已有 GET 路径可用 `QueryRouter.query` 共享同一个业务处理函数。新增领域操作不需要修改主路由、助手关键词或 MCP 分发表。
2. 数据来自已有目录时只补目录与来源映射。新增公开字段使用强类型模型并写明单位、口径、可知时点。敏感字段用 `Field(json_schema_extra={"private": True})` 排除出模型投影。对页面也保密的字段不得进入输出模型。开放字典逐层核对领域声明的列名和数据长度，见 [fields.py](../backend/app/domains/fields.py)。
3. 无业务写入的计算用 `domain.compute(..., budget=判断函数)`。预算函数接收完整校验后的输入，包含默认值。业务代码仍须保证读路径没有隐式写入。当前内置函数受信运行，未使用进程级只读沙箱。
4. 普通变更用 `domain.command(..., preview=预览函数, invalidates=[查询键])`。输入继承 Input，预览返回目标、稳定标识、版本证据和 fields。每个可编辑字段名应与输入一致，提供 label、before、after、changed。纯展示项设 editable 为 false。处理函数在同一数据库事务内执行，不能自行提交或发送外部消息。
5. 长耗时操作用 `domain.job(..., invalidates=[查询键], timeout=600)`。处理函数接收业务容器和类型化输入，返回声明的结果模型。耗时受参数影响时声明 `budget`，依赖可变目标时声明 `preview` 并提供稳定的 `fingerprint`。在队列开始执行前再次核对目标。业务含义或参数契约不兼容时递增 `version`。
6. 既有多参数业务路径可以用 `QueryRouter.command` 或 `QueryRouter.job`。路径参数和查询参数保留在函数签名，类型化请求体命名为 `req`。需要查询和手动刷新共用条件的场景使用 `QueryRouter.refreshable`，生成原路径 GET 和附加 `/refresh` 的 POST。用 `observing.get()` 区分观察与刷新，避免读取顺带写入。新数据源、算法、专有图表、外部副作用和特殊审批仍由业务模块实现。
7. 只更新业务模块和测试，再运行生成器。生成器比对 OpenAPI、操作目录、专用入口和 TypeScript 产物。页面从 `operations.generated.ts` 调用业务操作，手写的 HTTP 封装由 [客户端契约测试](../frontend/tests/operation_contract.test.mjs) 对照专用入口清单核验。重复名称、遗漏路由和未登记专用入口会导致检查失败。新增功能无需修改助手检索代码、MCP 分发或通用前端审批卡。

接入独立的只读插件时，按 [BaseDataTool](../backend/app/tools/base.py) 声明用途、输入默认值、结果类型和权限，通过既有插件注册入口提供。助手按同一业务契约检索字段、校验参数并读取授权结果。核对来源后才能信任和加载插件，插件与主服务共享进程，观察模式不具备操作系统沙箱的隔离能力。

## 作业与审批

- 页面可以直接提交获授权的业务操作。原生作业接口返回 HTTP 202 和 `job_id`。前端公共请求层自动轮询结果。首次提交使用 `X-AP-Submission`。提交结果尚未确认时，重试同一请求应复用原编号，参数冲突返回 409。明确失败或取消后重新发起任务需使用新编号。
- 保存命令中嵌套的 `pending_job` 表示主操作已经保存，关联扫描仍在排队或执行。页面立即返回保存结果，并在任务中心跟踪扫描。没有扫描结果时保留待刷新状态。普通查询不发起扫描。
- 动态分组优先按策略 ID 定位，只有名称唯一时才接受按名订阅。同名冲突返回 409，缺失返回 404。预览后固定策略 ID，提交时再次校验版本。每个策略只能有一个动态分组。新库由唯一约束兜底，本版不迁移旧测试库。
- 启用自动同步时，`dynamic_watchlist_refresh` 默认在交易时段每 15 秒检查一次。各组按自身间隔到期后刷新，默认 60 秒，可设 15 至 600 秒。相同版本的重叠扫描合并执行，配置过期或晚到的旧扫描不能覆盖新结果。测试环境禁用定时刷新。
- 助手发起的变更只能生成草案。SSE 通知草案编号、版本、状态与有效期，卡片从服务端读取真实差异。修改可编辑字段后需要新凭据，确认时校验 `X-AP-Approval`。操作版本、目标或预览变化时拒绝旧确认。已提交草案可重复读取同一回执。预览中省略、空字符串和可为空的数值分别表示保留、清空文本和清除数值。能否修改或清空以字段契约为准，原目标不可改绑。
- 同一主服务串行消费队列，最多容纳 32 个排队和运行中的任务。只有排队任务可以取消。重启继续处理排队任务，中断或超时的执行标记为 `unknown`，须人工核实结果，禁止自动重放。后台作业可能包含多次采集或写入，失败不承诺自动回滚整个作业。
- 顶栏任务与审批中心支持找回待处理草案、查看最近 50 个任务及 100 条事件、取消排队和查阅结果。同一标签页刷新后还会核对运行中及未收妥结果的任务，每次最多额外跟踪 64 个回执，按会话校验。关闭对话不撤销任务。任务参数、结果与事件保存在业务库，目前没有自动清理策略。
- 模型通过 `work_jobs` 读取状态，指定 `job_id` 后最多获取 1000 字符、可独立解析为 JSON 的脱敏摘要。详情由页面按会话获取。行情、个人信息与模型参数仍须按具体使用场景审核可见字段。

## 运行与验证

助手按名称、中文用途及公开字段筛选首批候选，允许用 search 继续发现。invoke 只接受本轮已经授予的操作。batch 每次最多 4 项只读查询，单轮业务调用上限 16 项。页面查询结果以短期引用关联，按浏览器会话及操作版本复核。工作台优先提供最近更新的 8 个不同引用。`view_result` 只接受本轮授权的引用，目录标签由服务端按操作标题和受限的标识、日期、布尔筛选条件生成，不带任意输入文本。即使刷新前后值相同也更新引用，响应未授权引用时不沿用旧值。引用仅保存已投影快照，最长 5 分钟，进程内上限 128 条。强类型列表最多投影 150 条，时间序列保留最新样本。单个页面快照预算为 8 万字符，超限时先收窄时间序列，仍超限则逐级缩短分组列表并标注范围。总数以业务汇总字段为准。过期或缺失需刷新页面。

命令草案有效期 10 分钟。模型只能收到待确认状态。确认时服务端读取原参数，复核会话、修订号、操作版本和目标差异，提交和写回状态共用事务。同版本重复确认返回上次结果。页面直接保存需交互会话并使用相同领域校验。草案的重复确认保护仅覆盖同一个草案。

用户插件进入进程前先比对审核指纹。官方清单见 [bundled_plugins.py](../backend/app/core/bundled_plugins.py)。额外授权通过 `ALPHAPULSE_TRUSTED_PLUGIN_HASHES` 配置 SHA-256 数组，计算前将 CRLF 归一为 LF。插件代码在主进程执行，只允许可信来源。参照 [只读插件示例](../plugins/tools/_example_tool.py) 声明类型和受限上下文。需要额外授权的插件不自动成为模型工具。

在 backend 目录执行以下命令，业务类型变化后重新生成客户端并检查差异。

```powershell
.\.venv\Scripts\python.exe scripts/generate_operations.py
.\.venv\Scripts\python.exe scripts/generate_operations.py --check
.\.venv\Scripts\python.exe scripts/check_discovery.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_operation_contracts.py tests/test_operation_jobs.py tests/test_operation_data_integrity.py tests/test_market_sync_integrity.py
```

完整回归使用隔离的临时数据目录与测试配置，在 backend 执行 pytest，在 frontend 执行 `npm run build`，再按[浏览器测试说明](../frontend/tests/README.md)运行离线页面回归及真实 HTTP 审批联测。新业务验收至少覆盖成功与无数据、参数边界、敏感字段、不同调用渠道、跨会话隔离及拒绝路径。命令另测撤销、并发确认和目标变化。

## 真实服务验收

在专用测试实例配置模型及行情源。下面的命令仅向本机指定端口发起页面查询和对话，另向腾讯请求公开行情。不发送审批请求，会消耗已配置的模型额度。已启用访问控制时，调用进程从 `ALPHAPULSE_EXTERNAL_API_KEY` 和 `ALPHAPULSE_UI_KEY` 读取凭据，不能把凭据写进命令行或测试报告。

```powershell
.\.venv\Scripts\python.exe scripts/check_live_assistant.py --port 18000 --require-live
.\.venv\Scripts\python.exe scripts/check_live_assistant.py --port 18000 --symbol 000001.SZ --tier fast
.\.venv\Scripts\python.exe scripts/check_live_assistant.py --port 18000 --symbol 600519.SH --additional-symbols 000001.SZ 300750.SZ 688981.SH 600036.SH 002594.SZ
```

`--additional-symbols` 可追加同屏证券，连同主标的上限为 8 只。脚本按交易所时间匹配同一秒，核对现价、昨收和开盘价。随后要求模型通过 `view_result` 读取本次授权的引用，检查调用回执、完成状态和四个原始字段。`--require-live` 还要求连续竞价或收盘集合竞价时段及 30 秒内的行情。盘后可省略这个选项，此时仅验证可用快照的一致性。

PostgreSQL 回归通过进程环境变量 `ALPHAPULSE_TEST_POSTGRES_URL` 指定专用测试库，使用 `postgresql+asyncpg` 连接并为各用例新建、清理随机 schema，需要测试账号具备创建 schema 的权限。未设置时使用临时 SQLite。详见[验收记录](AI_OPERATIONS_PREVIEW_ACCEPTANCE.md)。

## 新增数据来源与跨源核验

相同业务增加数据来源时，沿用 [数据源契约](../backend/app/providers/base.py)，声明支持的能力和实际披露精度，通过项目插件机制注册。按标的、市场、交易日、成交单位与更新时间校验原始数据。交易所和编制机构仅将已核实量额口径的标的加入 `published_indices`。例如国证日线仅用于国证 2000，深证成指与创业板指的点位相符但成交统计范围不同。仅用于补缺的历史源声明 `supplemental_indices`。指数收盘快照用于校准时还须带有效的交易所时刻。遇到不支持的证券或市场返回 `ProviderUnsupportedError`，避免误判为源故障。

已有业务共享[多源路由](../backend/app/providers/router.py)返回的结果。增加全新数据字段时同步业务响应模型、字段可见性和对应测试，再生成前端客户端。新建查询或作业按前文声明业务契约，助手与 MCP 沿用公共发现和执行逻辑。

### 首页涨跌样本

行情条、首页和当前页引用共享涨跌统计口径。`st_scope` 直接给出「含 ST」或「剔除 ST」。该标签取决于请求的筛选设置，即使样本中没有 ST 股票也能区分两种设置。`snapshot_count` 是本次收到的股票快照，不含指数和 ETF，不能代替交易所的在市总数。每只股票依次检查 ST 类、北交所筛选、无成交及无效行情，命中首项即停止计数。`no_trade_count` 表示报价的成交量和成交额均未报正值。涨跌统计与收盘入库共用该判断，并返回字段说明 `no_trade_note`。无法仅凭报价确认停牌，估值快照没有量额依据时 `no_trade` 保留空值。

- 快照总数等于 `excluded_st_count + excluded_bse_count + no_trade_count + invalid_quote_count + sample_count`。现价、昨收无效，量额为负或非有限数时不纳入涨跌。没有样本时，涨幅中位数、等权均值、拥挤度和合计金额为空。上证指数缺失或时点不符时保留个股涨跌，黄白线差为空。
- 页头、分布、行情条和助手读取当前筛选的股票计数。驾驶舱只提供 `sentiment` 中明确标注 `exclude_st=true` 的独立短线情绪指标，不再重复提供涨跌家数。
- 首页刷新按钮和快捷键 `R` 共用当前页面的活动查询，跳过客户端已完成的短期响应缓存。重复操作复用在途请求，后端按各数据源的更新策略读取行情。
- 盘后同步须有可核验的有效日线，新写入和同日已有均可。整批均无效时不会覆盖已有估值，手动入口返回 409。
- `sample_count` 等于涨、平、跌家数之和，也等于 11 档分布之和。涨跌停按逐只快照计算。`broken_board_count` 表示触及涨停但当前未封住，单凭最高价不能证明曾有封单。
- `limit_pool_matched_count` 是与当日东财专题池按证券、时点、现价和状态核对成功的数量。短线页使用专题池原始记录，禁止按总数差调整任一档。
- `as_of` 为样本中最新的已知行情时间。交易时段只有样本时间全部可核实、同日且在最近 90 秒内才标记 `live`。无可用样本时不以请求时间代替行情时间。

### 在市范围与成交分项

证券目录优先读取[上交所](https://www.sse.com.cn/assortment/stock/list/share/)、[深交所](https://www.szse.cn/market/product/stock/list/index.html)、[北交所](https://www.bse.cn/nq/listedcompany.html)的在市名单。每个市场独立检查交易所、证券代码、重复项和整板数量。交易所名单不完整时，路由先尝试用带行情时间的独立来源交叉过滤巨潮名称字典，再尝试其他在市目录。09:00 和 09:10 的初始化报价不算在市证据，零成交不会单独导致剔除。仅以核验成功的交易所名单更新对应市场的 `security_listings`。原有持仓、行情历史和证券名称字典保留，检索和股票池按在市范围筛选。

收盘作业将不同口径分别保存到 `daily_equity_turnover`。在个股技术分析页展开“查看盘后成交分项”，或通过 `market_equity_turnovers` 指定交易日和至多 120 个 A 股代码。日期默认最近已收盘的交易日。缺失日期不会读取其他日期的记录。查询本身只读，数据由行情、系统维护或自动入库的收盘作业更新。

| 字段 | 含义 | 使用边界 |
| --- | --- | --- |
| `auction` | 沪深竞价成交 | 与盘后定价、大宗交易分列 |
| `after_hours` | 盘后固定价格成交 | 用收盘价校验。若某来源只披露到整手，金额大于零但量为零可能是零股 |
| `block` | 交易所大宗成交 | 保留披露精度，内部来源行数只用于核验舍入误差，分项汇总不提供成交笔数。北交所金额按逐笔成交价乘成交股数汇总 |
| `daily_total` | 深交所日报或北交所完整披露的全天统计 | 已含当日分项，不能再加一次。沪市没有独立总额时留空 |

量为股，金额为元。`volume_step`、`amount_step` 是该来源的披露精度。行情返回的 `turnover_scope` 标识主量额的统计范围，`exchange_timestamp` 标识标的行情时间，`turnover_published_at` 单独标记用于核验的整板披露时间。空值表示没有取得可核验的记录。盘后首次归档可能早于日报或大宗披露，自动作业按覆盖情况低频补查。某交易所当日没有大宗记录也可能是正常情况。

### 最新分笔与大单净额

技术分析页的「分笔成交」和助手共用 `market_intraday_ticks`。传入股票或 ETF 代码，可取最新 10 到 100 条，默认 50 条。来源可能把多笔成交合并为一条，无法据此还原委托笔数。盘后分项汇总和分笔各有披露精度，金额与股数有精确要求时优先查已归档的交易所或盘后分项。

- 腾讯返回交易日、序号、时间、末价、手数、金额和方向。核对有效交易日、时间顺序及批次内连续性，按原始金额统计。手数取整为零仍可能有成交，合并成交的末价乘手数也可能偏离原始金额。`is_after_hours` 只标记盘后时段，盘后定价或大宗交易需要查独立分项。
- `reported` 的大单净额只覆盖本批明细。单条成交额达到 100 万元才计入，按来源买入、卖出分别累计，中性记录不计方向。分笔明细按时间倒序，第一条最新。金额以元计，曲线按时间正序、以万元计，末值与净额使用同一批输入。
- 主源故障或交易日不符时，东财提供未注明交易日的参考价量。末价可能偏离这批成交的均价，无法反推出成交金额。此时状态为 `price_volume_only`，交易日、金额、大单标志与净额为空，曲线为空数组。已核实的无成交为 `empty`，指数为 `unsupported`，所有来源失败为 `unavailable`。这些状态都不返回假定的零净额。
- 分笔缓存按证券、有效交易日和条数分开。交易时段刷新间隔为 3 秒，其他时段为 60 秒。降级和失效结果不会沿用。封单轨迹独立按日读取。

### 实测与排查

在 `backend` 目录下可以独立运行[行情核对脚本](../backend/scripts/check_market_sources.py)，无需配置大模型或业务库。选择已经披露的交易日。默认比较 10 个核心指数，可用 `--indices` 指定子集。只验席位时，`--indices` 后不填证券，另用 `--seats` 指定当日披露完整买卖前五的股票。

```powershell
.\.venv\Scripts\python.exe scripts/check_market_sources.py --date 2026-12-31 --days 30 --seats 000938.SZ 002439.SZ
.\.venv\Scripts\python.exe scripts/check_market_sources.py --date 2026-12-30 --indices --seats 002086.SZ
.\.venv\Scripts\python.exe scripts/check_market_sources.py --date 2026-12-31 --days 385 --indices --stock-history 000028.SZ 000029.SZ
.\.venv\Scripts\python.exe scripts/check_market_sources.py --date 2026-12-31 --indices --equities
.\.venv\Scripts\python.exe scripts/check_market_sources.py --date 2026-12-31 --indices --ticks 600519.SH 000034.SZ 003018.SZ 920208.BJ 688981.SH 510300.SH 000001.SZ 300750.SZ
```

`--stock-history` 按自然日向前取完整窗口，要求沪深 A 股在窗口内连续交易，且通达信主站可用。逐日比较腾讯与通达信的前复权四价、腾讯与新浪的不复权四价，再校验成交量额未随复权变化，跨源差值在披露精度内。窗口内有停牌、上市前日期、源端截断或缺日时核验不通过，请按实际交易窗口分段检查。北交所股票不在这组三源对照范围内。

`--equities` 使用最近一个已收盘交易日，在行情源仍提供该日快照时执行。脚本直接获取三所名单，逐证券对照腾讯、新浪和交易所数据，检查价差、成交单位、盘后定价、大宗和全天口径。上例日期需替换为执行时可查的最近已收盘交易日。

用 `--ticks` 核对最新分笔，选择已经收盘且仍有当日快照的活跃标的。两源各取最近 100 条，在重合区间按分钟与价格核对手数，容许源端整手舍入，分别报告两源条数。若交易日不符、缺少可比记录或价量不符，脚本以非零状态退出。东财没有提供分笔日期和金额，交叉核对只涵盖价量。

可用 `--days 421 --deep` 检查较长历史。深市额外从国证取点位、从通达信取量额，核对合并后的日线，并单独报告与深交所公告窗口的重合天数。该选项需要连通通达信行情主站。对照通道可能参与补采，交叉检查的独立性以原始来源为准。

输出分别显示两源返回天数、量价核对天数与可比成交额天数。历史窗口会滚动，旧日期超出公开窗口时需选择近期交易日。缺失目标日、出现窗口内单源缺日、单位或数值不符、请求被拒均返回非零。公开通道有频率限制，按错误提示处理后可单独重测受影响的标的。

## 整体验收只读操作

在 backend 目录用 [check_operation_reads.py](../backend/scripts/check_operation_reads.py) 检查隔离验收服务。`--template` 只读取本地目录，不连接服务。`--inputs` 接收本地测试参数，`--port` 指向临时服务。密钥沿用进程环境中的 `ALPHAPULSE_UI_KEY` 和 `ALPHAPULSE_EXTERNAL_API_KEY`，不要写进参数或报告。

```powershell
python scripts/check_operation_reads.py --template
python scripts/check_operation_reads.py --inputs $env:AP_CHECK_INPUTS --port $env:AP_CHECK_PORT
```

`shared` 中只填必填参数。可选项及同名不同值放在 `operations` 下，以操作名为键，例如 `"operations": {"agents_parse_nl_screen": {"use_llm": false}, "market_search_securities": {"q": "600519"}}`。测试组、报告与复盘归档需在验收库中存在。用实际行情日期填写 `market_equity_turnovers.trade_date`。脚本本身不创建测试数据。

工具交叉核对领域目录与 OpenAPI，预先校验所有参数和预算，仅从本机发起只读查询与计算，最多两个并发请求。业务查询可能访问外部行情源。检查输出结构和同会话结果引用，任一异常时退出码非零。结果只记录状态、字节数、引用是否存在和错误类别。HTTP 通过仍需另行抽核字段值、行情时间及模型选择，详见[交叉复核记录](AI_OPERATIONS_PREVIEW_CROSSCHECK.md)。

## 离线候选检索基线

[固定问题脚本](../backend/scripts/check_discovery.py) 使用 40 个中文问题，覆盖读、写、作业和结果查询，测试时不提供页面加权。目标操作首位命中 36/40，前九位命中 40/40。该题集参与过调优，只衡量候选检索。
