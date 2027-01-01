# 功能与验收

AlphaPulse 面向个人证券研究和交易复盘。用户自行选择数据源与模型。系统提供数据展示、分析和模拟验证，不连接券商下单。

## 工作台

下表按[导航配置](../frontend/src/components/layout/navConfig.ts)和[工作台标签](../frontend/src/pages/WorkspaceHubs.tsx)组织。先按 `G`，再按对应字母打开工作台。

| 工作台 | 路径 | 快捷键 | 验收重点 |
| --- | --- | --- | --- |
| 市场总览 | `/` | O | 查看指数、涨跌样本、自选和持仓。切换 ST 口径后，图表和助手引用保持一致 |
| 盘中实战室 | `/battle` | B | 切换盘中机会、集合竞价和盯盘墙。区分观察、信号和未就绪数据 |
| 短线情绪与联动 | `/short-term` | S | 切换连板、情绪、板块联动和资金异动，核对交易日与数据来源 |
| 个股分析 | `/stock/:symbol` | T | 切换证券和周期时，价格、图表、筹码与计划引用同一标的 |
| 趋势 · ETF · 期权 | `/markets` | M | 查看趋势周期、行业轮动、ETF 份额和衍生品，分别注明统计时间与单位 |
| 全球宏观与资讯 | `/macro` | W | 区分宏观观察日、披露时间和公告来源，不把缺失值解释成零 |
| 选股与回测 | `/screener` | F | 编辑条件、发起扫描并查看作业。回测区分信号价格和成交价格，保留成本与滑点 |
| 复盘与进化 | `/review` | V | 按交易日保存复盘。自适应参数先校验再保存，策略提案可审批、观察和回滚 |
| AI 深度研报 | `/research-ai` | I | 流式展示研判，查看研报归档。模型失败时保留可识别的错误状态 |
| 系统与集成中心 | `/settings` | C | 管理外观、模型、数据同步、插件、预警和接口。桌面环境还提供更新管理 |

## 跨页面规则

| 场景 | 应满足的条件 | 相关用例 |
| --- | --- | --- |
| 行情不完整 | 单项失败允许独立重试。显示来源和可用范围，不能把过期样本当作今天的数据 | [首页交付](../backend/tests/test_overview_delivery.py) · [市场数据](../backend/tests/test_market_data_integrity.py) |
| 历史回测 | 按当时的上市区间使用样本，缺少成交依据时说明原因。修改筛选条件后清除失效摘要 | [上市区间](../backend/tests/test_security_listing_lifecycle.py) · [原始成交价](../backend/tests/test_raw_portfolio_execution.py) |
| 助手与外部访问 | 外部只开放获准的只读查询。插话、停止、审批与任务查询均受会话约束 | [权限与并发](../backend/tests/test_interactive_access.py) |
| 变更与长任务 | 助手写入先展示差异。丢失回执时避免重复提交。执行结果不明时保留核实入口 | [后台作业](../backend/tests/test_operation_jobs.py) · [助手联测](../frontend/tests/operation_stack.py) |
| 备份恢复 | 只导出清单内字段，拒绝错误口令。写入失败时回滚 | [个人备份](../backend/tests/test_backup_contract.py) |
| 桌面端 | 安装后就绪，页面可读写。彻底退出释放端口，重启后保留设置，卸载后清除程序文件和注册项 | [运行时](../backend/tests/test_runtime_bundle.py) · [安装验收](../.github/workflows/desktop-acceptance.yml) |

## 如何复验

[源码 CI](../.github/workflows/verify.yml)覆盖 Windows、Linux、PostgreSQL、前端构建与离线交互。[测试指南](../frontend/tests/README.md)说明如何复现页面回归、前后端联测和已发布安装包验收。真实模型和行情的单独核验见[业务接入](AI_OPERATIONS.md#真实服务验收)。

回测只覆盖本地已有数据，样本限制见[历史行情](security-listings.md)。策略试验和固定区间收益请结合[研究方法](STRATEGY_RESEARCH.md)解读。
