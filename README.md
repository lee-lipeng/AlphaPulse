<p align="center">
  <img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="104" height="104" />
</p>

<h1 align="center">AlphaPulse</h1>

<p align="center">
  <strong>v1.0.0</strong> · 开源、本地优先（Local-First）、零付费数据源的 <strong>A 股全周期智能投研与交易决策工作台</strong><br />
  支持 Web 端与 Windows / macOS / Linux 原生桌面客户端
</p>

AlphaPulse 面向进阶个人交易者与本地投研爱好者，将 **盘前计划 → 集合竞价 → 盘中策略与风控 → 资金情绪复盘 → 趋势轮动选股 → AI 深度辩论 → 社交软件推送** 整合在一个纯本地运行的专业终端中。所有行情数据均来自免费公开渠道，所有 API Key 与推送密钥均经本地加密保存，不依赖任何付费行情接口或云端账号。

---

## 核心功能一览

| 使用阶段              | 工作台                                                                                     | 核心能力                                                                                                                                                                                                                                                                                                       |
| :-------------------- | :----------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **盘前筹备**    | 盘前作战图 & 集合竞价 (`/auction`)                                                       | `08:30–09:30` 自动展开四宫格：隔夜全球映射（A50 / 中概金龙 / 费城半导体 / 汇率 / 大宗商品）、持仓与自选股隔夜巨潮公告红黄灯扫描、昨日复盘观察池实时竞价核验、今日开盘策略基调；支持 `09:19:50` / `09:20:08` / `09:25:05` 集合竞价真实切片对比                                                         |
| **盘中实战**    | 盘中实战策略台 (`/intraday`)                                                             | **大盘红绿灯总闸门**（进攻 / 结构分歧 / 退潮防守，自动给出仓位上限并锁定高风险策略）+ **七大 A 股 T+1 实战策略**（主线一字联动套利、早盘真·弱转强、VWAP 首踩低吸、人气股首阴反包、14:30 尾盘先手、打板封单质量与防炸撤单雷达、本地持仓正 T / 倒 T 降本）+ 一键「以损定仓」测算与历史 T+1 胜率验证 |
| **盘口与情绪**  | 市场全景 (`/`) · 异动与资金 (`/anomaly`) · 连板与情绪 (`/sentiment`)               | 核心指数实时跳价、自选分组管理与本地模拟持仓风控账本；盘中异动脉冲流、细分主线五维共振作战矩阵、真实板块/个股主力资金流与量价背离；涨跌停四池、剔除 ST 真实晋级率、严重异常波动（10日+100%/30日+200%）监管红线测算与龙虎榜                                                                                     |
| **中线与择时**  | 趋势与左右侧 (`/trend`) · 国家队与宽基 (`/national-etf`) · 个股分析 (`/technical`) | 市场宽度演进、风格轮动矩阵、**行业 RRG 相对轮动四象限图**与高拥挤度警示；个股左侧安全边际（含防接飞刀熔断）与右侧趋势动量（含 ATR 止损与盈亏比）同屏对比；宽基 ETF 份额净申购与三因子疑似护盘监测；多周期 K 线、5 周期共振、常驻筹码分布、五档盘口与巨潮公告排雷                                         |
| **选股与复盘**  | 多策略选股 (`/screener`) · 每日复盘 (`/review`) · 消息公告 (`/news`)               | 内置经典策略库 + **AI 自然语言转透明条件编排** + 历史胜率验证；每日复盘快照归档与历史任意交易日时空回放、昨日观察池兑现追踪、交易错题本盈亏归因与流式 AI 复盘                                                                                                                                            |
| **AI 投研协作** | 多角色投研 (`/agents`) · 全局 AI 副驾驶                                                 | 7 节点多空对抗辩论与研报归档追踪；任意页面按 `Ctrl+J` 唤出右侧停靠 AI 助手，自动感知当前页面与焦点股票上下文                                                                                                                                                                                                 |

---

## 快速上手

### 方式一：原生桌面客户端（推荐日常盯盘使用）

桌面客户端内置 **系统托盘常驻** 与 **本地服务自动拉起/回收**。点击窗口关闭按钮会默认最小化到托盘继续执行盘中定时预警与飞书推送，双击托盘随时唤起。

```bash
# 1. 初始化本地后端环境（首次运行执行一次）
cd backend && uv sync

# 2. 启动桌面端调试
cd ../desktop && npm install && npm run dev
```

打包独立安装包（Windows `.msi`/`.exe`、macOS `.dmg`/`.app`、Linux `.AppImage`/`.deb`）：

- **Windows**：`.\scripts\build-desktop.ps1`
- **macOS / Linux**：`bash ./scripts/build-desktop.sh`

详细桌面端说明与自定义后端路径配置请参见 [desktop/README.md](desktop/README.md)。

### 方式二：本地浏览器启动

```powershell
# Windows 一键启动
.\scripts\dev.ps1

# macOS / Linux 一键启动
bash ./scripts/dev.sh
```

启动后浏览器访问：`http://127.0.0.1:15173`。

### 方式三：Docker Compose 一键部署

```bash
cp .env.example .env
docker compose up -d --build
```

启动后访问 `http://127.0.0.1:15173`。生产运维、反向代理、HTTPS 与备份方案请参见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

---

## 功能使用与配置指南

### 1. 如何设置 AI 助手

AlphaPulse 的 AI 能力（个股流式诊股、每日 AI 复盘、自然语言选股、7 节点多空对抗辩论、全局侧边 AI 副驾驶）完全由你自行选择模型，支持以下两种接入方式：

#### 方式 A：在 Web / 桌面端直接配置各大模型厂商（直连模式）

1. 进入左侧导航 **「系统设置 → AI 模型网关」**，选择 **直连模式（LiteLLM Direct）**；
2. 填入任意已支持厂商的 API Key（支持 **DeepSeek、OpenAI、Anthropic Claude、Google Gemini、智谱 GLM、通义千问、硅基流动、OpenRouter** 以及本地 **Ollama**）；
3. 可按任务复杂度分别指定三档模型以兼顾速度与成本：
   - **默认模型（Default）**：用于个股诊股、每日复盘与常规对话（如 `deepseek/deepseek-chat`）；
   - **极速模型（Fast）**：用于自然语言选股编译与快速摘要；
   - **推理模型（Reasoning）**：用于多智能体多空对抗深度辩论（如 `deepseek/deepseek-reasoner`）；
4. 点击 **保存配置** 与 **测试连通性** 即可立即生效。所有密钥均自动加密保存，界面仅展示脱敏掩码。

#### 方式 B：一键接入本地 Magpie 统一网关

如果你使用 [Magpie](https://github.com/yetone/magpie) 管理多账号与模型池：

1. 在 **「系统设置 → AI 模型网关」** 填写 Magpie 地址（默认 `http://127.0.0.1:3425`），点击 **「一键探测并切入 Magpie 网关」**；
2. 也可将仓库内 [integrations/magpie-plugin-alphapulse](integrations/magpie-plugin-alphapulse/README.md) 添加至 Magpie 插件目录，之后在 Magpie 托盘中切换模型时，AlphaPulse 会实时监听 `~/.alphapulse/llm.json` 变更自动热重载，无需重启。

#### 进阶：接入外部 AI 客户端（双向 MCP）

在 **「系统设置 → 双向 MCP」** 中复制本地 MCP 端点（默认 `http://127.0.0.1:18000/api/v1/mcp/rpc`）及配置片段，即可让 Claude Desktop、Cursor 等外部 AI 客户端直接调用 AlphaPulse 的本地实时行情、情绪周期、策略选股与持仓风险工具。

---

### 2. 如何接入社交软件与自动化预警

进入左侧导航 **「推送通道」**，点击 **新建通道** 即可接入一个或多个推送渠道，支持按主题与优先级订阅，且全部内置防刷屏冷却去重：

| 渠道                                           | 必填配置项                                               | 推荐获取方式                                                                         |
| :--------------------------------------------- | :------------------------------------------------------- | :----------------------------------------------------------------------------------- |
| **飞书机器人（推荐·支持交互卡片 2.0）** | `Webhook URL`、可选 `签名密钥 Secret`                | 在飞书群 → 设置 → 群机器人 → 添加自定义机器人；强烈建议勾选「签名校验」并复制密钥 |
| **钉钉机器人**                           | `Webhook URL`、`加签密钥 Secret`                     | 在钉钉群 → 群设置 → 智能群助手 → 自定义机器人 → 安全设置勾选「加签」             |
| **企业微信 / 微信推送**                  | 企微群 `Webhook URL`，或 PushPlus / Server酱 `Token` | 企业微信群机器人，或绑定微信的 PushPlus / Server酱推送令牌                           |
| **电子邮箱（SMTP）**                     | SMTP 主机、端口、发件邮箱、授权码、收件邮箱              | QQ 邮箱 / 163 邮箱 / Gmail 开启 SMTP 后生成的独立应用授权码                          |

配置完成后点击 **「发送测试卡片」** 验证排版与连通性。随后在同一页面的 **「自动化定时与预警调度」** 区域可一键启停以下任务：

- **09:26 早盘竞价简报**：自动推送竞价定调、爆量先锋与弱转强名单；
- **盘中 60 秒动态结构预警**（30 分钟同事件冷却去重）：
  1. 自选股上下界价格触达预警；
  2. 本地模拟持仓股连续 ≥10 分钟跌破分时 `VWAP` 超 `-1.5%`；
  3. 持仓股跌破预设硬止损价或 `2 × ATR14` 追踪止损位；
  4. 持仓/自选涨停股买一封单 1 分钟内骤降 `≥ 50%` 防炸提醒；
  5. 全市场炸板率 `≥ 40%` 或 `IM` 期指贴水急扩系统性风险预警，以及国家队三因子疑似护盘触发；
- **15:35 每日复盘简报**：收盘后自动推送当日情绪周期、连板高度、主力方向与次日锚定观察池。

---

### 3. 数据源配置说明

- 系统默认内置多路免费公开行情源并自动健康打分与故障降级，**开箱即用，无需购买任何商业行情权限**。
- 可选增强：进入 **「系统设置 → 数据源管理」** 填入免费的同花顺「扶摇」API Key（`fuyao.aicubes.cn`），即可额外解锁扶摇竞价/龙虎榜/飙升异动与远端 MCP 能力；未填写时系统自动无缝走免密公共通道。
- 收盘后可在 **「市场全景」** 点击 **「全市场落湖」**（或等待每日 15:12 自动同步），将全市场 5,300+ 标的当日日线与估值写入本地数据湖，供选股回测与行业 RRG 毫秒级分析。

---

### 4. 常用全局快捷键

- `Ctrl + K`：全局命令面板（搜证券代码/拼音首字母、快速跳转页面、一键发起诊股/辩论）
- `Ctrl + J`：展开 / 收起右侧 AI 副驾驶
- `[`：折叠 / 展开左侧导航栏
- `G` 后紧跟单键：快速直达核心工作台（`G X` 盘中实战策略 · `G O` 市场全景 · `G A` 集合竞价 · `G M` 异动资金 · `G S` 连板情绪 · `G D` 趋势左右侧 · `G T` 个股分析）
- `?`：查看完整键盘快捷键一览

---

## 如何实现第三方插件

AlphaPulse 采用热插拔插件机制。**无需修改核心源码**，只需在 `plugins/` 对应子目录下新建 `.py` 文件并导出 `register(manager)` 函数，重启后即自动发现加载，且可在 Web **「系统设置 → 插件中心」** 随时动态启用或禁用。

支持的五大扩展点目录：

- `plugins/providers/`：自定义行情或公告数据源（继承 `BaseDataProvider`）
- `plugins/indicators/`：自定义技术指标（继承 `BaseIndicator`）
- `plugins/strategies/`：自定义量化选股策略（继承 `BaseStrategy`）
- `plugins/notifiers/`：自定义推送渠道（继承 `BaseNotifier`）
- `plugins/agents/`：自定义 AI 投研分析师角色

**最小自定义选股策略示例**（保存为 `plugins/strategies/my_strategy.py`）：

```python
from typing import Any
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.strategies.base import BaseStrategy


class MyTrendStrategy(BaseStrategy):
    strategy_id = "ext_my_trend"
    name = "自定义多头放量策略"
    category = "插件扩展"
    description = "站上 20/60 日均线且量比 >= 1.2"

    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        ok = (
            snapshot.get("above_ma20") == 1.0
            and snapshot.get("above_ma60") == 1.0
            and float(snapshot.get("volume_ratio", 0.0)) >= 1.2
        )
        return (True, 85.0, ["站上MA20/MA60", "量比>=1.2"]) if ok else (False, 0.0, [])


def register(manager: PluginManager) -> None:
    strat = MyTrendStrategy()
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

> 完整五类插件基类签名、字段清单与开箱模板请参见 [plugins/README.md](plugins/README.md)。

---

## 相关文档

- **全栈实操审判与多主题 UI、交互、数据精度及交易决策升级规范（v3.0 最新待实施基准）**：[docs/ROADMAP_V3_UI_AND_TRADING_SPEC.md](docs/ROADMAP_V3_UI_AND_TRADING_SPEC.md)
- 盘中实战策略工程规范（v2.2 基线）：[docs/ROADMAP_V2_2_INTRADAY.md](docs/ROADMAP_V2_2_INTRADAY.md)
- 桌面客户端使用与打包指南：[desktop/README.md](desktop/README.md)
- 第三方插件开发手册：[plugins/README.md](plugins/README.md)
- Magpie LLM 网关插件说明：[integrations/magpie-plugin-alphapulse/README.md](integrations/magpie-plugin-alphapulse/README.md)
- 生产环境部署与运维指南：[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- 参与开源贡献：[CONTRIBUTING.md](CONTRIBUTING.md)

---

## 开源协议与免责声明

- 本项目基于 [MIT License](LICENSE) 开源。
- **合规免责声明**：本系统所有行情数据、指标计算、盘中策略信号、封单预警与 AI 研报均基于公开免费渠道自动生成，**仅供本地学习研究与风控辅助参考，不构成任何投资建议**。本系统**不包含也不支持任何实盘自动下单或券商委托交易接口**；股市有风险，决策请独立审慎判断。
