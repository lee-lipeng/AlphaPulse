# 通过 Magpie 使用模型

AlphaPulse 可在设置页连接 Magpie 网关，也可由 Magpie 的 Agent 插件写入模型配置。两种方式任选一种。

## 在 AlphaPulse 中连接

先启动 Magpie。在「系统与集成中心 → 终端外观、AI 与数据湖」的模型设置中选择「Magpie 本地网关」，点击「探测并切入 Magpie」。默认网关为 `http://127.0.0.1:3425`，可通过 `ALPHAPULSE_MAGPIE_DEFAULT_URL` 指定。

确认可用模型列表后，选择主力模型并测试连接。快速模型可留空，留空时沿用主力模型。访问模型可能产生服务费用。容器内的 `127.0.0.1` 指向容器自身，请检查后端能否访问目标网关。

## 在 Magpie 中管理

将本目录作为本地插件加载到 Magpie，启用 AlphaPulse 并选择模型。[agent.js](agent.js) 将所选模型映射到主力模型 `default_model`。如需单独指定快速模型 `fast_model`，请在 AlphaPulse 的「AI 模型设置」中选择。默认配置文件为 `~/.alphapulse-v1/llm-v1.json`。

如果自定义了 [AlphaPulse 配置目录](../../docs/DEPLOYMENT.md#数据目录)，请确认双方使用同一份配置。配置文件可能含有访问凭据，不要提交到仓库或附在问题报告中。
