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
