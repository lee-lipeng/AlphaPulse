# 前端离线回归

在 `frontend` 中执行：

```sh
npm ci
npm run build
python -m pip install playwright
python -m playwright install chromium
python tests/offline_ui_regressions.py
```

可附上用例名仅运行部分测试，例如 `python tests/offline_ui_regressions.py switch sizer`，也可用 `CHROME_PATH` 指定现有 Chromium。脚本会加载生产构建产物，拦截 HTTP 和 WebSocket，使用构造数据验证页面和请求载荷，不需启动后端、连接实盘、提供密钥或配置推送通道。

当前包含 26 项离线回归用例，覆盖 `dynamic_submission`、`extension_catalog`、`operation_center`、`operation_resume`、`assistant_operations`、`assistant_reference_refresh`、`workspaces`、`factor_picker`、`plugin_rescan`、`virtual_screener`、`job_retry_identity`、`overview_budget`、`desktop_deferred_home`、`review`、`missing_review`、`switch`、`sizer`、`socket`、`intraday_ticks`、`settings`、`eod_receipt`、`desktop_updater`、`mobile`、`watchlist_search`、`legacy_routes` 和 `live_alerts_detail`。旧路由用例校验 16 条跳转、查询参数保留和工作台选中状态。

`workspaces` 检查十个工作台在 1280 和 1440 宽度下的主容器与文档溢出，并切换盯盘窄边栏。`virtual_screener` 从 202 回执轮询到 500 行离线结果，检查可见行数量、方向键和末行滚动。`overview_budget` 统计首页正常响应场景的初次请求，故障重试另计。还会切换 ST 口径，在初次情绪补取缺项后立即连点刷新并按 R，检查在途请求合并、筛选不回退，以及驾驶舱与涨跌样本的新引用。`desktop_deferred_home` 模拟桌面服务延迟就绪和自选查询超时，检查单项重试、断线时的宿主状态以及重连后的分组刷新。可在脚本文件名后添加上述测试名选跑。

`job_retry_identity` 检查连接中断后复用提交编号、明确失败后使用新编号。`dynamic_submission` 验证保存与后续扫描回执分离，`operation_resume` 验证同一标签页重载后恢复任务。`extension_catalog` 核对 REST 与 MCP 目录的边界，`assistant_reference_refresh` 覆盖同值、部分更新和没有引用的响应。`overview_budget` 还会切换 ST 筛选，核对首页、行情条和交给助手的引用，并断言切换期间不会将旧样本放在新口径下。

## 助手与后台作业联测

在已具备后端依赖和 Playwright 的 Python 环境中，构建前端后从 frontend 目录运行 `python tests/operation_stack.py`。测试在临时目录创建独立 V1 数据库，在本机随机端口启动 HTTP 服务，退出后自动关闭。Chrome 使用真实的同源 SSE、草案、确认与作业接口。模型返回、行情采集和无关页面请求采用测试数据。

脚本先创建一个自选分组草案，再通过 search 和 invoke 提交日线补齐草案。浏览器修改分组名称，分别确认两项操作，验证确认前没有写入、确认后只写入修改后的组名、采集仅执行一次，最后从任务中心查看作业结果。

归档口径与手写 HTTP 入口检查使用项目指定的 Node 24。

```sh
node --test tests/portfolio_archive.test.mjs tests/operation_contract.test.mjs
```
