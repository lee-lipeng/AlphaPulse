# AlphaPulse 前端 UI 风格与交互升级方案 (v2.0)

> 基线：v1.2「机构暗黑终端版」（见 [UI_OPTIMIZATION_PLAN.md](./UI_OPTIMIZATION_PLAN.md)，已落地）
> 范围：`frontend/src` 全部页面、外壳、组件、数据交互层；不涉及后端接口改动（WebSocket 协议沿用现有 `subscribe` / `ping`）
> 技术栈：React 19 + React Router 7 + Tailwind v4 + ECharts 5 + Lightweight Charts 4 + Zustand 5（已安装未使用）
> **最新演进提示（2026-11-27）**：v2.0 交互与查询底座已落地；针对全路由实操巡检发现的 **多套专业主题皮肤体系、分屏响应式防挤压、空格速览浮窗、真实筹码峰火焰图与 9 项实盘数据纠偏（v3.0）**，请直接参阅最新规范 **[ROADMAP_V3_UI_AND_TRADING_SPEC.md](./ROADMAP_V3_UI_AND_TRADING_SPEC.md)**。

---

## 1. 审阅结论

### 1.1 保留的优势（v2 不推翻）

- 视觉基调成熟：近黑中性底、发丝边框、低圆角、无渐变/霓虹、A 股红涨绿跌、数值 `tabular-nums` 等宽对齐。
- 控件标尺统一（28px / 24px 两档）、表格吸顶表头 + 列排序、`MicroBar` 单元格强度条、骨架屏。
- 外壳能力完整：分组可折叠侧栏、全局指数磁带、`Ctrl+K` 命令中心、`Ctrl+J` 副驾驶、`?symbol=` 深链。

v1.2 解决的是**「好不好看、齐不齐」**；v2 要解决的是**「数据是否新鲜可信、操作是否安全可逆、键盘/视线动线是否最短、代码是否可持续演进」**。

### 1.2 问题诊断（基于代码审计，附证据）

| # | 维度 | 问题 | 证据 | 严重度 |
|---|---|---|---|---|
| A1 | 数据新鲜度 | 盘中页面（竞价/异动/连板/消息/趋势/ETF）全部**仅手动刷新**，无按交易时段自动轮询；页面无「最后更新时间」 | 全站仅 `TerminalLayout` 有 `setInterval`；各页仅 `RefreshCw` 按钮 | P0 |
| A2 | 数据新鲜度 | 个股分析页报价为一次性快照，**不接入 WebSocket**，盯盘时价格静止 | `useMarketSocket` 仅在 `OverviewPage` 与 `TerminalLayout` 使用 | P0 |
| A3 | 连接与性能 | 每个 `useMarketSocket` 实例各建一条 WS 连接（外壳 + 全景页 = 2 条，后端各自轮询行情源，负载翻倍）；固定 4s 重连无退避；后端 `warning` 消息被丢弃；`ping` 未使用 | `useMarketSocket.ts`、`backend/app/api/ws.py` | P0 |
| A4 | 请求竞态 | 无 `AbortController` / 过期响应丢弃：快速切换标的/周期时旧响应可覆盖新数据；失败时 `setData(null)` 清空已有 K 线 | `TechnicalPage.fetchData` | P0 |
| A5 | 刷新体验 | 刷新即整页重拉：添加一只自选会触发 `loadAll()` 重拉指数/分布/外盘/持仓 5 个接口；无请求缓存，切路由回来全部重新加载 | `OverviewPage.handleAddWatchlist` | P1 |
| B1 | 操作安全 | 删除自选/持仓/复盘笔记/推送通道/自定义策略**无确认、无撤销、无错误处理**（未 catch 的 Promise 拒绝） | `handleDelete*` 共 6 处 | P0 |
| B2 | 反馈机制 | 成功/失败提示全部用页面内 `Notice` 常驻，需手动关闭；各页各自维护 `notice / alertNotice / eodMsg / addError / posError` 等状态，提示位置不一致 | Overview/Technical/Screener/Settings | P1 |
| B3 | 表单校验 | 持仓录入、本金、以损定仓等数值表单直接 `Number()` 提交，无字段级校验与错误态（如股数非 100 整数倍、止损 ≥ 成本） | `OverviewPage.handleSavePosition`、`TechnicalPage.handleRunSizer` | P1 |
| B4 | 容错 | 无 React Error Boundary：任一页面渲染异常或懒加载 chunk 失败将整屏白屏 | `App.tsx` | P0 |
| C1 | 色彩语义 | **系统错误色复用行情「上涨红」**，风险等级复用涨跌红绿（低风险=绿=下跌色），琥珀色同时承担「交互强调 / 信息提示 / 风险警告 / 炸板」四种含义，语义冲突 | `Notice` 的 `error: var(--color-up)`；`TechnicalPage` 风险徽章 | P1 |
| C2 | 排版 | 15 种任意字号（`9.5 / 10 / 10.5 / 11 / 11.5 / 12 / 12.5 / 13 / 13.5 / 14 / 15 / 16 / 18 / 20 / 22px`），共 348 处硬编码 | grep `text-[Npx]` | P1 |
| C3 | 色彩令牌 | 144 处硬编码 hex/rgba 散落组件（K 线 59 处、趋势页 21、连板 17、ETF 15），无法统一调色，图表与 UI 风格存在漂移 | grep `#xxxxxx|rgba(` | P1 |
| C4 | 对比度 | `--color-faint #6c707a` 在面板 `#121316` 上对比度约 3.7:1，低于 WCAG AA（小字 4.5:1），但被大量用于 11px 辅助信息 | `index.css` | P2 |
| C5 | 原生控件 | 13 处原生 `<select>` 未纳入设计体系（系统下拉样式在暗色下割裂） | Screener/Settings/Notifications | P2 |
| D1 | 副驾驶 | Copilot 为**全屏遮罩模态**，打开即遮挡数据，无法「边看盘边提问」；单行 input 不支持多行；会话刷新即丢；无复制答案 | `CopilotDrawer.tsx` | P1 |
| D2 | 命令中心 | 键盘上下选择**不滚动到可视区**（无 `scrollIntoView`）；无加载态；无最近访问；缺 `combobox/listbox` 语义 | `TerminalLayout` 命令面板 | P1 |
| D3 | 浮层管理 | Esc 处理写死在外壳，`StockDiagnosisDrawer` 等其他浮层无统一层级栈；模态无焦点陷阱与焦点归还 | `TerminalLayout` keydown | P2 |
| D4 | 路由体验 | `main` 滚动容器跨路由保留滚动位置（新页面可能打开在中部）；`document.title` 固定为 AlphaPulse（Tauri 窗口/任务栏无法区分） | `TerminalLayout <main>` | P2 |
| E1 | 键盘可达 | 可点击表格行（`<tr onClick>`）不可聚焦、不可键盘操作；全站仅 14 处 `aria-*/role`；`Segmented` 无方向键切换 | 全站数据表 | P2 |
| E2 | 盯盘体感 | 报价跳动无「闪烁」提示，难以察觉哪只票刚变动；涨跌颜色只是文字色 | 全景/磁带 | P2 |
| F1 | 版式 | 多处固定高度（`h-[760px]`、`max-h-[215px]`、`max-h-[480px]`）在 900px 与 1440px+ 高度屏上要么溢出要么大片留白；个股页图表上方堆叠 3 个工具条，K 线首屏起点过低 | Technical/Anomaly/Sentiment | P2 |
| F2 | 工程 | 5 处重复的 ECharts `init + ResizeObserver + dispose` 模板代码；页面单文件 700–860 行、单页最多 22 个 `useState`，可维护性下降 | Overview/Technical/Settings/Notifications | P2 |

---

## 2. 升级目标与设计原则

**目标**：从「好看的静态终端」升级为「**可信、可逆、低摩擦**的实时投研工作台」。

| 原则 | 落地含义 |
|---|---|
| 数据可信 | 每块数据都能回答「是什么时候的、来自哪、是否还在更新」 |
| 操作可逆 | 破坏性操作要么可撤销，要么二次确认；所有失败都有反馈与重试 |
| 视线最短 | 关键数值首屏可见；变化可被感知（闪烁/徽记）；提示不打断主视图 |
| 键盘优先 | 高频动作全部可键盘完成，与鼠标路径等价 |
| 语义单一 | 一种颜色只表达一种含义；一种提示只用一种组件 |
| 延续红线 | 保持 v1.2 审美红线：无渐变、无霓虹、无 Emoji、无彩色胶囊堆砌 |

---

## 3. 视觉系统升级（Design Tokens v2）

### 3.1 色彩语义化

将颜色拆分为四个互不复用的语义域：**表面层级 / 文本层级 / 行情方向 / 系统状态**，交互强调色独立。

```css
@theme {
  /* 表面层级（由深到浅，禁止跨层直接写 hex） */
  --color-canvas: #0b0c0e;
  --color-panel: #121316;
  --color-raised: #1a1c20;
  --color-hover: #202329;        /* 原硬编码 #202329 / #16181c 收敛 */
  --color-overlay: #17191d;      /* 弹窗、下拉、Toast、Popover 专用 */
  --color-line: #232529;
  --color-line-strong: #30333a;
  --color-line-hover: #4a4e56;   /* 原硬编码 hover:border-[#4a4e56] */

  /* 文本层级 */
  --color-fg-strong: #f1f2f4;
  --color-fg: #cfd1d5;
  --color-muted: #8e939c;
  --color-faint: #7d828c;        /* #6c707a → #7d828c，对比度 3.7 → 4.8:1，满足 AA */
  --color-disabled: #5a5e66;     /* 承接原 faint 的「装饰/禁用」用途 */

  /* 行情方向（仅用于价格/涨跌/资金方向，禁止用于系统状态） */
  --color-up: #ef4d4d;
  --color-up-soft: rgb(239 77 77 / 0.14);
  --color-down: #1fae6a;
  --color-down-soft: rgb(31 174 106 / 0.14);
  --color-flat: #8e939c;

  /* 交互强调（焦点、选中、主按钮、激活态） */
  --color-accent: #d9a441;
  --color-accent-strong: #edc068;
  --color-accent-soft: rgb(217 164 65 / 0.15);

  /* 系统状态（必须与图标/文字同时出现，不单独靠颜色表达） */
  --color-ok: #4fae7d;
  --color-info: #6f8fb3;         /* 低饱和钢蓝：信息提示不再借用琥珀 */
  --color-warn: #e08a3c;         /* 橙：风险警告，与琥珀交互色区分 */
  --color-danger: #e5534b;       /* 错误/危险操作，配合 AlertCircle 图标 */
}
```

**使用规则（写入规范）**

| 场景 | v1.2 | v2 |
|---|---|---|
| 错误 Notice / 表单错误 | `--color-up` | `--color-danger` + 图标 |
| 信息 Notice | `--color-accent` | `--color-info` |
| 纪律警告、风险红灯 | `text-accent` / `up` | `--color-warn` / `--color-danger` |
| 个股风险等级 红/黄/绿 | up / accent / down | danger / warn / ok |
| 炸板等「情绪」标记 | accent | 保留 accent（业务语义，非系统状态） |

### 3.2 字号阶梯（15 档 → 7 档）

在 Tailwind v4 `@theme` 中重定义 `--text-*`，以语义类替代 `text-[Npx]`：

| 令牌 | 字号 / 行高 | 用途 | 吸收的旧值 |
|---|---|---|---|
| `text-2xs` | 10px / 14px | 角标、kbd、图表轴 | 9.5、10 |
| `text-xs` | 11px / 16px | 表头、meta、辅助说明 | 10.5、11、11.5（辅助类） |
| `text-sm` | 12px / 18px | 表格正文、控件、正文 | 11.5（正文类）、12 |
| `text-base` | 13px / 20px | 页面默认正文、对话内容 | 12.5、13、13.5 |
| `text-md` | 15px / 22px | 页面/面板一级标题、KPI 次级数值 | 14、15 |
| `text-lg` | 18px / 24px | KPI 主数值、指数点位 | 16、18、20 |
| `text-xl` | 22px / 28px | 个股现价 | 22 |

迁移通过脚本批量替换 + 人工抽检；`10.5 / 11.5` 两个模糊值按上下文归档（表头/meta → xs，表格正文 → sm）。

### 3.3 圆角、层级、动效令牌

```css
@theme {
  --radius-xs: 2px;   /* tag、kbd、行内小按钮 */
  --radius-sm: 3px;   /* 控件、面板（现行标准） */
  --radius-md: 4px;   /* 弹窗、Toast、Popover */

  --shadow-overlay: 0 8px 24px rgb(0 0 0 / 0.45), 0 0 0 1px var(--color-line-strong);
}
:root {
  --z-sticky: 10; --z-header: 20; --z-dropdown: 30;
  --z-drawer: 40; --z-modal: 50; --z-toast: 60; --z-tooltip: 70;
  --ease-out: cubic-bezier(0.2, 0.8, 0.2, 1);
  --dur-fast: 120ms; --dur-base: 180ms;
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation-duration: 1ms !important; transition-duration: 1ms !important; }
}
```

- 动效只用于**状态变化的因果提示**（浮层进出 180ms 位移+淡入、报价闪烁 600ms、侧栏宽度 150ms），禁止装饰性动画。

### 3.4 图表主题统一

新增 `src/lib/chartTheme.ts`：运行时从 CSS 变量读取令牌（`getComputedStyle(document.documentElement)`），向 ECharts 与 Lightweight Charts 输出统一主题：

- 坐标轴 / 网格线 / 十字线 / Tooltip 背景、字体（`--font-mono`、`text-2xs`）、涨跌色、均线色板（MA5/10/20/60 固定 4 色，全站一致）。
- 新增 `useEChart(option, deps)` Hook，封装 `init / setOption / ResizeObserver / dispose`，替换 5 处重复模板；`CandlestickWorkspace` 59 处硬编码色收敛到主题对象。

### 3.5 密度模式（P2，可选）

`<html data-density="compact|standard">` 切换 `--ctl-h`(24/28)、`--row-h`(28/34)、`--panel-pad`(8/12)。设置页提供开关并持久化。默认 `standard`，小屏笔记本可选 `compact`。

---

## 4. 组件层升级（`components/ui/`）

拆分现有 `primitives.tsx`（371 行）为按职责的文件，新增以下组件。均为零依赖自研，样式只引用令牌。

| 组件 | 职责 | 关键 API / 行为 |
|---|---|---|
| `Button` / `IconButton` | 统一按钮，收敛手写 class | `variant: default \| primary \| ghost \| danger`，`size: md \| sm`，`loading`（内置 spinner 并禁用）；`IconButton` 强制 `aria-label` |
| `Field` + `Input` / `NumberInput` | 表单字段与校验 | `label / hint / error`；错误时 `aria-invalid` + danger 边框 + 下方提示；`NumberInput` 支持 `min / max / step / precision`，失焦格式化，↑↓ 键按 step 调整 |
| `Select` | 替换 13 处原生 select | `appearance:none` + 自绘 chevron 的原生 select（保留系统可达性），28/24px 两档 |
| `Toast`（`useToast`） | 全局轻提示 | 基于 Zustand store；右下角堆叠，最多 3 条；`success / info` 3s 自动消失，`error` 常驻且可带「重试」；支持 `action`（用于「撤销」） |
| `ConfirmPopover` | 破坏性操作二次确认 | 锚定触发按钮的小浮层（非全屏 Modal），Enter 确认 / Esc 取消 |
| `Panel` | 面板骨架 | `title / meta / actions / collapsible / fill`；`fill` 时占满剩余高度并内部滚动，替代固定 `max-h-[Npx]`；折叠状态按 `panelId` 持久化 |
| `DataState` | 统一空/错/加载态 | `loading → 骨架`，`error → 说明 + 重试`，`empty → 说明 + 主行动`，`stale → 顶部细条提示` |
| `TickCell` | 报价闪烁 | 数值变化时背景闪 `up-soft / down-soft` 600ms；同值不闪；遵循 reduced-motion |
| `FreshnessBadge` | 数据新鲜度 | 「12:03:45 · 15s 自动」，超过阈值变 warn 色并显示「数据可能已过期」 |
| `Tooltip` | 术语释义与截断补全 | 悬停 300ms / 聚焦即显；用于「黄白线剪刀差」「拥挤度」等专业指标说明；纯截断场景继续用 `title` |
| `Kbd` | 快捷键展示 | 统一 kbd 样式，自动按平台显示 `Ctrl` / `⌘` |
| `ErrorBoundary` | 渲染容错 | 页面级捕获异常，显示错误摘要 + 「重新加载此页」；识别 chunk 加载失败并提示刷新 |

**`Segmented` 增强**：roving tabindex，←/→ 切换；`SortableTh` 支持 Enter/Space 触发；排序状态可选 `persistKey` 写入 `sessionStorage`。

**表格行交互规范**：可点击行统一使用 `useRowNavigation`，提供 `tabIndex=0`、↑/↓ 移动焦点、Enter 打开、焦点态样式（左侧 2px accent 竖线，与导航激活态一致）。

---

## 5. 全局外壳与交互（`TerminalLayout` 拆分重构）

`TerminalLayout.tsx`（803 行）拆分为 `Sidebar / TopBar / MarketTape / CommandPalette / ShortcutHelp`，外壳只负责布局与状态编排。

### 5.1 顶栏

- **全局连接状态**：将「实时推送已连接/重连中」从全景页提升至顶栏（基于共享 WS），离线时顶栏下方出现 2px warn 细条。
- **交易时段倒计时**：在时段标签旁显示「距开盘 12:30 / 距午休 08:15 / 距收盘 45:02」，竞价阶段高亮。
- **全局请求进度条**：任意查询 `isFetching` 时顶栏底边显示 2px accent 进度条，代替页面级 spinner 打断。

### 5.2 命令中心 `Ctrl+K`

1. 结果分组标题（`最近` / `指令` / `证券`），空查询时展示**最近访问的 5 个标的 + 5 个页面**（localStorage）。
2. 键盘移动时 `scrollIntoView({ block: "nearest" })`；请求中显示行内加载态；请求返回不重置用户已移动的选中项。
3. 无障碍：`role="combobox" / "listbox" / "option"` + `aria-activedescendant`。
4. 新增指令：`刷新当前页`（R）、`切换密度`、`快捷键帮助`（?）、`复制当前标的代码`。

### 5.3 AI 副驾驶：模态遮罩 → 停靠面板

- 改为**非模态右侧停靠面板**：主区域收窄而非被遮挡，可拖拽宽度 360–560px（持久化）；`Ctrl+J` 开关、Esc 仅在面板内有焦点时关闭。
- 输入改为自适应高度 `textarea`：Enter 发送、Shift+Enter 换行；答案提供「复制」「重新生成」。
- 会话按 `sessionStorage` 保存，路由切换与刷新不丢失；上下文标签变化时插入分隔线「上下文已切换至 · 集合竞价 / 600519.SH」。
- 快捷问题按当前页面动态切换（竞价页给竞价问题、个股页给个股问题）。

### 5.4 浮层与焦点管理

- 新增 `useOverlayStack`：所有浮层（命令中心、Popover、Drawer、Toast 操作）注册入栈，Esc 只关闭栈顶。
- 模态浮层实现焦点陷阱与关闭后焦点归还触发元素。

### 5.5 路由体验

- 路由切换时 `main` 滚动复位到顶部（返回/前进时恢复原位置）。
- 每个路由设置 `document.title = "页面名 · AlphaPulse"`，个股页为「贵州茅台 1688.00 +1.2% · AlphaPulse」（Tauri 窗口标题可读）。
- 每个懒加载路由外包 `ErrorBoundary`，抽取 `withRoute(Component)` 消除 `App.tsx` 中 13 段重复的 `<Suspense>` 包裹。

### 5.6 快捷键体系

| 快捷键 | 动作 | 状态 |
|---|---|---|
| `Ctrl+K` | 命令中心 | 已有 |
| `Ctrl+J` | 副驾驶 | 已有 |
| `[` | 折叠侧栏 | 已有 |
| `?` | 快捷键帮助面板 | 新增 |
| `R` | 刷新当前页数据 | 新增 |
| `G` 然后 `O/A/S/T/…` | 序列跳转模块（Overview/Auction/Sentiment/Technical…） | 新增 |
| `↑ ↓ Enter` | 表格行导航与打开 | 新增 |
| `Ctrl+S` | 保存（复盘手记、配置表单） | 部分已有，统一 |

非输入态才响应单键快捷键（复用现有 `inEditable` 判断）。

---

## 6. 数据交互层

### 6.1 共享行情 WebSocket（P0）

新增 `src/stores/marketSocket.ts`（Zustand）：

- **单连接**：全应用只维护一条 `/ws/market` 连接。
- **引用计数订阅**：`useQuotes(symbols)` 挂载时登记、卸载时注销；store 合并全部活跃订阅（上限 100，与后端一致）后发送一次完整 `subscribe`（后端语义为全量替换，无需改后端）。
- **重连**：指数退避 1s → 2s → 4s … 上限 30s + 随机抖动；`document.hidden` 时暂停重连，恢复可见时立即重连。
- **心跳**：每 20s 发送 `ping`，45s 未收到任何消息判定假死并重连。
- **告警透传**：后端 `type: "warning"` 转为顶栏状态与一次性 Toast。
- **渲染节流**：消息按 `requestAnimationFrame` 合并后再 `setState`，并通过 selector 订阅单只标的，避免整表重渲染。
- 个股页、自选、持仓、磁带全部改用 `useQuotes`，解决 A2/A3。

### 6.2 查询层：TanStack Query v5（P0，已确认引入）

```ts
const { data, error, isLoading, isFetching, dataUpdatedAt, refetch } = useQuery({
  queryKey: ["kline", symbol, period, adjust],
  queryFn: ({ signal }) => api.getKline(symbol, period, adjust, { signal }),
  staleTime: 30_000,
  refetchInterval: useRefreshInterval("technical"),
  placeholderData: keepPreviousData,
});
```

- 内存缓存 + 同键请求去重；切回已访问路由先显示缓存再后台刷新（消除重复骨架）。
- 每次请求携带 `AbortSignal`，键变化时中止旧请求，杜绝竞态（A4）；失败时**保留旧数据**并显示错误条，而非清空。
- `isLoading`（首屏无数据，展示骨架）与 `isFetching`（后台刷新，只亮顶栏进度条）区分（A5）。
- `api.ts` 的 `requestJson` 增加 `signal` 透传与超时（默认 15s），错误对象携带 `status` 便于区分 4xx/5xx/网络错误。
- `useMutation` 通过 `onSuccess` 局部更新缓存（例：添加自选只追加一行，不再 `loadAll()`）。

### 6.3 按交易时段自动刷新策略（P0）

新增 `useRefreshPolicy(page)`，基于顶栏已获取的 `health.session` 计算轮询间隔：

| 页面 | 集合竞价 9:15–9:25 | 连续交易 | 午休 | 收盘/休市 |
|---|---|---|---|---|
| 集合竞价 | 3s | 60s | 停 | 停 |
| 异动与资金 | — | 15s | 停 | 停 |
| 连板与情绪 | 30s | 30s | 停 | 停 |
| 消息与公告 | 30s | 30s | 60s | 120s |
| 趋势 / 国家队 ETF | — | 60s | 停 | 停 |
| 市场全景（分布/外盘） | 30s | 30s | 停 | 停 |

- 页面不可见（`visibilitychange`）时暂停；恢复可见时若数据已过期立即刷新。
- 页头统一放置 `AutoRefreshControl`：`[● 15s 自动 ▾] 12:03:45 更新`，可切换 关闭 / 5s / 15s / 30s / 60s，偏好按页面持久化。

### 6.4 破坏性操作与乐观更新（P0）

| 操作 | 策略 |
|---|---|
| 移出自选、删除模拟持仓 | 乐观移除 + Toast「已移出 贵州茅台 · 撤销」5s；超时才真正提交，撤销则恢复；提交失败回滚并报错 |
| 删除推送通道、自定义策略、复盘笔记 | `ConfirmPopover` 二次确认（不可轻易恢复的配置/内容） |
| 全市场落湖、批量扫描等耗时操作 | 按钮 `loading` + 完成后 Toast 汇总，错误常驻带重试 |

所有 mutation 统一 `try/catch`，失败必有 Toast（B1）。

### 6.5 表单校验（P1）

- 持仓：代码合法性（6 位数字 + 可选交易所后缀）、股数正整数且为 100 整数倍（科创板 200 起，给 warn 不阻断）、成本 > 0、止损 < 成本时允许，止损 ≥ 成本给 warn。
- 预警价：上破价 > 现价、下穿价 < 现价，否则 warn 提示「将立即触发」。
- 校验在失焦与提交时进行，错误显示在字段下方，提交按钮在存在 error 时禁用。

---

## 7. 页面级优化清单

| 页面 | 优化项 |
|---|---|
| **外壳** | 拆分组件；顶栏全局连接态/倒计时/进度条；命令中心分组+最近+滚动跟随；Copilot 停靠化 |
| **市场全景** | 指数卡、自选、持仓接入 `TickCell` 闪烁；添加/删除自选局部更新+撤销；持仓表单校验；KPI 主数值升至 `text-lg`；「黄白线剪刀差」「拥挤度」加 Tooltip 释义；连接状态移至顶栏后页头精简 |
| **集合竞价** | 竞价时段 3s 自动刷新 + 倒计时（距 9:20 撤单截止 / 9:25 撮合）；新进入榜单的标的行首 3s 内显示「新」角标 |
| **异动与资金** | 15s 自动刷新；异动流新条目顶部插入并短暂高亮，滚动中不跳动（有新消息时显示「↑ N 条新异动」点击回顶）；固定 `max-h` 改为 `Panel fill` |
| **连板与情绪** | 30s 自动刷新；梯队卡片键盘可达；情绪图表接入统一主题 |
| **趋势与左右侧** | 两处 ECharts 改用 `useEChart`；21 处硬编码色收敛；标的切换使用 `useApiQuery` 防竞态 |
| **国家队与宽基** | 同上；份额变化列使用 `MicroBar` 统一强度表达 |
| **消息与公告** | 自动刷新；新快讯插入提示同异动流；关键词高亮匹配片段；已读/未读弱化（已读文本降为 muted） |
| **个股分析** | 报价接入 `useQuotes` 实时跳动 + `document.title` 显示现价；顶部 3 条工具栏合并为**两行紧凑头**（行 1：名称/现价/涨跌/操作；行 2：周期·复权·叠加·副图 + 估值快照），K 线首屏上移约 80px；图表高度改为 `calc(100vh - 头部)` 自适应，取代 `h-[760px]`；风险徽章改用 danger/warn/ok；切换标的不清空旧图（保留旧数据 + 加载遮罩）；预警价/以损定仓表单校验 |
| **策略选股** | 原生 select → `Select`；扫描执行时按钮 loading + 可取消；结果表行键盘导航；删除自定义策略二次确认 |
| **多角色投研** | 辩论流式输出期间允许折叠已完成节点；节点状态时间线（等待/进行中/完成/失败）统一图标+颜色语义 |
| **每日复盘** | `Ctrl+S` 保存统一；未保存离开路由时提示（`useBlocker`）；删除笔记二次确认 |
| **推送通道 / 系统配置** | 原生 select 替换；表单 `Field` 化并字段级报错；「测试发送」结果改 Toast；删除通道二次确认；敏感字段（Webhook/Key）默认掩码 + 显示切换；设置页新增「界面」分组（密度、自动刷新默认值、报价闪烁开关） |

---

## 8. 可访问性与键盘

- 文本对比度：`faint` 提升至 AA；禁用态使用独立 `--color-disabled`。
- 所有图标按钮带 `aria-label`；状态不只靠颜色（连接状态、风险等级、Toast 均有图标/文字）。
- `focus-visible` 统一 1px accent outline + 1px offset，扩展到 `input / select / [tabindex]`（当前仅 button、a）。
- 表格：可点击行可聚焦；排序表头 `aria-sort` 已有，补充键盘触发。
- 浮层：焦点陷阱、Esc 栈、焦点归还；命令中心 combobox 语义。

## 9. 性能

- 共享 WS + rAF 合并 + 按标的 selector 订阅，自选 50 只时每 4s 仅重渲染变动行。
- 查询缓存消除路由往返重复请求；后台不可见时暂停轮询与重连。
- 超过 200 行的表格（选股结果、全市场列表）使用 CSS `content-visibility: auto` + `contain-intrinsic-size` 实现低成本虚拟化，暂不引入虚拟列表库。
- ECharts 按需引入（`echarts/core` + 所用图表/组件），预计降低图表 chunk 体积 40%+（以构建产物实测为准）。

---

## 10. 实施路线

按「先地基、再外壳、后页面」推进，每阶段可独立交付与回滚。

```mermaid
flowchart LR
  P1["阶段一 令牌与组件地基"] --> P2["阶段二 数据交互层"]
  P2 --> P3["阶段三 外壳与全局交互"]
  P3 --> P4["阶段四 页面迁移与打磨"]
  P4 --> P5["阶段五 验收与规范固化"]
```

| 阶段 | 内容 | 主要文件 | 解决问题 | 预估 |
|---|---|---|---|---|
| 一 | Tokens v2（色彩语义、字号、层级、动效）；`chartTheme` + `useEChart`；新组件（Button/Field/Select/Toast/ConfirmPopover/Panel/DataState/TickCell/Tooltip/Kbd/ErrorBoundary） | `index.css`、`components/ui/*`、`lib/chartTheme.ts` | C1–C5、B4、F2 | 2–3 天 |
| 二 | 共享 WS store + `useQuotes`；`useApiQuery/useApiMutation`；`requestJson` 支持 signal/超时；`useRefreshPolicy` + `AutoRefreshControl` | `stores/marketSocket.ts`、`hooks/*`、`lib/api.ts` | A1–A5 | 2 天 |
| 三 | 外壳拆分；顶栏状态/倒计时/进度条；命令中心增强；Copilot 停靠面板；浮层栈；路由滚动/标题；快捷键帮助 | `components/layout/*`、`components/ai/CopilotDrawer.tsx`、`App.tsx` | D1–D4 | 2 天 |
| 四 | 13 个页面逐页迁移：查询 Hook、自动刷新、Toast/撤销/确认、表单校验、字号/颜色令牌替换、固定高度改自适应、键盘行导航 | `pages/*`、`CandlestickWorkspace.tsx` | B1–B3、E1–E2、F1 | 4–5 天 |
| 五 | 构建与实机验收；更新 `index.css` 头部视觉规范注释为 v2.0；废弃旧原语导出 | — | — | 1 天 |

**迁移顺序（阶段四）**：个股分析 → 市场全景 → 集合竞价 → 异动与资金 → 连板与情绪 → 消息 → 趋势 → ETF → 选股 → 投研 → 复盘 → 推送 → 配置（按盘中使用频率排序）。

---

## 11. 验收标准

**工程门禁**
- `npm run build`（`tsc -b && vite build`）0 错误 0 警告。
- 全站 `text-[Npx]` 任意字号 0 处；组件内硬编码 hex/rgba ≤ 5 处（仅限图表主题文件）。

**功能验收（1440×900 与 1920×1080 视口）**
1. 全应用同时仅 1 条 `/ws/market` 连接（DevTools Network 校验）；断网 → 恢复后自动重连且退避生效。
2. 个股页价格随推送跳动并闪烁；快速连续切换 5 只标的，最终显示与地址栏一致。
3. 盘中时段竞价/异动页按策略自动刷新，切到后台标签页后请求停止。
4. 删除自选可在 5s 内撤销；删除推送通道需确认；所有接口失败均出现 Toast。
5. Copilot 打开时主区域可交互、可滚动；刷新页面后会话保留。
6. 命令中心键盘选择超出可视区时自动滚动；空查询显示最近访问。
7. 故意在某页抛出异常：仅该页显示错误边界，侧栏与顶栏可正常使用。
8. 全流程仅用键盘完成：`Ctrl+K` 搜标的 → 打开 K 线 → `G O` 回全景 → ↑↓ 选自选行 → Enter 打开。
9. 0 Console Error、0 非预期 4xx/5xx、0 横向溢出。

---

## 12. 风险与取舍

| 风险 | 应对 |
|---|---|
| 字号令牌覆盖 Tailwind 默认 `text-xs/sm/base` 可能影响少量依赖默认值的类 | 阶段一先全局 grep 默认类使用点，迁移后逐页截图比对 |
| 自动轮询增加后端与数据源压力 | 间隔按时段分级、不可见暂停、同键去重；后端已有缓存的接口优先 |
| 乐观删除延迟提交期间关闭窗口导致未提交 | `beforeunload` 时立即 flush 待提交队列 |
| Copilot 停靠后主区域变窄，宽表格可能出现横向滚动 | 停靠时自动折叠侧栏为图标轨（可配置），表格首列 sticky |
| 自研查询 Hook 覆盖不全 | 仅实现缓存/去重/中止/轮询/局部更新五项能力，不追求通用性；需求超出时再评估 TanStack Query |

### 已确认决策（2026-11-24）

1. Copilot 采用「挤压主区域」停靠方式。
2. 自动刷新默认开启，可在设置页统一关闭。
3. 密度模式与 `G` 序列快捷键纳入本期。
4. 引入 `@tanstack/react-query` v5 作为查询层。
