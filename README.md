<img src="docs/assets/logo.png" alt="" width="64" align="right" />

# AlphaPulse

本地优先的 A 股投研终端。查看行情与自选，按条件选股、验证策略，把交易计划和复盘记录保存在自己的电脑上。

[下载 Windows 桌面端](https://github.com/lee-lipeng/AlphaPulse/releases/latest) · [桌面安装指南](desktop/README.md) · [部署 Web 版](docs/DEPLOYMENT.md) · [架构与开发](docs/HLD.md) · [安装包验收](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/desktop-acceptance.yml)

## 开始使用

- **Windows x64**　下载同一发布页的 `x64-setup.exe` 或 `x64_zh-CN.msi`，任选一种。内置 Python 后端和官方插件。校验方法见[安装指南](desktop/README.md)。
- **浏览器**　按 [Compose 部署说明](docs/DEPLOYMENT.md#docker-compose) 设置交互密钥并启动容器，打开 [本机工作台](http://127.0.0.1:15173)。
- **源码开发**　准备 Python 3.12、uv 和 [Node.js 24](.node-version)。在仓库根目录运行 Windows 的 `.\scripts\dev.ps1` 或 macOS、Linux 的 `bash scripts/dev.sh`。前端默认使用端口 `15173`，后端使用 `18000`。

首次使用时，在「系统与集成中心」检查数据源和同步任务。按 `Ctrl+K` 搜索证券，按 `G` 打开工作台导航。需要 AI 分析时再配置模型。行情源、模型和消息推送可能访问外部服务。

个人配置和本地数据的保存位置随启动方式而异，详见[数据目录与备份](docs/DEPLOYMENT.md#数据目录)。

## 从行情到复盘

| 要做的事 | 工作台 | 主要功能 |
| --- | --- | --- |
| 看市场和个股 | 市场总览、个股分析 | 指数与涨跌分布、自选与持仓、分时、K 线、筹码 |
| 跟踪盘中变化 | 盘中实战室、短线情绪与联动 | 集合竞价、异动、盯盘墙、连板梯队、板块联动 |
| 查跨市场信息 | 趋势 · ETF · 期权、全球宏观与资讯 | 趋势宽度、衍生品、宏观序列、快讯与公告 |
| 验证策略 | 选股与回测 | 构建筛选条件、组合回测、[因子研究](docs/STRATEGY_RESEARCH.md) |
| 记录与复查 | 复盘与进化、AI 深度研报 | 每日复盘、决策回放、[参数调整与回滚](docs/EVOLUTION_ADAPTATION.md)、研报归档 |
| 管理数据与服务 | 系统与集成中心 | 数据同步、模型、推送、插件、备份和桌面更新 |

组合回测用复权价格生成信号，用不复权行情模拟成交。缺少成交价或历史上市证据时，先核对[历史数据与补数方法](docs/security-listings.md)。

## 开发与接入

| 入口 | 内容 |
| --- | --- |
| [系统架构](docs/HLD.md) · [功能与验收](docs/SRS.md) | 模块职责、数据流、验证边界 |
| [业务操作与 AI](docs/AI_OPERATIONS.md) | 类型化客户端、助手审批、后台作业、MCP 只读查询 |
| [Python 插件](plugins/README.md) · [Magpie 网关](integrations/magpie-plugin-alphapulse/README.md) | 用户扩展、模型配置 |
| [测试指南](frontend/tests/README.md) · [源码 CI](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/verify.yml) | 离线回归、前后端联测、Windows 成品验收 |

AlphaPulse 用于研究与复盘，不提供自动下单功能，输出不构成投资建议。采用 [MIT 许可证](LICENSE)。
