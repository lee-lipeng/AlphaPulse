# 页面与桌面验证

| 需要确认 | 运行入口 | 实际覆盖 |
| --- | --- | --- |
| 页面状态、错误提示、请求参数 | [离线浏览器回归](offline_ui_regressions.py) | 生产构建的前端页面，HTTP 和行情推送使用测试数据 |
| 审批、队列和策略设置 | [助手联测](operation_stack.py) · [策略联测](evolution_stack.py) | 浏览器、后端接口和隔离数据库，模型返回与部分行情使用测试数据 |
| 用户下载的安装包 | [Windows 桌面验收](../../.github/workflows/desktop-acceptance.yml) | 已安装程序、内嵌 WebView2、受管后端、真实读写及卸载 |

## 桌面安装包验收

在 [Windows desktop acceptance](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/desktop-acceptance.yml) 选择 **Run workflow** 和 `main`，按目标选择一种方式。

- **测试当前提交**　勾选构建选项，标签留空。GitHub 构建一次，两种安装包和清单保存在 `windows-installers-*`，保留 7 天。工作流不发布附件。
- **复验发布附件**　不勾选构建选项。标签留空取 Latest，也可以填写已有标签。发布带完整附件的 Release 时自动运行此模式。

```sh
gh workflow run desktop-acceptance.yml --ref main -f build=true
gh workflow run desktop-acceptance.yml --ref main -f build=false
gh run list --workflow desktop-acceptance.yml --limit 5
```

在 Windows Server 2022 和 2025 的独立运行器上分别静默安装 NSIS 和 MSI。四个任务使用同一次构建或同一发布页的安装包。

1. [安装脚本](../../scripts/desktop/installer.py)核对 `SHA256SUMS.txt`，并比对构建任务输出的清单摘要或 GitHub 发布附件的大小与摘要。首次启动前检查 Windows 注册项、内置运行时和归档清理。
2. [页面脚本](../../scripts/desktop/webview.py)连接桌面应用的 WebView2。确认本地后端由当前宿主管理，检查设置页的桌面版本。
3. 在首页创建自选分组。在「AI 自进化中心」验证无效输入被拦截，再提交有效参数。彻底退出后，复制 SQLite 数据库及可能存在的 WAL 文件，只读核对副本中的保存值。
4. 重启后核对分组与参数，删除测试空分组。比对页面收到的实际响应和输入框显示值，并验证无会话请求被拒绝。
5. 检查退出后端口已释放，卸载后安装目录和卸载注册项均已清除。

在运行详情的 **Artifacts** 下载对应系统和安装器的记录。每份包含安装包摘要 `release.json`、检查结果 `results.json` 和页面截图，保留 14 天。中途失败时只提供已生成的文件。排查时先区分安装、宿主启动、后端就绪和页面断言。

测试使用运行器内的独立目录，关闭自动补数。桌面进程按普通应用权限运行，调试端口只绑定本机。测试不验证安装向导中的手动选择、覆盖升级、外部模型回答或实时行情准确性。

## 本地回归

以下命令在 `frontend/` 下执行，使用仓库指定的 Node.js、Python 3.12 和 uv。

```sh
npm ci
node --test tests/portfolio_archive.test.mjs tests/operation_contract.test.mjs
npm run build
uvx --python 3.12 --from playwright==1.62.0 playwright install chromium
uv run --no-project --python 3.12 --with playwright==1.62.0 python tests/offline_ui_regressions.py
```

可设置 `CHROME_PATH` 复用已有 Chromium。只跑部分用例时，在脚本名后追加用例名，如 `switch sizer`。CI 的完整命令见 [Verify](../../.github/workflows/verify.yml)。

## 前后端联测

在已构建前端的同一目录中执行。脚本创建临时业务库，在随机环回端口启动服务，退出时关闭。

```sh
uv run --project ../backend --locked --python 3.12 --with playwright==1.62.0 python tests/operation_stack.py
uv run --project ../backend --locked --python 3.12 --with playwright==1.62.0 python tests/evolution_stack.py
```

助手联测覆盖修改草案、确认、后台执行和结果查询。策略联测覆盖参数限幅、冷启动回读、策略名单与审批状态。使用真实模型时另见[真实服务验收](../../docs/AI_OPERATIONS.md#真实服务验收)。
