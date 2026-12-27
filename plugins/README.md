# AlphaPulse 第三方插件开发指南

### 盘中策略扩展边界

盘中引擎的七个内置实现位于 `backend/app/strategies/strat_*.py`。扩展时继承 `BaseIntradayStrategy`，通过 `evaluate(ctx)` 返回信号列表或对应协程。在引擎装配阶段使用 `engine.strategies.register(instance, replace=True)` 显式替换同编号实现，重复注册默认报错。尾盘策略通过 `ctx.outputs["window_active"]` 返回时段状态，封单策略通过 `ctx.outputs["seal_decay_alerts"]` 返回告警。新增独立编号还需要登记闸门规则、元信息和总览展示，单独放置文件不会自动进入交易时段调度。


> [返回项目首页](../README.md) · [系统架构设计](../docs/HLD.md)

插件若通过 REST 读取普通 JSON，默认仍可使用原响应结构。主动传入 `X-Api-Envelope: v2` 后读取 `data`，并用 `meta.request_id` 对照服务日志。MCP JSON-RPC、SSE 和文件下载保留原协议。调用受保护的导出接口时通过请求头传入密钥，避免附加到下载链接。

AlphaPulse 采用**零侵入热插拔插件架构**：无需修改任何核心源码，只需在 `plugins/` 对应子目录下放置 `.py` 模块并导出 `register(manager)` 函数，即可在界面 **「系统设置 → 插件与运行状态」** 点击 **「热重载插件」** 即时生效并动态启停。

> [!NOTE]
> - 文件名以 `_` 开头的脚本（如 `_example_indicator.py`、`_example_strategy.py`、`_example_agent.py`、`_example_tool.py`）作为参考模板默认跳过加载；复制一份并去掉前缀 `_` 后点击「热重载插件」即可启用。
> - 通过 `uv tool install ./backend` 或 Windows 全量一体桌面安装包部署时，仓库内置的 **14 个官方插件**已随包自动加载；用户新增或同名覆写的自定义插件默认放置于 `~/.alphapulse/plugins/<category>/`（Windows 为 `%USERPROFILE%\.alphapulse\plugins\<category>\`）。

---

## 六大插件扩展点

| 子目录 | 扩展能力 | 继承基类 | 分类枚举 | 参考模板 |
| :--- | :--- | :--- | :--- | :--- |
| `plugins/providers/` | 自定义免费行情 / K 线 / 公告数据源 | `app.providers.base.BaseDataProvider` | `PluginCategory.PROVIDER` | — |
| `plugins/indicators/` | 自定义 K 线主图叠加 / 副图技术指标 | `app.engines.technical.BaseIndicator` | `PluginCategory.INDICATOR` | [_example_indicator.py](indicators/_example_indicator.py) |
| `plugins/strategies/` | 自定义量化选股与组合回测策略 | `app.strategies.base.BaseStrategy` | `PluginCategory.STRATEGY` | [_example_strategy.py](strategies/_example_strategy.py) |
| `plugins/notifiers/` | 自定义社交推送 / Webhook 渠道（支持声明式表单） | `app.notifiers.base.BaseNotifier` | `PluginCategory.NOTIFIER` | — |
| `plugins/agents/` | 自定义多空辩论 AI 分析师角色 | `app.ai.base_agent.BaseAnalystAgent` | `PluginCategory.AGENT` | [_example_agent.py](agents/_example_agent.py) |
| `plugins/tools/` | 自定义统一数据工具（同步暴露至 AI 副驾驶 / MCP / REST） | `app.tools.base.BaseDataTool` | `PluginCategory.TOOL` | [_example_tool.py](tools/_example_tool.py) |

---

## 内置开箱官方插件清单（14 个）

以下官方插件已随仓库默认启用，可在 **「系统设置 → 插件与运行状态」** 随时热重载或切换启停：

| 扩展类别 | 插件文件 | 核心能力 |
| :--- | :--- | :--- |
| **技术指标** | [kama_indicator.py](indicators/kama_indicator.py) | KAMA 考夫曼自适应均线（主图叠加） |
| **技术指标** | [rsrs_timing.py](indicators/rsrs_timing.py) | RSRS 阻力支撑相对强度择时指标（副图） |
| **技术指标** | [chan_structure.py](indicators/chan_structure.py) | 缠论笔与中枢上下轨 ZG / ZD（主图叠加） |
| **选股与回测** | [shrink_pullback_low_risk.py](strategies/shrink_pullback_low_risk.py) | 强势回踩低阻波段策略（同时支持选股与组合回测） |
| **AI 辩论专家** | [fundamental_auditor.py](agents/fundamental_auditor.py) | 财报质量与排雷审计官（并发接入个股 7+N 多空对抗辩论） |
| **AI 辩论专家** | [global_macro_strategist.py](agents/global_macro_strategist.py) | 全球宏观与跨境资金策略师（将美元净流动性、TIPS 实际利率、桥水四象限、美元微笑与黑天鹅红线注入个股 7+N 多空对抗辩论） |
| **推送渠道** | [telegram_notifier.py](notifiers/telegram_notifier.py) | Telegram Bot API 推送渠道（支持自定义反代） |
| **推送渠道** | [discord_notifier.py](notifiers/discord_notifier.py) | Discord Webhook 富卡片 Embed 推送渠道 |
| **推送渠道** | [bark_notifier.py](notifiers/bark_notifier.py) | iOS Bark 极速弹窗推送（P0 信号支持时效提醒） |
| **统一数据工具** | [alt_alpha_factors.py](tools/alt_alpha_factors.py) | A 股另类预期差因子（股东户数筹码沉淀 / 机构调研 / PEAD） |
| **统一数据工具** | [reflective_memory_tool.py](tools/reflective_memory_tool.py) | 个人历史交易反思记忆与错题本召回工具 |
| **统一数据工具** | [etf_rotation_plugin.py](tools/etf_rotation_plugin.py) | 全天候 17 只多资产 ETF 动量轮动、RSRS 择时与溢价雷达 |
| **统一数据工具** | [convertible_bond_radar.py](tools/convertible_bond_radar.py) | 全市场可转债双低排行、强赎红灯、下修博弈与正股联动雷达 |
| **统一数据工具** | [factor_ic_lab.py](tools/factor_ic_lab.py) | 本地 DuckDB 单因子 RankIC / IC_IR / 分组多空有效性实验室 |

---

## 快速开发三步走

1. 在 `plugins/<category>/` 下新建非 `_` 开头的 `.py` 文件，继承对应基类并实现核心方法；
2. 在模块顶层导出 `register(manager: PluginManager) -> None`，通过 `manager.register(PluginDescriptor(...))` 注册插件元数据与实例；
3. 进入 Web 端 **「系统设置 → 插件与运行状态」** 点击 **「热重载插件」**（或调用 `POST /api/v1/system/plugins/reload`），在页面实时查看加载状态与异常诊断（无需重启后端）。

> [!WARNING]
> 若插件涉及用户可配置的外部 URL（如自定义推送 Webhook、反代地址），必须在 `validate_config()` 中调用 `app.core.net_guard.validate_outbound_url()` 执行出站 SSRF 防护校验，并将敏感字段名声明在 `secret_fields` 中以确保加密落库与接口脱敏。

---

## 各扩展点代码模板

<details>
<summary><strong>1. 自定义技术指标插件（plugins/indicators/）</strong></summary>

```python
import numpy as np
import polars as pl
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.technical import BaseIndicator


class Roc20Indicator(BaseIndicator):
    indicator_id = "roc20"
    name = "20日动量 (ROC20)"
    overlay = False  # True 叠加在主图 K 线；False 作为副图序列

    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        closes = df["close"].to_numpy().astype(np.float64)
        vals = [
            None if (i < 20 or closes[i - 20] <= 0) else round((c / closes[i - 20] - 1) * 100, 2)
            for i, c in enumerate(closes)
        ]
        return {"roc20": vals}


def register(manager: PluginManager) -> None:
    manager.register(
        PluginDescriptor(
            plugin_id="roc20",
            name="20日动量指标",
            category=PluginCategory.INDICATOR,
            version="1.0.0",
            builtin=False,
            description="计算收盘价相对 20 交易日前的涨跌幅动量",
            author="YourName",
            instance=Roc20Indicator(),
        )
    )
```

</details>

<details>
<summary><strong>2. 自定义量化选股策略插件（plugins/strategies/）</strong></summary>

`evaluate(snapshot)` 接收单只股票最新因子快照（含 `close`、`pct_chg`、`ret_5d`、`ret_20d`、`above_ma20`、`above_ma60`、`ma_bullish`、`macd_hist`、`rsi14`、`bias20`、`volume_ratio`、`rps20`、`pocket_pivot`、`pe_ttm`、`pb`、`turnover_rate` 等），返回 `(是否命中, 0~100 评分, 命中理由列表)`：

```python
from typing import Any
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.strategies.base import BaseStrategy


class GentleUptrendStrategy(BaseStrategy):
    strategy_id = "ext_gentle_uptrend"
    name = "温和放量多头趋势"
    category = "插件扩展"
    description = "价格站上 20/60 日线、RSI 位于 50~70 且量比 >= 1.1"

    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        ok = (
            snapshot.get("above_ma20") == 1.0
            and snapshot.get("above_ma60") == 1.0
            and 50.0 <= float(snapshot.get("rsi14", 0.0)) <= 70.0
            and float(snapshot.get("volume_ratio", 0.0)) >= 1.1
        )
        return (True, 82.0, ["站上MA20/MA60", "RSI健康区", "温和放量"]) if ok else (False, 0.0, [])


def register(manager: PluginManager) -> None:
    strat = GentleUptrendStrategy()
    manager.register(
        PluginDescriptor(
            plugin_id=strat.strategy_id,
            name=strat.name,
            category=PluginCategory.STRATEGY,
            version="1.0.0",
            builtin=False,
            description=strat.description,
            instance=strat,
        )
    )
```

</details>

<details>
<summary><strong>3. 自定义社交推送通道插件（plugins/notifiers/）</strong></summary>

继承 `BaseNotifier` 并声明 `config_schema` 与 `secret_fields`，系统前端会自动渲染动态配置表单并对密钥字段执行本地加密与掩码回显：

```python
from typing import Any
import httpx
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.notifiers.base import BaseNotifier, NotificationPayload


class CustomWebhookNotifier(BaseNotifier):
    channel_type = "custom_webhook"
    display_name = "自定义 Webhook 通道"
    description = "将金融预警消息以标准 JSON 推送至任意自定义 HTTP 接口"
    config_schema = (
        {"key": "webhook_url", "label": "Webhook URL", "type": "url", "required": True, "secret": True, "placeholder": "https://example.com/hook"},
    )
    secret_fields = frozenset({"webhook_url"})

    def validate_config(self, config: dict[str, Any]) -> None:
        from app.core.net_guard import validate_outbound_url
        validate_outbound_url(str(config.get("webhook_url") or ""), require_https=True)

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(
                config["webhook_url"],
                json={"title": payload.title, "summary": payload.summary, "body": payload.markdown_body},
            )
            if not (200 <= resp.status_code < 300):
                raise RuntimeError(f"Webhook HTTP {resp.status_code}: {resp.text[:200]}")


def register(manager: PluginManager) -> None:
    notifier = CustomWebhookNotifier()
    manager.register(
        PluginDescriptor(
            plugin_id=notifier.channel_type,
            name=notifier.display_name,
            category=PluginCategory.NOTIFIER,
            version="1.0.0",
            builtin=False,
            description=notifier.description,
            instance=notifier,
        )
    )
```

</details>

<details>
<summary><strong>4. 自定义数据源、AI 分析师与统一数据工具说明</strong></summary>

- **数据源插件（`plugins/providers/`）**：继承 `app.providers.base.BaseDataProvider`，声明 `provider_id`、`display_name`、`priority`（越小越优先）与 `capabilities`，按需覆写 `fetch_spot_quotes` / `fetch_daily_bars` / `fetch_period_bars`，系统多源路由与熔断降级器会自动纳管。
- **AI 分析师插件（`plugins/agents/`）**：参考 [plugins/agents/_example_agent.py](agents/_example_agent.py) 以及内置的 [fundamental_auditor.py](agents/fundamental_auditor.py) 与 [global_macro_strategist.py](agents/global_macro_strategist.py)。
- **统一数据工具插件（`plugins/tools/`）**：参考 [plugins/tools/_example_tool.py](tools/_example_tool.py)；注册后自动同步暴露给右侧 AI 副驾驶 Function Calling、HTTP/Stdio MCP Server 与 Open REST Tool Gateway。

</details>
