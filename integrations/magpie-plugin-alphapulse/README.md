# magpie-plugin-alphapulse

AlphaPulse 官方 **Magpie (`yetone/magpie`)** 生态 Agent 插件。

安装本插件后，您可以直接使用 Magpie 充当 AlphaPulse 的统一本地 LLM 网关，享受：
- 多大模型供应商与订阅账号统一池化、轮换与故障转移（Failover）；
- 在 Magpie 菜单栏 / 托盘 / WebUI 一键热切换 AlphaPulse 底层模型，**无需重启 AlphaPulse 后端**；
- 本地隐私脱敏（Masking）与网关中间件（熔断、思考标签清洗等）。

## 工作原理

1. 本插件将 Magpie 的本地网关地址（默认 `http://127.0.0.1:3425/v1`）、鉴权 Key 与当前选定模型自动写入 `~/.alphapulse-v1/llm-v1.json`。
2. AlphaPulse 后端实时监听 `~/.alphapulse-v1/llm-v1.json` 文件变更，热重载 LiteLLM 客户端路由配置。
3. 所有请求均携带 `User-Agent: alphapulse/<version> litellm`，便于 Magpie 识别流量与统计用量。

## 使用方式

### 方式一：通过 Magpie 加载本地插件目录
将本目录 `integrations/magpie-plugin-alphapulse` 添加到 Magpie 插件目录，重启或刷新 Magpie 插件列表，在 Agents 页面启用 **AlphaPulse** 并选择目标模型或路由组即可。

### 方式二：在 AlphaPulse Web 看板一键探测接入
即使尚未加载本插件，您也可以直接在 AlphaPulse Web 看板的「系统设置 → AI 模型设置」页面切换到「Magpie 本地网关」并点击 **“探测并切入 Magpie”**，系统将自动探测 `http://127.0.0.1:3425/v1/models` 并切换至 Magpie 网关模式。
