# 业务操作与 AI 接入

[系统架构](HLD.md) · [行情口径与核验](market-data.md) · [插件开发](../plugins/README.md) · [测试指南](../frontend/tests/README.md)

业务操作由后端声明。页面、助手和获授权的外部客户端共享业务实现，但可用操作和可见字段取决于调用身份。

## 接口与权限

| 入口 | 用途 |
| --- | --- |
| `/api/v1` | HTTP 接口，普通响应为业务 JSON。健康探针为 `GET /api/v1/system/health` |
| `/ws/v1/market` | 行情推送，站内告警仅发送到交互连接 |
| `POST /api/v1/mcp/rpc` | MCP JSON-RPC。使用 `tools/list` 查看当前获准的只读查询 |
| `GET /api/v1/mcp/status` | `tools` 对应 MCP，`extension_tools` 对应可单独调用的 REST 扩展 |
| `/api/v1/extensions/{tool_name}/read` | 调用已获授权的只读扩展。注册为插件不会自动发布到 MCP |

外部客户端按部署配置通过 `X-API-Key` 或 `Authorization: Bearer` 传入 API 密钥。仅持外部密钥不能读取个人数据、运行模型、提交计算、审批或写入。交互密钥单独配置，只在当前浏览器标签页使用。不要将交互密钥交给模型或 MCP 客户端。配置位置见[部署说明](DEPLOYMENT.md)。

本机 stdio 客户端可在 `backend/` 下运行 `uv run --locked alphapulse mcp-stdio`。它向已启动的主服务转发请求，不另开数据库、行情库或调度器。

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
| 读取业务数据 | `domain.query` | 默认私有。只有核对过完整返回结构的只读查询才使用 `external=True` |
| 受限计算 | `domain.compute` | 用 `budget` 检查包含默认值的输入，禁止隐式写业务数据 |
| 短事务变更 | `domain.command` | 提供预览、稳定标识、版本证据和失效标签。处理函数不得自行提交或外发消息 |
| 长任务 | `domain.job` | 声明超时、失效标签和结果模型。依赖可变目标时先预览，按需设置计算预算 |
| 已有路径或多参数入口 | `QueryRouter` | 保留路径与查询参数。请求体命名为 `req`。使用 `refreshable` 区分读取和主动刷新 |

输入继承 `Input`，输出声明 Pydantic 模型，明确单位、缺失含义和可知时点。`Field(json_schema_extra={"private": True})` 从助手投影排除字段。页面也不能查看的内容应从响应模型移除。嵌套字典的公开列见[字段声明](../backend/app/domains/fields.py)。

页面优先使用 [operations.generated.ts](../frontend/src/lib/operations.generated.ts)。资金、删除、审批、备份、凭据和停机等敏感操作保留在[专用入口清单](../backend/scripts/dedicated_routes.txt)。[客户端测试](../frontend/tests/operation_contract.test.mjs)按 HTTP 方法与路径检查手写请求。

## 作业与审批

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
uv run --locked pytest -q tests/test_operation_contracts.py tests/test_operation_jobs.py tests/test_operation_data_integrity.py tests/test_interactive_access.py
```

[只读验收脚本](../backend/scripts/check_operation_reads.py)可检查隔离实例。先用 `--template` 输出参数模板。必填公共参数放在 `shared`，其他参数按操作名写入 `operations`。使用 `--inputs` 指定本地参数文件，`--port` 指定测试服务端口。接口测试可能访问外部行情源。

## 真实服务验收

在专用测试实例中配置行情与模型。以下命令会请求外部行情，并消耗所配置的模型额度。脚本不会确认审批。

```sh
uv run --locked python scripts/check_live_assistant.py --port 18000 --symbol 000001.SZ --tier fast
uv run --locked python scripts/check_live_assistant.py --port 18000 --require-live
```

`--additional-symbols` 可追加同屏证券，连同主标的上限为 8 只。脚本按交易所时间匹配同一秒，核对现价、昨收和开盘价。随后要求模型通过 `view_result` 读取本次授权的引用，检查调用回执、完成状态和四个原始字段。`--require-live` 还要求连续竞价或收盘集合竞价时段及 30 秒内的行情。盘后可省略这个选项，此时仅验证可用快照的一致性。

行情样本、成交分项和逐笔数据的独立核验见[行情口径与核验](market-data.md#实测与排查)。
