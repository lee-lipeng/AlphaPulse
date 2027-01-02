# 系统架构

[项目首页](../README.md) · [新增业务操作](AI_OPERATIONS.md#新业务接入) · [部署与数据目录](DEPLOYMENT.md)

浏览器和 Windows 桌面端使用同一套 React 页面。FastAPI 主服务负责业务处理、数据访问和后台作业。桌面端由 Tauri 启动内置服务，浏览器版可以通过 Nginx 或后端直接托管页面。

```mermaid
flowchart TD
    Desktop["Tauri 桌面端"] --> UI["React 工作台"]
    Browser["浏览器"] --> UI
    UI -->|"HTTP / SSE / WebSocket"| API["FastAPI 主服务"]
    MCP["外部 REST / MCP 客户端"] -->|获准的只读查询| API
    API --> Tools["数据工具注册表 · 按调用身份筛选"]
    Tools --> Ops["业务操作与权限检查"]
    Tools --> Plugins["已授权的只读插件"]
    API --> Ops
    API --> Dedicated["专用接口"]
    Assistant["AI 助手"] --> Ops
    Ops -->|助手发起变更| Approvals["变更预览与确认"]
    Ops -->|直接提交的长任务| Tasks["持久作业队列"]
    Approvals --> Tasks
    Ops --> Engines["业务引擎"]
    Approvals --> Engines
    Tasks --> Engines
    Dedicated --> Engines
    Engines --> Providers["行情与数据源"]
    Engines --> DB["SQLite 或 PostgreSQL"]
    Engines --> Lake["DuckDB 与 Parquet"]
```

## 业务请求如何执行

1. **声明**　[领域模块](../backend/app/domains/)和 [QueryRouter](../backend/app/operations/__init__.py) 声明操作名、参数、返回值、可见性和执行方式。启动时发现并校验操作，重名会报错。
2. **接入**　[生成器](../backend/scripts/generate_operations.py)生成前端请求类型、路径与失效标签。页面和助手共用声明。凭据、备份、审批等保留[专用接口](../backend/scripts/dedicated_routes.txt)，避免把敏感操作暴露给模型。
3. **鉴权**　[请求入口](../backend/app/main.py)只允许外部身份读取显式公开的查询。[交互会话](../backend/app/operations/actions.py)约束私人数据、审批与作业归属。[助手](../backend/app/ai/copilot.py)按会话和运行编号定位正在执行的对话。
4. **执行**　查询读取数据，计算先校验资源预算。助手发起的业务变更先生成草案，用户核对后确认。长任务写入[作业队列](../backend/app/operations/jobs.py)，客户端凭回执查询状态。
5. **回读**　[客户端](../frontend/src/lib/apiClient.ts)在写入后清理失效的查询。回执丢失时，原操作重试复用提交编号。主服务中断后，队列中尚未执行的任务可继续处理，执行中断的任务标记为 `unknown`，由用户核实实际结果后决定是否重提。

## 数据与运行边界

| 组件 | 负责的内容 | 关键约束 |
| --- | --- | --- |
| [应用容器](../backend/app/container.py) | 装配服务、缓存、任务与调度 | 同一数据目录只运行一个主服务，退出时统一回收 |
| [业务库](../backend/app/storage/db.py) | 自选、持仓、复盘、策略、审批和作业 | 默认 SQLite。可选 PostgreSQL 使用独立 schema 和主服务互斥锁 |
| [行情库](../backend/app/storage/lake.py) | 行情、指标和历史样本 | 独立读取可并行，共享主连接的写入串行处理 |
| [数据路由](../backend/app/providers/router.py) | 选择数据源并处理超时与降级 | 保留来源、可知时间和缺失状态；不复权成交价补数见[部署与数据管理](DEPLOYMENT.md#历史成交价补数) |
| [数据工具注册表](../backend/app/tools/registry.py) | 汇总领域查询和已启用的工具插件，供终端、REST 与 MCP 使用 | 发布工具与开放原始路由分开声明。执行时再次检查权限并过滤本机字段。数据源、工具与 MCP 资源各自计数 |
| [个人备份](../backend/app/core/backup.py) | 加密导出和恢复指定业务字段 | 新表和新列须单独审核，恢复在事务内完成 |
| [插件管理](../backend/app/core/plugin_manager.py) | 加载官方插件和用户扩展 | 插件运行在应用进程内，信任与对外可见性分别管理 |
| [桌面宿主](../desktop/src-tauri/src/lib.rs) | 内置运行时、后端和托盘生命周期 | 安装阶段准备运行时，启动时检查清单。关闭窗口驻留托盘，彻底退出时回收受管后端 |

## 修改代码时从哪里开始

| 需求 | 入口 | 重点验证 |
| --- | --- | --- |
| 增加业务操作 | [操作接入](AI_OPERATIONS.md) | 输入校验、外部字段、审批或幂等、前端生成物 |
| 新增行情源或指标 | [数据源接口](../backend/app/providers/base.py) · [插件指南](../plugins/README.md) | 交易日、单位、缺失值、来源与失败回退 |
| 修改策略 | [盘中策略](../backend/app/strategies/) · [自进化引擎](../backend/app/engines/evolution/) | 当前周期参数、限幅、回测成交价与回滚 |
| 更新应用版本 | [VERSION](../VERSION) · [同步脚本](../scripts/sync-version.py) | [版本迭代与打包](../desktop/README.md#版本迭代与打包)，保持应用版本和数据目录代际独立 |
| 调整页面 | [路由](../frontend/src/App.tsx) · [导航](../frontend/src/components/layout/navConfig.ts) | 键盘与鼠标交互、刷新、会话和错误提示 |
| 修改桌面端 | [打包脚本](../scripts/build-desktop.ps1) · [安装验收](../.github/workflows/desktop-acceptance.yml) | 宿主与后端版本、用户数据、冷启动和卸载 |
