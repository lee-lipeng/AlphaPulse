import {
  BookmarkCheck,
  BookmarkPlus,
  Bot,
  ChevronDown,
  ChevronUp,
  FlaskConical,
  Layers,
  Play,
  Plus,
  Save,
  Sparkles,
  Trash2,
  Zap,
} from "lucide-react";
import { useState } from "react";
import { Button, ConfirmPopover, Input, Panel, Segmented, Select } from "../components/ui/primitives";
import { MultiFactorPanel } from "../components/widgets/MultiFactorPanel";
import { ScreenerFactorSelect } from "../components/widgets/ScreenerFactorSelect";
import { ScreenerStudyCases } from "../components/widgets/ScreenerStudyCases";
import { portfolioArchiveLabel } from "../lib/portfolioArchive";
import { formatPct, trendClass } from "../lib/format";
import type { DslRule, StrategyDefinition } from "../types/market";
import { CUSTOM_CATEGORIES, NL_EXAMPLES, OPS } from "./ScreenerPage.state";
import type { useScreenerPageState } from "./ScreenerPage.state";
import { renderScreeningResults } from "./ScreenerPage.ScreeningResults";

/** 保留输入中的负号、小数点和空串，只有完整且有限的数字进入策略。 */
function RuleThreshold({ index, value, onValue }: {
  index: number;
  value: number;
  onValue: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <Input
      mono
      inputMode="decimal"
      aria-label={`条件 ${index + 1} 阈值`}
      value={draft ?? String(value)}
      onChange={(e) => {
        const text = e.target.value;
        setDraft(text);
        if (/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(text.trim())) {
          const next = Number(text);
          if (Number.isFinite(next) && next !== value) onValue(next);
        }
      }}
      onBlur={() => setDraft(null)}
      className="w-28"
    />
  );
}

function renderCustomOriginBadge(s: StrategyDefinition) {
  const origin = s.origin || "manual";
  if (origin === "ai_assistant") {
    return (
      <span className="inline-flex items-center gap-0.5 rounded-xs border border-accent/45 bg-accent-soft px-1.5 py-0.5 text-2xs font-medium text-accent">
        <Sparkles className="h-2.5 w-2.5" />
        AI 助手
      </span>
    );
  }
  if (origin === "nl_screener") {
    return (
      <span className="inline-flex items-center gap-0.5 rounded-xs border border-ok/40 bg-ok/12 px-1.5 py-0.5 text-2xs font-medium text-ok">
        自然语言
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-0.5 rounded-xs border border-warn/40 bg-warn/12 px-1.5 py-0.5 text-2xs font-medium text-warn">
      手动创建
    </span>
  );
}

export function renderScreeningDesk(state: NonNullable<ReturnType<typeof useScreenerPageState>>) {
  const {
    activeId,
    activeStrategy,
    customStrategies,
    moduleStrategies,
    screenerTab,
    setScreenerTab,
    dsl,
    setDsl,
    saveName,
    setSaveName,
    saveCategory,
    setSaveCategory,
    savingCustom,
    moduleCollapsed,
    setModuleCollapsed,
    nlPrompt,
    setNlPrompt,
    nlMeta,
    nlLoading,
    universeScope,
    excludeSt,
    excludeBse,
    result,
    running,
    catalogQuery,
    catalog,
    currentScreenTarget,
    editDraft,
    executeScreen,
    handleSelectStrategy,
    handleAddRule,
    loadStudyCase,
    handleUpdateRule,
    handleRemoveRule,
    handleSaveCustom,
    handleDeleteCustom,
    handleSubscribeDynamicGroup,
    dynamicGroupByStrategy,
    subscribingSid,
    runNlCompile,
    requestCopilotAsk,
    fields,
  } = state;

  const isEditingExistingCustom = activeStrategy?.source === "custom";
  const builtinCount = moduleStrategies.filter((s) => s.source === "builtin").length;
  const pluginCount = moduleStrategies.filter((s) => s.source === "plugin").length;
  const plugin = activeStrategy?.source === "plugin";
  const conditions = new Set(plugin ? [] : dsl.rules.map((rule) => rule.field));

  return (
    <>
      {/* 工作台三模式分段切换：避免单页长滚动，按使用流程聚焦 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented<"dsl" | "multifactor" | "backtest">
          wrap
          ariaLabel="选股功能切换"
          value={screenerTab}
          onChange={setScreenerTab}
          options={[
            {
              value: "dsl",
              label: result ? `条件与 AI 选股 (${result.matches.length})` : "条件与 AI 选股",
            },
            { value: "multifactor", label: "多指标综合打分" },
            { value: "backtest", label: "历史策略回测" },
          ]}
        />
        <span className="text-2xs text-faint">
          {screenerTab === "dsl"
            ? "输入中文条件自动转为透明筛选规则，支持验证后一键收录至个人自定义策略库"
            : screenerTab === "multifactor"
              ? "按动量、估值、筹码等多项指标综合权重打分排序"
              : "模拟真实 A 股 T+1、涨跌停与交易税费，回测满意可直接收藏入自定义策略库"}
        </span>
      </div>

      {/* AI 自然语言转透明 JSON DSL 选股条 */}
      {screenerTab === "dsl" && (
        <>
          <section className="panel space-y-2 p-3">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void runNlCompile(nlPrompt);
              }}
              className="flex flex-wrap items-center gap-2"
            >
              <span className="whitespace-nowrap text-sm font-medium text-accent">
                AI 自然语言选股
              </span>
              <Input
                value={nlPrompt}
                onChange={(e) => setNlPrompt(e.target.value)}
                placeholder="输入中文条件，例如：站上20日线且均线多头排列、量比大于1.2、RSI在45到70之间…"
                aria-label="自然语言选股条件"
                className="min-w-[240px] flex-1"
              />
              <Button
                type="submit"
                variant="primary"
                loading={nlLoading}
                disabled={running || nlLoading}
                className="shrink-0"
              >
                {nlLoading ? "编译中…" : "转为透明 DSL 并扫描"}
              </Button>
              <Button
                type="button"
                disabled={nlLoading}
                onClick={() => {
                  const seed = nlPrompt.trim();
                  requestCopilotAsk(
                    seed
                      ? `请帮我基于「${seed}」设计一套透明量化选股 DSL 策略，先执行 180 天组合回测并分析收益、回撤与胜率，如果策略合理请直接帮我保存到我的自定义策略库中。`
                      : "请结合当前市场风格帮我设计一套高胜率低回撤的 A 股自定义选股策略，先运行 180 天组合回测并给出专业分析，然后帮我自动添加到我的自定义策略库。"
                  );
                }}
                title="让右侧 AI 助手设计策略、自动回测分析并直接加入自定义策略库"
                className="shrink-0"
              >
                <Bot className="h-3.5 w-3.5 text-accent" />
                AI 助手生成并入库
              </Button>
            </form>
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="text-faint">常用范式一键填入：</span>
              {NL_EXAMPLES.map((ex) => (
                <button
                  key={ex.label}
                  type="button"
                  disabled={nlLoading || running}
                  onClick={() => void runNlCompile(ex.prompt)}
                  className="rounded-xs border border-line-strong bg-canvas px-2 py-0.5 text-muted transition-colors hover:border-accent hover:text-fg-strong"
                >
                  {ex.label}
                </button>
              ))}
            </div>

            {/* 自然语言刚编译完成后的快捷闭环动作条 */}
            {nlMeta && activeId === "adhoc_dsl" && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-ok/35 bg-ok/8 px-3 py-2 text-xs">
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded-xs border border-ok/40 bg-ok/15 px-1.5 py-0.5 text-2xs font-semibold text-ok">
                      自然语言已编译 · 待入库
                    </span>
                    <span className="font-semibold text-fg-strong">{nlMeta.name}</span>
                    <span className="text-2xs text-faint">
                      ({nlMeta.parser_mode === "llm" ? "AI 模型编译" : "量化语法编译"} · {dsl.rules.length} 条规则)
                    </span>
                  </div>
                  <p className="truncate text-2xs text-muted" title={nlMeta.explanation}>
                    {nlMeta.explanation}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    size="sm"
                    disabled={running}
                    onClick={() => void executeScreen({ dsl, validateHistory: true })}
                  >
                    运行 T+N 验证
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => setScreenerTab("backtest")}
                  >
                    <FlaskConical className="h-3 w-3 text-accent" />
                    去组合回测
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    loading={savingCustom}
                    onClick={() =>
                      void handleSaveCustom({
                        name: saveName.trim() || nlMeta.name,
                        category: saveCategory || "自定义策略",
                        description: nlMeta.explanation,
                        origin: "nl_screener",
                        nlPrompt: nlMeta.prompt,
                      })
                    }
                  >
                    <BookmarkPlus className="h-3 w-3" />
                    添加到自定义策略库
                  </Button>
                </div>
              </div>
            )}
          </section>

          {/* 区域一：我的自定义策略库（独立高亮分区，清晰区分于系统模块策略库） */}
          <section className="panel border-ok/30">
            <div className="panel-head flex-wrap gap-2 bg-ok/5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="panel-title inline-flex items-center gap-1.5 text-fg-strong">
                  <BookmarkCheck className="h-3.5 w-3.5 text-ok" />
                  我的自定义策略库
                </span>
                <span className="rounded-xs border border-ok/40 bg-ok/12 px-1.5 py-0.5 text-2xs font-medium text-ok">
                  个人专属 · {customStrategies.length} 套
                </span>
                <span className="text-2xs text-faint">
                  支持自然语言回测后收录、手动编排保存或由 AI 助手自动生成入库
                </span>
              </div>
              <Button
                size="sm"
                onClick={() =>
                  requestCopilotAsk(
                    "请结合当前 A 股市场风格为我设计 1 套逻辑清晰的自定义选股策略，先运行 180 天组合回测评估收益、最大回撤和胜率，确认表现良好后直接帮我添加到我的自定义策略库中。"
                  )
                }
              >
                <Sparkles className="h-3 w-3 text-accent" />
                让 AI 助手新建策略
              </Button>
            </div>
            <div className="p-2.5">
              {catalogQuery.isLoading && !catalog ? (
                <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
                  {[0, 1].map((idx) => (
                    <div key={idx} className="h-16 animate-pulse rounded-[var(--radius-md)] bg-raised/70" />
                  ))}
                </div>
              ) : customStrategies.length === 0 ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-dashed border-ok/35 bg-canvas/60 px-3.5 py-3 text-xs text-muted">
                  <span>
                    暂无个人自定义策略。您可以在上方用「AI 自然语言选股」编译并回测验证，满意后一键收录；或直接让右侧 AI 助手为您设计、回测并自动加入此库。
                  </span>
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() =>
                      requestCopilotAsk(
                        "请帮我设计一套稳健的右侧趋势回踩选股策略，先执行一次 180 天组合回测分析表现，然后直接帮我添加到我的自定义策略库。"
                      )
                    }
                  >
                    <Bot className="h-3 w-3" />
                    让 AI 帮我创建第一套
                  </Button>
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-2 @[560px]/main:grid-cols-2 @[920px]/main:grid-cols-4">
                  {customStrategies.map((s) => {
                    const selected = s.strategy_id === activeId;
                    const bt = s.backtest_summary;
                    const archiveLabel = bt && portfolioArchiveLabel(bt);
                    return (
                      <div
                        key={s.strategy_id}
                        role="button"
                        tabIndex={0}
                        onClick={() => handleSelectStrategy(s)}
                        onKeyDown={(e) => {
                          if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
                            e.preventDefault();
                            handleSelectStrategy(s);
                          }
                        }}
                        title={s.nl_prompt ? `${s.description}\n原始条件：${s.nl_prompt}` : s.description}
                        className={`cursor-pointer rounded-[var(--radius-md)] border border-l-2 px-3 py-2.5 transition-colors ${
                          selected
                            ? "border-ok/70 border-l-ok bg-ok/10"
                            : "border-ok/25 border-l-ok/75 bg-surface/65 hover:border-ok/55 hover:bg-hover/65"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="truncate text-sm font-semibold text-fg-strong">
                            {s.name}
                          </span>
                          <div className="flex shrink-0 items-center gap-1">
                            {renderCustomOriginBadge(s)}
                            <ConfirmPopover
                              title={`删除自定义策略「${s.name}」？`}
                              description="删除后无法恢复该自定义因子组合。"
                              onConfirm={() => handleDeleteCustom(s.strategy_id, s.name)}
                            >
                              {(triggerProps) => (
                                <button
                                  type="button"
                                  {...triggerProps}
                                  aria-label={`删除自定义策略 ${s.name}`}
                                  className="p-0.5 text-faint hover:text-danger"
                                >
                                  <Trash2 className="h-3 w-3" />
                                </button>
                              )}
                            </ConfirmPopover>
                          </div>
                        </div>
                        <p className="mt-1 line-clamp-1 text-2xs text-muted">{s.description}</p>
                        {archiveLabel && bt?.total_return_pct != null && (
                          <p className="mt-1 text-2xs text-fg">{archiveLabel}</p>
                        )}
                        <div className="mt-1.5 flex items-center justify-between gap-1.5 border-t border-line/60 pt-1.5 text-2xs">
                          {bt && bt.total_return_pct != null ? (
                            <span className="num truncate text-faint">
                              <span className={`font-semibold ${trendClass(bt.total_return_pct)}`}>
                                {bt.kind === "t_plus_n" ? "T+5 " : "回测 "}
                                {formatPct(bt.total_return_pct)}
                              </span>
                              {bt.win_rate_pct != null && ` · 胜率${bt.win_rate_pct.toFixed(0)}%`}
                              {bt.max_drawdown_pct != null && ` · 回撤${bt.max_drawdown_pct.toFixed(1)}%`}
                            </span>
                          ) : (
                            <span className="tag text-2xs">{s.category}</span>
                          )}
                          <div className="flex shrink-0 items-center gap-1">
                            <button
                              type="button"
                              disabled={subscribingSid === s.strategy_id}
                              onClick={(e) => {
                                e.stopPropagation();
                                void handleSubscribeDynamicGroup(s);
                              }}
                              className={`inline-flex shrink-0 items-center gap-0.5 rounded-xs border px-1.5 py-0.5 text-2xs transition-colors ${
                                dynamicGroupByStrategy.has(s.strategy_id)
                                  ? "border-info/50 bg-info/15 font-medium text-info hover:bg-info/25"
                                  : "border-line-strong bg-canvas text-fg hover:border-info hover:text-info"
                              }`}
                              title={
                                dynamicGroupByStrategy.has(s.strategy_id)
                                  ? "已订阅为自选动态分组，点击前往行情首页查看实时个股"
                                  : "将此自定义策略添加到自选股动态分组，按策略实时刷新命中个股"
                              }
                            >
                              <Zap className="h-2.5 w-2.5" />
                              {subscribingSid === s.strategy_id
                                ? "订阅中"
                                : dynamicGroupByStrategy.has(s.strategy_id)
                                  ? "已动态自选"
                                  : "+动态自选"}
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleSelectStrategy(s, { openBacktest: true });
                              }}
                              className="inline-flex shrink-0 items-center gap-0.5 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-accent hover:text-accent"
                              title="前往组合回测实验室检验该自定义策略"
                            >
                              <FlaskConical className="h-2.5 w-2.5" />
                              回测
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </section>

          {/* 区域二：系统模块策略库（内置经典模板 + Python 插件策略，清晰标识不可与自定义混淆） */}
          <Panel
            title={
              <span className="inline-flex items-center gap-1.5">
                <Layers className="h-3.5 w-3.5 text-info" />
                <span>系统模块策略库</span>
                <span className="rounded-xs border border-info/35 bg-info/10 px-1.5 py-0.5 text-2xs font-medium text-info">
                  内置模块 {builtinCount}
                  {pluginCount > 0 ? ` · 插件 ${pluginCount}` : ""}
                </span>
              </span>
            }
            meta={
              <div className="flex flex-wrap items-center justify-end gap-x-2 gap-y-0.5">
                {catalog?.lake_hydration && catalog.lake_hydration.covered_count > 0 && (
                  <span className="whitespace-nowrap">
                    数据湖完整历史 {catalog.lake_hydration.mature_count}/{catalog.lake_hydration.covered_count} 只 (
                    {catalog.lake_hydration.progress_pct.toFixed(0)}%)
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => setModuleCollapsed((v) => !v)}
                  className="inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap text-2xs text-muted hover:text-fg-strong"
                >
                  {moduleCollapsed ? "展开模块库" : "收起"}
                  {moduleCollapsed ? (
                    <ChevronDown className="h-3 w-3" />
                  ) : (
                    <ChevronUp className="h-3 w-3" />
                  )}
                </button>
              </div>
            }
            bodyClassName={moduleCollapsed ? "hidden" : "p-2.5"}
          >
            {catalogQuery.isLoading && !catalog ? (
              <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
                {[0, 1, 2, 3].map((idx) => (
                  <div key={idx} className="h-14 animate-pulse rounded-[var(--radius-md)] bg-raised/70" />
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-2 @[560px]/main:grid-cols-2 @[920px]/main:grid-cols-4">
                {moduleStrategies.map((s) => {
                  const selected = s.strategy_id === activeId;
                  return (
                    <div
                      key={s.strategy_id}
                      role="button"
                      tabIndex={0}
                      onClick={() => handleSelectStrategy(s)}
                      onKeyDown={(e) => {
                        if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
                          e.preventDefault();
                          handleSelectStrategy(s);
                        }
                      }}
                      title={s.description}
                      className={`cursor-pointer rounded-[var(--radius-md)] border px-3 py-2.5 transition-colors ${
                        selected
                          ? "border-accent bg-accent-soft"
                          : "border-line bg-surface/55 hover:border-line-hover hover:bg-hover/60"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="truncate text-sm font-semibold text-fg-strong">
                          {s.name}
                        </span>
                        <div className="flex shrink-0 items-center gap-1">
                          <span
                            className={`rounded-xs border px-1 py-0.5 text-2xs ${
                              s.source === "plugin"
                                ? "border-accent/40 bg-accent-deep text-accent"
                                : "border-line-strong bg-canvas text-faint"
                            }`}
                          >
                            {s.source === "plugin" ? "插件" : "模块"}
                          </span>
                          <span className="tag text-2xs">{s.category}</span>
                        </div>
                      </div>
                      <div className="mt-1 flex items-center justify-between gap-1.5">
                        <p className="line-clamp-1 min-w-0 flex-1 text-2xs text-muted">{s.description}</p>
                        <button
                          type="button"
                          disabled={subscribingSid === s.strategy_id}
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleSubscribeDynamicGroup(s);
                          }}
                          className={`inline-flex shrink-0 items-center gap-0.5 rounded-xs border px-1.5 py-0.5 text-2xs transition-colors ${
                            dynamicGroupByStrategy.has(s.strategy_id)
                              ? "border-info/50 bg-info/15 font-medium text-info hover:bg-info/25"
                              : "border-line bg-canvas text-faint hover:border-info hover:text-info"
                          }`}
                          title={
                            dynamicGroupByStrategy.has(s.strategy_id)
                              ? "已订阅为自选动态分组，点击前往首页查看"
                              : "将此系统模块策略添加到自选动态分组实时跟踪"
                          }
                        >
                          <Zap className="h-2.5 w-2.5" />
                          {subscribingSid === s.strategy_id
                            ? "…"
                            : dynamicGroupByStrategy.has(s.strategy_id)
                              ? "动态自选"
                              : "+动态"}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Panel>

          {/* 可视化条件编排器 + T+N 历史验证 + 选股命中列表（全宽直达） */}
          <div className="space-y-4">
            <div className="space-y-4">
              <section className="panel">
                <div className="panel-head flex-wrap gap-2 py-1.5">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <span className="panel-title">可视化条件编排器 (DSL)</span>
                    {fields.length > 0 && (
                      <span className="text-2xs text-muted">{fields.length} 项因子 · 支持名称和代码搜索</span>
                    )}
                    {activeStrategy ? (
                      <span
                        className={`rounded-xs border px-1.5 py-0.5 text-2xs font-medium ${
                          activeStrategy.source === "custom"
                            ? "border-ok/40 bg-ok/12 text-ok"
                            : "border-info/35 bg-info/10 text-info"
                        }`}
                      >
                        {activeStrategy.source === "custom"
                          ? `我的自定义 · ${activeStrategy.name}`
                          : `系统模块 · ${activeStrategy.name}`}
                      </span>
                    ) : (
                      <span className="rounded-xs border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-2xs font-medium text-warn">
                        临时编排 / 自然语言（未入库）
                      </span>
                    )}
                    {!plugin && <Segmented<"AND" | "OR">
                      size="sm"
                      ariaLabel="条件组合逻辑"
                      value={dsl.logic}
                      onChange={(logic) => {
                        editDraft();
                        setDsl((prev) => ({ ...prev, logic }));
                      }}
                      options={[
                        { value: "AND", label: "全部满足 (AND)" },
                        { value: "OR", label: "任一满足 (OR)" },
                      ]}
                    />}
                  </div>
                  {plugin ? (
                    <Button size="sm" onClick={editDraft}>返回条件草稿</Button>
                  ) : (
                    <Button size="sm" onClick={handleAddRule}>
                      <Plus className="h-3 w-3" />
                      新增因子条件
                    </Button>
                  )}
                </div>

                <div className="space-y-2 p-3.5">
                  <ScreenerStudyCases
                    fields={fields}
                    busy={running || nlLoading || savingCustom}
                    onLoad={loadStudyCase}
                  />
                  {plugin && (
                    <p className="text-xs text-muted">
                      当前使用 Python 插件「{activeStrategy.name}」。扫描和回测均执行插件，原条件草稿已保留。
                    </p>
                  )}
                  {!plugin && dsl.rules.map((rule, idx) => (
                    <div key={idx} className="flex flex-wrap items-center gap-2">
                      <ScreenerFactorSelect
                        label={`条件 ${idx + 1} 因子字段`}
                        value={rule.field}
                        fields={fields}
                        onSelect={({ field, binary }) => {
                          if (binary) handleUpdateRule(idx, { field, op: "==", value: 1 });
                          else if (field === "market_regime") handleUpdateRule(idx, { field, op: "==", value: 0 });
                          else handleUpdateRule(idx, { field });
                        }}
                      />
                      <Select
                        aria-label={`条件 ${idx + 1} 比较符`}
                        value={rule.op}
                        onChange={(e) =>
                          handleUpdateRule(idx, { op: e.target.value as DslRule["op"] })
                        }
                        className="num w-24"
                      >
                        {OPS.map((op) => (
                          <option key={op} value={op}>
                            {op}
                          </option>
                        ))}
                      </Select>
                      <RuleThreshold
                        key={rule.field}
                        index={idx}
                        value={rule.value}
                        onValue={(value) => handleUpdateRule(idx, { value })}
                      />
                      <Button
                        onClick={() => handleRemoveRule(idx)}
                        disabled={dsl.rules.length <= 1}
                        aria-label="移除该条件"
                        title="移除该条件"
                        className="px-2 text-faint"
                      >
                        <Trash2 className="h-3 w-3" />
                      </Button>
                    </div>
                  ))}

                  {conditions.has("boll_v2_screen") && (
                    <p className="text-2xs text-muted">
                      筛选公式要求 BOLLB 上穿 WIDTH、MACD 柱值不下降、此前两日未连续下跌，并且收盘站上走升的 MA60。
                    </p>
                  )}
                  {(conditions.has("boll_v2_buy") || conditions.has("boll_v2_sell")) && (
                    <p className="text-2xs text-muted">
                      B 点要求红柱增强并上穿下轨，或红柱增强、上穿中轨且 OBV 高于 30 日均值。S 点为下穿上轨或中轨，也可在历史策略回测中设为退出条件。
                    </p>
                  )}
                  {conditions.has("market_regime") && (
                    <p className="text-2xs text-muted">
                      沪深 300 站上 MA20 且 20 日涨幅至少 2.5% 为强，低于 MA20 且跌幅至少 2.5% 为弱，其余为震荡。缺少同日行情时不匹配。
                    </p>
                  )}
                  {(conditions.has("turnover_ma20") || conditions.has("turnover_ma5")) && (
                    <p className="text-2xs text-muted">
                      平均换手率要求整个窗口有值。日线缺失时仅匹配同日估值快照，仍有缺失时条件不成立。
                    </p>
                  )}
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
                    {!plugin && <div className="flex flex-wrap items-center gap-1.5">
                      <Input
                        value={saveName}
                        onChange={(e) => setSaveName(e.target.value)}
                        placeholder={
                          isEditingExistingCustom
                            ? `另存为新名称（或留空更新「${activeStrategy?.name}」）`
                            : "输入名称保存到我的自定义策略库…"
                        }
                        aria-label="自定义策略名称"
                        className="w-56"
                      />
                      <Select
                        aria-label="自定义策略分类"
                        value={saveCategory}
                        onChange={(e) => setSaveCategory(e.target.value)}
                        className="w-28"
                      >
                        {CUSTOM_CATEGORIES.map((cat) => (
                          <option key={cat} value={cat}>
                            {cat}
                          </option>
                        ))}
                      </Select>
                      <Button
                        loading={savingCustom}
                        onClick={() =>
                          void handleSaveCustom(
                            isEditingExistingCustom && !saveName.trim()
                              ? {
                                  strategyId: activeStrategy?.strategy_id,
                                  name: activeStrategy?.name,
                                  category: activeStrategy?.category || saveCategory,
                                  description: activeStrategy?.description,
                                }
                              : undefined
                          )
                        }
                      >
                        <Save className="h-3 w-3 text-ok" />
                        {isEditingExistingCustom && !saveName.trim()
                          ? "更新自定义策略"
                          : "保存到自定义库"}
                      </Button>
                    </div>}
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button onClick={() => setScreenerTab("backtest")}>
                        <FlaskConical className="h-3 w-3 text-accent" />
                        去组合回测
                      </Button>
                      <Button
                        variant="primary"
                        loading={running}
                        onClick={() => void executeScreen(currentScreenTarget())}
                      >
                        {!running && <Play className="h-3 w-3" />}
                        {running ? "扫描验证中…" : "立即扫描"}
                      </Button>
                    </div>
                  </div>
                </div>
              </section>

              {/* 轻量化历史信号验证 */}
              {result && !result.validation && (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      size="sm"
                      variant="default"
                      disabled={running}
                      onClick={() =>
                        void executeScreen({ ...currentScreenTarget(), validateHistory: true })
                      }
                    >
                      运行 T+1/3/5/10 历史验证
                    </Button>
                    <span>
                      重新扫描当前条件并统计 A 股 T+1 扣费历史胜率；也可切至「历史策略回测」进行组合净值回测。
                    </span>
                  </div>
                </div>
              )}
              {result?.validation && (
                <section className="panel">
                  <div className="panel-head flex-wrap gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="panel-title">
                        轻量化历史信号验证（{result.strategy_name}）
                      </span>
                      <span className="num panel-meta">
                        {result.validation.lookback_window} · 累计信号 {result.validation.total_signals} 次
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {(!activeStrategy || activeStrategy.source === "custom") && (
                        <Button
                          size="sm"
                          variant="primary"
                          loading={savingCustom}
                          onClick={() =>
                            void handleSaveCustom({
                              strategyId:
                                activeStrategy?.source === "custom"
                                  ? activeStrategy.strategy_id
                                  : undefined,
                              name:
                                saveName.trim() ||
                                activeStrategy?.name ||
                                nlMeta?.name ||
                                `自定义选股_${result.as_of.slice(5)}`,
                              category: activeStrategy?.category || saveCategory || "自定义策略",
                              description:
                                nlMeta?.explanation ||
                                activeStrategy?.description ||
                                `经 T+N 历史验证的自定义策略（${dsl.rules.length} 条因子规则）`,
                              origin:
                                activeStrategy?.source === "custom"
                                  ? activeStrategy.origin
                                  : nlMeta
                                    ? "nl_screener"
                                    : "manual",
                            })
                          }
                        >
                          <BookmarkPlus className="h-3 w-3" />
                          {activeStrategy?.source === "custom"
                            ? "同步验证成绩到自定义库"
                            : "满意？收录至自定义策略库"}
                        </Button>
                      )}
                      <Button
                        size="sm"
                        onClick={() => setScreenerTab("backtest")}
                      >
                        <FlaskConical className="h-3 w-3 text-accent" />
                        做完整组合回测
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => {
                          const h5 = result.validation?.horizons.find((h) => h.days === 5);
                          requestCopilotAsk(
                            `请结合当前页面选股策略「${activeStrategy?.name || nlMeta?.name || result.strategy_name}」的 DSL 规则与历史验证表现（T+5 胜率 ${h5 ? h5.win_rate.toFixed(1) : "-"}%、扣费净收益 ${h5 ? h5.avg_return.toFixed(2) : "-"}%、最大回撤 ${h5 ? h5.max_drawdown.toFixed(1) : "-"}%），帮我评估该策略的优势、潜在失效场景，并建议是否需要运行 180 天组合回测或微调因子阈值。`
                          );
                        }}
                      >
                        <Bot className="h-3 w-3 text-accent" />
                        AI 深度点评
                      </Button>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-4">
                    {result.validation.horizons.map((h) => (
                      <div key={h.horizon} className="bg-panel px-3.5 py-2.5">
                        <div className="flex items-center justify-between text-xs text-faint">
                          <span className="num font-semibold text-fg-strong">{h.horizon} 持仓</span>
                          <span className="num">{h.samples} 样本</span>
                        </div>
                        <div className="num mt-1.5 text-md font-semibold text-accent">
                          胜率 {h.samples > 0 ? `${h.win_rate.toFixed(1)}%` : "—"}
                        </div>
                        <div className="num mt-1 flex items-center justify-between text-xs">
                          <span className={trendClass(h.avg_return)}>
                            扣费净收 {formatPct(h.avg_return)}
                          </span>
                          {h.alpha_vs_hs300 != null ? (
                            <span className={trendClass(h.alpha_vs_hs300)}>
                              超额 {formatPct(h.alpha_vs_hs300)}
                              {h.benchmark_samples != null &&
                                h.benchmark_samples < h.samples &&
                                ` (${h.benchmark_samples}/${h.samples})`}
                            </span>
                          ) : (
                            <span className="text-faint">基准不足</span>
                          )}
                        </div>
                        {!!h.unclosed_samples && (
                          <div className="text-2xs text-warn">
                            期末未平仓 {h.unclosed_samples} 笔
                          </div>
                        )}
                        <div className="num mt-0.5 flex items-center justify-between text-2xs text-faint">
                          <span>赔率 {h.profit_loss_ratio ?? "—"}:1</span>
                          <span className="down">回撤 {h.max_drawdown.toFixed(1)}%</span>
                        </div>
                      </div>
                    ))}
                  </div>
                  {result.validation.regime_slices && result.validation.regime_slices.length > 0 && (
                    <div className="flex flex-wrap items-center gap-4 border-t border-line px-3.5 py-1.5 text-xs text-muted">
                      <span className="text-faint">市场环境切面验证(T+5)：</span>
                      {result.validation.regime_slices.map((rs) => (
                        <span key={rs.regime} className="num">
                          {rs.regime} 胜率 <strong className="text-fg-strong">{rs.win_rate}%</strong> (
                          <span className={trendClass(rs.avg_net_return_t5)}>
                            {formatPct(rs.avg_net_return_t5)}
                          </span>
                          , {rs.samples}次)
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="border-t border-line bg-canvas px-3.5 py-1.5 text-xs text-faint">
                    {result.validation.note}
                  </div>
                </section>
              )}

              {/* 当日选股扫描结果明细表 */}
              {renderScreeningResults(state)}
            </div>
          </div>
        </>
      )}

      {/* P1-3：横截面多因子加权复合打分选股（CSS 隐藏保活，切 Tab 不丢失正在运行或已算完的榜单） */}
      <div className={screenerTab === "multifactor" ? "" : "hidden"}>
        <MultiFactorPanel
          fieldCatalog={catalog?.field_catalog || []}
          presets={catalog?.multifactor_presets}
          universeScope={universeScope}
          excludeSt={excludeSt}
          excludeBse={excludeBse}
        />
      </div>

      {/* V4 组合级事件驱动回测实验室（CSS 隐藏保活，切回时保留 A/B 对比基准与净值曲线） */}
    </>
  );
}
