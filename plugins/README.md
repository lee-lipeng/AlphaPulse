# Python 插件开发

[系统架构](../docs/HLD.md) · [业务与 AI 接入](../docs/AI_OPERATIONS.md) · [插件加载器](../backend/app/core/plugin_manager.py)

插件与主服务在同一 Python 进程中运行。只加载已审查的代码。官方插件随应用分发，清单与校验值见 [bundled_plugins.py](../backend/app/core/bundled_plugins.py)。

## 选择扩展点

下表中的目录相对于**用户插件根目录**。桌面和源码运行默认使用 `~/.alphapulse-v1/plugins/`，Compose 默认挂载仓库下的 `plugins-v1/`。自定义路径见[数据目录](../docs/DEPLOYMENT.md#数据目录)。

| 子目录 | 用途 | 参考实现 |
| --- | --- | --- |
| `providers/` | 行情、日线、公告等数据源 | [BaseDataProvider](../backend/app/providers/base.py) |
| `indicators/` | K 线主图叠加或副图指标 | [动量指标示例](indicators/_example_indicator.py) |
| `strategies/` | 选股与回测策略 | [策略示例](strategies/_example_strategy.py) |
| `notifiers/` | 自定义推送渠道 | [BaseNotifier](../backend/app/notifiers/base.py) · [Telegram](notifiers/telegram_notifier.py) |
| `agents/` | 研报分析师角色 | [分析师示例](agents/_example_agent.py) |
| `tools/` | 提供有明确输入和输出的只读工具 | [证券查询示例](tools/_example_tool.py) |

## 加载自己的插件

1. 复制相应示例到用户目录，使用独立文件名和插件标识。扫描时会跳过以下划线开头的文件、符号链接和目录外的文件。模块导出 `register(manager)`，将 `PluginDescriptor` 注册到对应分类。
2. 审核最终文件后计算 SHA-256。加载器在计算前将 CRLF 统一为 LF。以下命令从插件文件所在目录执行，文件名换成实际名称。

   ```sh
   python -c "import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes().replace(b'\r\n', b'\n')).hexdigest())" my_tool.py
   ```

3. 将审核通过的摘要加入后端的 `ALPHAPULSE_TRUSTED_PLUGIN_HASHES`，值为 JSON 字符串数组。修改配置后重启服务。文件内容改变时需重新审核摘要。
4. 在「系统与集成中心」的「已注册插件」面板检查状态和加载错误。已被信任的模块可通过「热重载插件」重新扫描。已注册的外部插件不能覆盖内置核心插件。

## 权限和边界

- 一般业务查询、写入和作业优先使用[领域操作](../docs/AI_OPERATIONS.md#新业务接入)。扩展工具通过 [BaseDataTool](../backend/app/tools/base.py) 声明输入模型、输出模型、能力范围和访问级别。
- 数据工具默认 `publication = "local"`。第三方只读工具声明输入与结果模型且无需受限能力时，可显式设置 `publication = "rest"` 供 REST 调用。已使用旧版 REST 的自定义插件也要显式声明。
- `publication = "shared"` 仅适用于校验通过的随包公开行情工具，供 REST 和 MCP 共用。个人记忆和交易记录始终仅限终端。通过 `GET /api/v1/mcp/status` 查看 `tools` 和 `extension_tools`，详见[外部行情查询](../docs/AI_OPERATIONS.md#外部行情查询)。
- 盘中策略由[策略模块](../backend/app/strategies/)的注册表调度。新增独立编号时还需配置闸门、元信息和展示，单独放入 `strategies/` 不会自动加入盘中调度。
