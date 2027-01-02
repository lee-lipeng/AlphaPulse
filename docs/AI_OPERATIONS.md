# 业务操作与 AI 接入

[系统架构](HLD.md) · [部署与数据目录](DEPLOYMENT.md) · [插件开发](../plugins/README.md) · [测试指南](../frontend/tests/README.md)

业务操作由后端声明。页面、助手和获授权的外部客户端共享业务实现，但可用操作和可见字段取决于调用身份。

## 接口与权限

| 入口 | 用途 |
| --- | --- |
| `/api/v1` | HTTP 接口，普通响应为业务 JSON。健康探针为 `GET /api/v1/system/health` |
| `/ws/v1/market` | 行情推送，站内告警仅发送到交互连接 |
| `POST /api/v1/mcp/rpc` | MCP JSON-RPC。使用 `tools/list` 查看当前获准的只读查询 |
| `GET /api/v1/mcp/status` | `tools` 为 MCP 和 REST 共用工具，`extension_tools` 仅供 REST 使用。交互终端还可查看 `local_tools` |
| `POST /api/v1/extensions/{tool_name}/read` | 单项查询，请求体为 `{"arguments":{}}`，按工具的 `inputSchema` 填参 |
| `POST /api/v1/extensions/batch` | 每批 1 至 20 项，先核对整批权限，包含未发布工具时整批拒绝 |

桌面端默认使用本机环回地址。启用 `ALPHAPULSE_EXTERNAL_API_KEY` 后，外部客户端通过 `X-API-Key` 或 `Authorization: Bearer` 传入外部密钥。只配置 `ALPHAPULSE_UI_KEY` 时，不提供匿名外部查询。交互密钥用于工作台，请勿交给模型或 MCP 客户端。配置位置见[部署说明](DEPLOYMENT.md)。

桌面端在「开放 API 与双向 MCP」可复制 MCP HTTP、Stdio 和 REST 配置。Stdio 使用随包运行时，启用外部密钥时需替换配置中的占位符。开发环境可在 `backend/` 下运行 `uv run --locked alphapulse mcp-stdio`。Stdio 向已启动的主服务转发请求，不另开数据库、行情库或调度器。

### 外部行情查询

以桌面端的 `http://127.0.0.1:18000/api/v1` 为例。首次连接或插件启停后，重新读取 `mcp/status` 或 MCP `tools/list`，按返回的工具名称与参数调用。桌面上的「全部工具」还包括仅限终端的工具。要复现外部调用，请选择「Open REST 试调」或「MCP RPC 试调」。

数据源、工具和资源的数量含义不同。一个查询可能使用多个数据源，一个数据源也能支持多个查询。MCP `resources/list` 只列出无需必填参数就能读取的查询，这些资源已包含在工具目录中。外部调用无法获取自选、持仓、个人交易记录和系统配置，也不能执行审批、写入或后台任务。

| 查询 | 工具示例 |
| --- | --- |
| A 股目录与全市场行情 | `market_equity_directory`、`market_equity_snapshot` 支持 `exchange`（SH、SZ、BJ）、`page` 和 `page_size`，按代码排序。行情随市场变化，以各条报价时间为准 |
| 个股与指数 | `market_batch_quotes`、`market_daily_bars`、`market_historical_minutes`、`market_kline_with_indicators` |
| 龙虎榜、短线与板块 | `market_lhb_list`、`market_lhb_details`、`short_term_hot_rank_snapshot`、`intraday_sector_minute_samples` |
| 公告、资金和衍生品 | `analysis_news`、`analysis_flows`、`research_national_etf_overview`、`options_option_chain` |
| 宏观与跨市场 | `macro_catalog`、`macro_history`、`global_macro_calendar`、`global_macro_cot_history` |

证券目录和全市场行情每页默认 100 条，最多 150 条。以下示例直接请求首屏 20 条目录数据。先检查 `ok`，成功时从 `data.items` 取记录，按 `data.total` 翻页。已启用外部授权时，给请求添加外部密钥头。

```sh
curl -fsS http://127.0.0.1:18000/api/v1/extensions/market_equity_directory/read \
  -H 'Content-Type: application/json' -d '{"arguments":{"page":1,"page_size":20}}'
```

下例向 `POST /api/v1/extensions/batch` 同时请求证券目录和日线。按 `results` 中每项的 `ok` 判断是否成功，失败原因见 `error`。日线默认截止最近已收盘交易日。

```json
{
  "calls": [
    {"tool": "market_equity_directory", "arguments": {"exchange": "SH", "page": 1, "page_size": 20}},
    {"tool": "market_daily_bars", "arguments": {"symbol": "600519.SH", "adjust": "qfq"}}
  ]
}
```

同一日线查询通过 `POST /api/v1/mcp/rpc` 调用时，检查 `error` 和 `result.isError`，成功数据位于 `result.structuredContent`。

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"market_daily_bars","arguments":{"symbol":"600519.SH","adjust":"qfq"}}}
```

查询龙虎榜席位时，先从 `market_lhb_list` 选择当日上榜证券，再将相同的 `trade_date` 和 `symbol` 传给 `market_lhb_details`。同题材龙头和盘中板块联动支持 `symbol` 或 `concept`，不填时优先选择有成分股可比较的资金净流入领先板块。

行情源的可用性、授权及历史覆盖会影响结果。历史分时不使用最近行情代替缺失交易日。集合竞价只提供全市场采集的时间切片，缺少切片时返回空列表。外部调用不读取自选股重点采样、持仓、个人席位标签、交易反思或本地配置，也不能指定远端地址、执行同步或强制刷新。

## 新业务接入

在 [domains](../backend/app/domains/) 新建一个 Python 模块，导出 `domain`。下面用本地行情覆盖数量演示最小查询。实际项目已有 [system_coverage](../backend/app/domains/system.py)，接入相同能力时直接复用。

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

上述声明会生成 `POST /api/v1/operations/sample_counts`。入口由[操作目录](../backend/app/operations/__init__.py)发现，前端类型由[生成器](../backend/scripts/generate_operations.py)维护。

| 需求 | 声明 | 必须处理的边界 |
| --- | --- | --- |
| 读取业务数据 | `domain.query` | 默认仅供终端。`publish_tool=True` 仅发布经过字段筛选的 REST 与 MCP 工具。`external=True` 还会开放原始业务路由，需核对完整响应 |
| 受限计算 | `domain.compute` | 用 `budget` 检查包含默认值的输入，禁止隐式写业务数据 |
| 短事务变更 | `domain.command` | 提供预览、稳定标识、版本证据和失效标签。处理函数不得自行提交或外发消息 |
| 长任务 | `domain.job` | 声明超时、失效标签和结果模型。依赖可变目标时先预览，按需设置计算预算 |
| 已有路径或多参数入口 | `QueryRouter` | 保留路径与查询参数。请求体命名为 `req`。使用 `refreshable` 区分读取和主动刷新 |

输入继承 `Input`，输出声明 Pydantic 模型，明确单位、缺失含义和可知时点。`Field(json_schema_extra={"private": True})` 从所有工具结果中排除字段。`Field(json_schema_extra={"local_only": True})` 允许本机助手读取，外部工具及桌面试调均不返回。页面也不能查看的内容应从响应模型移除。嵌套字典的公开列见[字段声明](../backend/app/domains/fields.py)。

页面优先使用 [operations.generated.ts](../frontend/src/lib/operations.generated.ts)。资金、删除、审批、备份、凭据和停机等敏感操作保留在[专用入口清单](../backend/scripts/dedicated_routes.txt)。[客户端测试](../frontend/tests/operation_contract.test.mjs)按 HTTP 方法与路径检查手写请求。

## 作业与审批

- **查看记录**　任务与审批中心按当前工作台会话隔离，待审批、后台任务和操作记录各自分页。切换页码不影响已提交任务的执行。新会话中列表为空不表示旧记录已从业务库删除。
- **读取当前页面**　助手按名称、用途和字段检索能力。`invoke` 只能使用本轮授权的操作。`view_result` 通过短期引用读取同会话的已投影快照。引用缺失或过期时重新查询，不沿用旧页面的值。
- **核对差异**　助手提出的变更会生成草案。预览中可编辑字段与输入同名，提供 `label`、`before`、`after`、`changed`。修改草案后重新签发确认凭据。提交时核对会话、修订号、目标和差异，同一修订重复确认返回原结果。
- **提交和重试**　异步作业返回 HTTP 202 和 `job_id`。回执丢失时用原 `X-AP-Submission` 重试，已明确终止后重新发起须使用新编号。保存响应含 `pending_job` 表示主操作已保存，后续扫描仍需等待。
- **恢复和取消**　任务中心可取消排队任务、查询结果和事件。关闭对话不会撤销作业。重启后继续处理等待中的任务。执行中断或超时的作业标为 `unknown`，先核实副作用，避免重复提交。

## 本地验证

在 `backend/` 中执行。修改操作定义后先重新生成，再检查客户端与测试。

```sh
uv run --locked python scripts/generate_operations.py
uv run --locked python scripts/generate_operations.py --check
uv run --locked python scripts/check_discovery.py
uv run --locked pytest -q tests/test_operation_contracts.py tests/test_operation_jobs.py tests/test_operation_data_integrity.py tests/test_interactive_access.py tests/test_public_data_tools.py
```

[只读验收脚本](../backend/scripts/check_operation_reads.py)可检查隔离实例。先用 `--template` 输出参数模板。必填公共参数放在 `shared`，其他参数按操作名写入 `operations`。使用 `--inputs` 指定本地参数文件，`--port` 指定测试服务端口。接口测试可能访问外部行情源。

## 真实服务验收

在专用测试实例中配置行情与模型。以下命令会请求外部行情，并消耗所配置的模型额度。脚本不会确认审批。

```sh
uv run --locked python scripts/check_live_assistant.py --port 18000 --symbol 000001.SZ --tier fast
uv run --locked python scripts/check_live_assistant.py --port 18000 --require-live
```

`--additional-symbols` 可追加同屏证券，连同主标的上限为 8 只。脚本按交易所时间匹配同一秒，核对现价、昨收和开盘价。随后要求模型通过 `view_result` 读取本次授权的引用，检查调用回执、完成状态和四个原始字段。`--require-live` 还要求连续竞价或收盘集合竞价时段及 30 秒内的行情。盘后可省略这个选项，此时仅验证可用快照的一致性。
