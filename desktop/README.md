# AlphaPulse 桌面端

[下载 Windows x64 安装包](https://github.com/lee-lipeng/AlphaPulse/releases/latest) · [查看安装与交互测试](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/desktop-acceptance.yml) · [返回首页](../README.md)

## 安装

| 文件 | 用途 |
| --- | --- |
| `*_x64-setup.exe` | 个人电脑推荐使用，安装到当前用户目录 |
| `*_x64_zh-CN.msi` | 使用 Windows Installer 安装，通常需要管理员权限 |
| `SHA256SUMS.txt` | 核对同一发布页的安装文件 |

选择一种安装包。下载后，在下载目录打开 PowerShell，执行以下命令，将对应文件的输出与校验清单逐项比对。

```powershell
Get-FileHash -Path .\AlphaPulse_*_x64* -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

安装包未做 Windows 代码签名。请从项目发布页下载。桌面端使用 Microsoft Edge WebView2，安装器会在缺少运行时时尝试联网安装。应用内置 Python 后端和官方插件，无需自行安装 Python 或 Node.js。

### 覆盖升级

1. 在「系统与集成中心 → 终端外观、AI 与数据湖 → 外观与交互」的「桌面端程序自动更新」中点击「检查更新」。自动检查默认关闭，安装前需要确认。更新器只提示高于当前版本的正式版。
2. 手动升级时，先在托盘中彻底退出应用。需要保留可回退的副本时，按[完整备份说明](../docs/DEPLOYMENT.md#数据目录)备份配置、数据和用户插件。个人 `.apbak` 不包含行情库和凭据。
3. 选择与当前安装相同类型的安装器，沿用原安装目录。v1 系列的补丁升级继续使用原有用户目录。启动后在「桌面端程序自动更新」核对版本，并检查自选分组和数据源状态。

## 日常使用

- 打开应用后，桌面端会启动本地后端。市场数据需要联网获取。首次使用可在「系统与集成中心」检查数据源和同步状态。
- 关闭窗口会隐藏到系统托盘，后台任务继续运行。要停止服务并释放数据库，右键托盘图标，选择「彻底退出 AlphaPulse」。
- 在「终端外观、AI 与数据湖」中，进入「AI 模型设置」选择主力模型和快速模型。快速模型留空时使用主力模型。进入「数据源与本地数据」，在对应数据源行配置或修改 API Key，点击「保存 Key」后生效。
- 在「插件与运行状态」查看调度任务的中文名称、执行周期和下次运行时间。顶部「任务与审批中心」按当前会话分别分页显示待审批事项、后台任务和操作记录。它与 AI 助手、自选栏分别记住宽度。拖动左边缘或聚焦后按左右键调宽，双击恢复默认宽度。
- 在「开放 API 与双向 MCP」按调用通道筛选工具，先试调，再复制对应客户端配置。安装版的 Stdio 配置使用内置运行时，需要保持桌面端运行。详见[外部行情查询](../docs/AI_OPERATIONS.md#外部行情查询)。
- 卸载应用前先退出，并按需[备份个人数据](../docs/DEPLOYMENT.md#数据目录)。在 Windows「设置 → 应用 → 已安装的应用」中卸载。

### 短线板块分时联动

先看页面顶部的交易日和情绪实采次数。休市期间以页面标注的交易日为准。

- **板块分时赛跑**　图例区分板块指数、活跃成分股等权样本和单点快照。只有一个有效分钟时显示采样点，缺测区间留空。
- **盘中情绪微观轨**　全市场实采不足时，可用当日板块成分股分时计算样本红盘率和涨幅中位数。页面标注样本范围和数量，解读时应与全市场统计分开。

## 启动排查

| 现象 | 检查方法 |
| --- | --- |
| 一直等待后端 | 打开[健康检查](http://127.0.0.1:18000/api/v1/system/health)，核对 `app` 为 `AlphaPulse`、`status` 为 `ok`。检查是否已有其他服务占用该端口。 |
| 启动失败 | 在[桌面端配置目录](../docs/DEPLOYMENT.md#数据目录)下查看 `logs\backend.log`。托盘菜单可重启本地后端。 |
| 安装后没有主窗口 | 先检查系统托盘，再检查 Windows 中的 WebView2 Runtime。 |
| 界面能打开但没有行情 | 检查任务中心中的同步结果、数据源状态和目标交易日。后端在线不代表行情已更新。 |

## 版本迭代与打包

应用版本只编辑仓库根目录的 [VERSION](../VERSION)。填写三段数字，例如 `1.0.1`。Git 标签使用 `v` 前缀。启动 `scripts/dev` 或运行桌面打包脚本时，会在解析依赖前自动同步 Python、前端、Tauri、Rust 和各自锁文件中的应用版本。插件、API 路径和用户目录独立管理。

只同步版本或在提交前核对时，可在仓库根目录执行以下命令。同步后将 `VERSION` 和生成的清单、锁文件改动一并提交。CI 使用 `--check` 只读校验。

```sh
uv run --python 3.12 scripts/sync-version.py
uv run --python 3.12 scripts/sync-version.py --check
```

Windows 构建需要 Python 3.12、uv、[Node.js](../.node-version)、Rust 稳定工具链、Visual Studio C++ 构建工具和 WebView2。在仓库根目录运行以下命令。

```powershell
.\scripts\build-desktop.ps1
```

[打包脚本](../scripts/build-desktop.ps1)会组装独立运行时、构建前端，再由 Tauri 生成安装器。使用 `-ForceBackendBundle` 可重建运行时归档。输出位于 `desktop/src-tauri/target/release/bundle/` 下的 `nsis/` 和 `msi/`。

脚本同时生成 `bundle/SHA256SUMS.txt`。发布时上传两种安装包和同次生成的清单。GitHub Actions 可在发布前构建验收，发布后下载复验，包括全新安装、页面交互、重启和卸载。覆盖升级需另行验证。操作见[测试指南](../frontend/tests/README.md#桌面安装包验收)。
