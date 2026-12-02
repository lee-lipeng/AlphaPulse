# AlphaPulse 第三方插件开发指南 (`plugins/`)

AlphaPulse 内置热插拔插件发现机制：**无需修改内核代码**，只需在对应子目录下放置 `.py` 模块并导出 `register(manager)` 函数，后端启动时即会自动扫描注册，并在 Web / 桌面端 **「系统设置 → 插件中心」** 中支持动态启用或禁用。

> **加载约定**：文件名以 `_` 开头的脚本（例如 `_example_indicator.py`、`_example_strategy.py`）默认作为示例模板跳过加载；复制并去掉前缀 `_` 后重启服务即可生效。

---

## 六大插件扩展点

| 子目录 | 扩展能力 | 需继承基类 | 对应分类枚举 |
| :--- | :--- | :--- | :--- |
| `plugins/providers/` | 自定义免费行情 / 历史 K 线 / 公告数据源 | `app.providers.base.BaseDataProvider` | `PluginCategory.PROVIDER` |
| `plugins/indicators/` | 自定义技术分析指标（输出至个股 K 线与选股） | `app.engines.technical.BaseIndicator` | `PluginCategory.INDICATOR` |
| `plugins/strategies/` | 自定义量化选股策略（出现在「多策略选股」列表） | `app.strategies.base.BaseStrategy` | `PluginCategory.STRATEGY` |
| `plugins/notifiers/` | 自定义社交软件 / Webhook / 通知推送渠道 | `app.notifiers.base.BaseNotifier` | `PluginCategory.NOTIFIER` |
| `plugins/agents/` | 自定义 AI 投研分析师角色 | 自定义角色对象（供多智能体流水线扩展） | `PluginCategory.AGENT` |
| `plugins/tools/` | 自定义统一数据工具（自动同时暴露至 AI 助手 Function Calling、MCP Server 与 `/api/v1/tools/*`） | `app.tools.base.BaseDataTool` | `PluginCategory.TOOL` |

---

## 开发步骤（以各扩展点为例）

### 1. 自定义技术指标插件 (`plugins/indicators/`)

参考模板：[plugins/indicators/_example_indicator.py](indicators/_example_indicator.py)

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

---

### 2. 自定义量化选股策略插件 (`plugins/strategies/`)

参考模板：[plugins/strategies/_example_strategy.py](strategies/_example_strategy.py)

`evaluate(snapshot)` 接收单只股票的最新因子快照（包含 `close`、`pct_chg`、`ret_5d`、`ret_20d`、`above_ma20`、`above_ma60`、`ma_bullish`、`macd_hist`、`rsi14`、`bias20`、`volume_ratio`、`rps20`、`pocket_pivot`、`pe_ttm`、`pb`、`turnover_rate` 等），返回 `(是否命中, 0~100 评分, 命中理由列表)`：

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

---

### 3. 自定义社交推送通道插件 (`plugins/notifiers/`)

继承 `app.notifiers.base.BaseNotifier`，实现 `validate_config(config)` 与异步 `send(config, payload)` 即可自动出现在 **「推送通道」** 下拉列表中（如接入 Telegram、Discord、Bark 或内部 IM）：

```python
from typing import Any
import httpx
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.notifiers.base import BaseNotifier, NotificationPayload, SendResult

class CustomWebhookNotifier(BaseNotifier):
    channel_type = "custom_webhook"
    display_name = "自定义 Webhook 通道"
    description = "将金融预警消息以标准 JSON 推送至任意自定义 HTTP 接口"

    def validate_config(self, config: dict[str, Any]) -> None:
        if not str(config.get("webhook_url") or "").startswith(("http://", "https://")):
            raise ValueError("请提供合法的 http/https webhook_url")

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> SendResult:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(
                config["webhook_url"],
                json={"title": payload.title, "summary": payload.summary, "body": payload.markdown_body},
            )
            ok = 200 <= resp.status_code < 300
            return SendResult(success=ok, status_code=resp.status_code, detail=resp.text[:200])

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

---

### 4. 自定义数据源插件 (`plugins/providers/`)

继承 `app.providers.base.BaseDataProvider`，声明 `provider_id`、`display_name`、`priority`（数字越小优先级越高）及支持的能力集 `capabilities`，按需覆写 `fetch_spot_quotes` / `fetch_daily_bars` / `fetch_period_bars` 并在 `register(manager)` 中以 `PluginCategory.PROVIDER` 注册，系统路由与熔断降级器会自动纳管。

---

## 调试与生效验证

1. 将插件文件放入对应子目录（确保不以 `_` 开头），重启 AlphaPulse 后端；
2. 后端启动日志中出现 `已动态加载 N 个外部扩展插件` 即表示加载成功；
3. 打开 **「系统设置 → 插件中心」** 可查看插件版本、描述，并可随时在线切换启停状态。
