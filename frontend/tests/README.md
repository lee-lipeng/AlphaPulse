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

当前包含 12 项离线回归用例：`workspaces`、`virtual_screener`、`overview_budget`、`review`、`missing_review`、`switch`、`sizer`、`socket`、`settings`、`mobile`、`watchlist_search`、`legacy_routes`。旧路由用例校验 16 条跳转、查询参数保留和工作台选中状态。

`workspaces` 检查十个工作台在 1280 和 1440 宽度下的主容器与文档溢出，并切换盯盘窄边栏。`virtual_screener` 使用 500 行离线数据检查可见行数量、方向键和末行滚动。`overview_budget` 统计首页正常响应场景的初次请求，故障重试另计。可在脚本文件名后添加上述测试名选跑。

归档口径的离线单元测试使用项目指定的 Node 24：

```sh
node --test tests/portfolio_archive.test.mjs
```
