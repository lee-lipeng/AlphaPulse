/**
 * 市场全景、全市场 5300+ 涨跌分布、隔夜外盘映射与本地模拟持仓风控页（OverviewPage · v2.0）：
 * - 拆分独立 TanStack Query 缓存（指数 / 自选 / 分布 / 外盘 / 持仓），增删自选局部秒更不再整页重拉；
 * - 接入共享单连接 WebSocket 与 TickCell 报价跳动闪烁，关键点位升格为 text-lg；
 * - 移出自选与删除模拟持仓支持乐观更新 + 5 秒 Toast 一键撤销（关闭页面自动 keepalive 落盘）；
 * - 模拟持仓录入内置 A 股手数与科创板规则校验，专业指标挂载 Tooltip 释义。
 */

import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Globe,
  Layers,
  RefreshCw,
} from "lucide-react";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { CommandDeckHero } from "../components/widgets/CommandDeckHero";
import { CrossLayerResonanceCard } from "../components/widgets/CrossLayerResonanceCard";
import { MarketCycleResonanceCard } from "../components/widgets/MarketCycleResonanceCard";
import { MarketDeepInsightCard } from "../components/widgets/MarketDeepInsightCard";
import { AutoRefreshControl, Button, Kbd, NumberInput, PageHeader, Tooltip } from "../components/ui/primitives";
import { formatPct, formatPrice, formatSigned, trendClass } from "../lib/format";
import { renderPortfolioRisk } from "./OverviewPage.PortfolioRisk";
import { renderMarketPulse } from "./OverviewPage.MarketPulse";
import { useOverviewPageState } from "./OverviewPage.state";

export function OverviewPage() {
  const state = useOverviewPageState();
  const { navigate, intervalMs, macroRadarExpanded, setMacroRadarExpanded, lowerDeckTab, syncingEod,
    capitalInput, setCapitalInput, editingCapital, setEditingCapital, indicesQuery, liveIndices, watchlistQuery,
    globalMacroStrip, autoSync, breadthQuery, breadthDist, macro, portfolio, ws, refreshAll, handleTriggerEodSync,
    handleSaveCapital, anyFetching,
  } = state;
  const coverage = autoSync?.coverage;
  const needsHistory = coverage && coverage.breadth_date < coverage.target_date
    && coverage.breadth_sample_count < coverage.breadth_required_count;
  const historyProgress = needsHistory
    ? `${coverage.breadth_sample_count}/${coverage.breadth_required_count} 只`
    : "";
  const syncing = syncingEod || autoSync?.state === "syncing";

  return (
    <div className="space-y-4">
      <PageHeader
        title="行情首页"
        meta={
          <span className="inline-flex flex-wrap items-center gap-2">
            <span>指数源 {Array.from(new Set(liveIndices.map((q) => q.source).filter(Boolean))).join(" / ") || indicesQuery.data?.source || ws.source || "—"}</span>
            {breadthDist && breadthDist.sample_count > 0 && (
              <>
                <span className="text-line-strong">·</span>
                <span className="num">
                  涨跌样本 {breadthDist.sample_count} 只（{breadthDist.st_scope}）
                </span>
                <span className="num">{breadthDist.source} · {breadthDist.as_of}</span>
              </>
            )}
          </span>
        }
      >
        <button
          type="button"
          onClick={() => void handleTriggerEodSync()}
          disabled={syncing}
          className="relative inline-flex h-7 items-center gap-1.5 overflow-hidden rounded-sm border border-line bg-panel px-2.5 text-xs text-muted transition-colors hover:border-line-hover hover:text-fg-strong disabled:opacity-75"
          title={
            autoSync
              ? [
                  "启动、收盘后及每 30 分钟自动复检。点击可立即补齐市场宽度所需的历史日线。",
                  `· 核心指数齐备日期：${autoSync.coverage.indices_date || "待同步"}`,
                  ...(autoSync.coverage.missing_indices.length
                    ? [`· ${autoSync.latest_closed_day} 缺少指数：${autoSync.coverage.missing_indices.join("、")}`]
                    : []),
                  `· 全市场日线：${autoSync.coverage.daily_bars_full_date || "待同步"} (${autoSync.coverage.daily_bars_target_count} 只)`,
                  `· 市场宽度：${autoSync.coverage.breadth_date || "待同步"}`,
                  ...(coverage?.breadth_required_count
                    ? [`· 宽度有效样本：${coverage.breadth_sample_count} 只，至少需 ${coverage.breadth_required_count} 只（每只 ≥ ${coverage.breadth_min_bars} 根日线）`]
                    : []),
                  `· 情绪周期：${autoSync.coverage.sentiment_date || "待同步"}`,
                  "以下数据按各自公布时间更新",
                  `· 宽基 ETF：${autoSync.coverage.etf_date || "待同步"}`,
                  `· 期权多空：${autoSync.coverage.options_date || "待同步"}`,
                  `· 宏观估值：${autoSync.coverage.macro_date || "待同步"}`,
                  ...(!syncing && autoSync.last_error ? [`上次同步：${autoSync.last_error}`] : []),
                ].join("\n")
              : "系统后台自动同步全市场行情数据"
          }
        >
          {syncing ? (
            <>
              <RefreshCw className="h-3 w-3 animate-spin text-accent" />
              <span className="text-fg">
                {autoSync?.current_step || "同步中…"}
                {historyProgress && <span className="num"> · {historyProgress}</span>}
              </span>
            </>
          ) : autoSync?.all_fresh ? (
            <>
              <CheckCircle2 className="h-3 w-3 text-[var(--color-ok)]" />
              <span className="num">核心行情已同步 · {autoSync.latest_closed_day.slice(5)}</span>
            </>
          ) : (
            <>
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--color-warn)]" />
              <span className="num">{historyProgress ? `宽度样本 ${historyProgress} · 补齐` : "自动补齐待更新"}</span>
            </>
          )}
          {needsHistory && (
            <span
              aria-hidden="true"
              className="absolute bottom-0 left-0 h-0.5 bg-accent transition-[width]"
              style={{ width: `${100 * coverage.breadth_sample_count / coverage.breadth_required_count}%` }}
            />
          )}
        </button>
        <AutoRefreshControl
          page="overview"
          updatedAt={indicesQuery.dataUpdatedAt || watchlistQuery.dataUpdatedAt}
          isFetching={anyFetching}
          onRefresh={refreshAll}
        />
      </PageHeader>

      {/* v4.0 交易时钟智能驾驶舱主控卡：随盘前/竞价/盘中/尾盘/盘后动态切换核心决策焦点 */}
      <ErrorBoundary resetKey="command-deck">
        <CommandDeckHero
          refetchInterval={intervalMs}
          breadth={breadthDist}
          breadthLoading={breadthQuery.isFetching}
        />
      </ErrorBoundary>

      {/* v5.0 首屏减负：将外盘锚 / 全球宏观 / 六层共振 / 周期共振灯 / 跨日深研收束为单行态势摘要条（默认折叠，让 10 大指数与自选首屏直达） */}
      <section className="panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <button
              type="button"
              onClick={() => setMacroRadarExpanded((v) => !v)}
              className="inline-flex items-center gap-1.5 font-semibold text-fg-strong transition-colors hover:text-accent"
              aria-expanded={macroRadarExpanded}
            >
              <Layers className="h-3.5 w-3.5 text-accent" />
              <span>跨市场全景与六层共振</span>
              {macroRadarExpanded ? (
                <ChevronUp className="h-3.5 w-3.5 text-faint" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 text-faint" />
              )}
            </button>
            {globalMacroStrip && globalMacroStrip.lake_stats.row_count > 0 && (
              <>
                <span className="rounded-[var(--radius-xs)] border border-line bg-canvas px-1.5 py-0.5 text-2xs text-fg-strong">
                  {(globalMacroStrip.banner.cycle_quadrant_label || "").split("（")[0] || "宏观中性"}
                </span>
                {globalMacroStrip.banner.open_rai_score != null && (
                  <span className="text-muted">
                    Open-RAI{" "}
                    <span
                      className={`num font-semibold ${
                        globalMacroStrip.banner.open_rai_score <= -1.5
                          ? "text-up"
                          : globalMacroStrip.banner.open_rai_score >= 1.2
                            ? "text-warn"
                            : "text-fg-strong"
                      }`}
                    >
                      {globalMacroStrip.banner.open_rai_score > 0 ? "+" : ""}
                      {globalMacroStrip.banner.open_rai_score.toFixed(2)}
                    </span>
                  </span>
                )}
                {globalMacroStrip.cycle_risk.recession_credit_radar.vix != null && (
                  <span className="text-muted">
                    VIX{" "}
                    <span className="num text-fg">
                      {globalMacroStrip.cycle_risk.recession_credit_radar.vix.toFixed(1)}
                    </span>
                  </span>
                )}
                {globalMacroStrip.black_swan_alerts.length > 0 && (
                  <span className="inline-flex items-center gap-1 rounded-[var(--radius-xs)] border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-2xs font-medium text-danger">
                    <AlertTriangle className="h-3 w-3" />
                    黑天鹅预警 {globalMacroStrip.black_swan_alerts.length} 项
                  </span>
                )}
              </>
            )}
            {!macroRadarExpanded &&
              macro &&
              macro.global_anchors.slice(0, 3).map((g) => {
                const isFx = g.code === "whUSDCNH";
                const cls = isFx ? "text-fg" : trendClass(g.pct_chg);
                return (
                  <span key={g.code} className="hidden items-center gap-1 @[1180px]/main:inline-flex">
                    <span className="text-faint">{g.name}</span>
                    <span className={`num font-medium ${cls}`}>{formatPct(g.pct_chg)}</span>
                  </span>
                );
              })}
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => navigate("/macro")}
              className="inline-flex items-center gap-1 text-2xs text-accent hover:underline"
            >
              <Globe className="h-3 w-3" />
              全球宏观终端
              <Kbd>G W</Kbd>
              <ArrowRight className="h-3 w-3" />
            </button>
            <button
              type="button"
              onClick={() => setMacroRadarExpanded((v) => !v)}
              className="rounded-[var(--radius-xs)] border border-line bg-canvas px-2 py-0.5 text-2xs text-muted transition-colors hover:border-line-hover hover:text-fg-strong"
            >
              {macroRadarExpanded ? "收起 5 维全景" : "展开 5 维全景"}
            </button>
          </div>
        </div>
      </section>

      {macroRadarExpanded && (
        <div className="space-y-3">
          {/* 隔夜全球外盘与离岸人民币映射条 */}
          {macro && macro.global_anchors.length > 0 && (
            <section className="panel overflow-hidden">
              <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-1.5 text-xs">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="font-medium text-fg-strong">外盘与跨市场锚</span>
                  {macro.global_anchors.map((g) => {
                    const isFx = g.code === "whUSDCNH";
                    const cls = isFx ? "text-fg" : trendClass(g.pct_chg);
                    return (
                      <span key={g.code} className="inline-flex items-center gap-1.5">
                        <span className="text-muted">{g.name}</span>
                        <span className={`num font-medium ${cls}`}>
                          {isFx ? g.price.toFixed(4) : formatPrice(g.price)}
                        </span>
                        <span className={`num ${cls}`}>{formatPct(g.pct_chg)}</span>
                      </span>
                    );
                  })}
                </div>
                {macro.mapping_hints[0] && (
                  <span className="truncate text-accent">{macro.mapping_hints[0]}</span>
                )}
              </div>
            </section>
          )}

          {/* 全球宏观详细摘要条 */}
          {globalMacroStrip && globalMacroStrip.lake_stats.row_count > 0 && (
            <section
              role="button"
              tabIndex={0}
              onClick={() => navigate("/macro")}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  navigate("/macro");
                }
              }}
              className="panel group cursor-pointer overflow-hidden transition-colors hover:border-accent/60"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="inline-flex items-center gap-1.5 font-medium text-fg-strong">
                    <Globe className="h-3.5 w-3.5 text-accent" />
                    全球宏观温度
                  </span>
                  <span className="text-muted">
                    流动性{" "}
                    <span className="font-medium text-fg">
                      {globalMacroStrip.liquidity.usd_net_liquidity.available &&
                      globalMacroStrip.liquidity.usd_net_liquidity.net_liquidity_b != null
                        ? `${globalMacroStrip.liquidity.usd_net_liquidity.net_liquidity_b.toFixed(0)}B`
                        : globalMacroStrip.banner.liquidity_signal}
                    </span>
                  </span>
                  <span className="text-muted">
                    美元{" "}
                    <span className="text-fg">
                      {(globalMacroStrip.banner.dollar_smile_label || "").split(" · ")[0] || "—"}
                    </span>
                  </span>
                  {globalMacroStrip.rates.us10y_decomposition.real_10y_tips != null && (
                    <span className="text-muted">
                      10Y TIPS{" "}
                      <span
                        className={`num font-medium ${
                          globalMacroStrip.rates.us10y_decomposition.real_10y_tips >= 2.4
                            ? "text-warn"
                            : "text-fg"
                        }`}
                      >
                        {globalMacroStrip.rates.us10y_decomposition.real_10y_tips.toFixed(2)}%
                      </span>
                    </span>
                  )}
                </div>
                <span className="inline-flex items-center gap-1 text-2xs text-accent group-hover:underline">
                  进入全球宏观与资讯工作台
                  <ArrowRight className="h-3 w-3" />
                </span>
              </div>
            </section>
          )}

          {/* 全市场六层资金流向共振与背离雷达 + 72h 事件风险护栏 */}
          <ErrorBoundary resetKey="overview-cross-layer">
            <CrossLayerResonanceCard compact />
          </ErrorBoundary>

          {/* 五维跨市场周期顶底共振灯 */}
          <MarketCycleResonanceCard compact />

          {/* 跨日行情深度解读 */}
          <ErrorBoundary resetKey="overview-deep-insight">
            <MarketDeepInsightCard compact />
          </ErrorBoundary>
        </div>
      )}{renderMarketPulse(state)}{lowerDeckTab !== "watch" && portfolio && (
        <section className="panel">
          <div className="panel-head flex-wrap gap-2 py-1.5">
            <div className="flex flex-wrap items-center gap-3">
              <span className="panel-title">模拟持仓与仓位管理</span>
              <span className="num text-xs text-muted">
                总本金{" "}
                <strong className="text-fg-strong">
                  {(portfolio.total_capital / 10000).toFixed(2)}万
                </strong>
              </span>
              <span className="num inline-flex items-center gap-1 text-xs text-muted">
                <span>持仓暴露</span>
                <strong
                  className={
                    portfolio.total_exposure_pct > portfolio.regime_cap_pct + 5
                      ? "text-danger"
                      : "text-fg-strong"
                  }
                >
                  {portfolio.total_exposure_pct.toFixed(1)}%
                </strong>
                <span className="text-faint">
                  (风控建议上限 {portfolio.regime_cap_pct.toFixed(0)}%)
                </span>
                <Tooltip content="同步融合大盘红绿灯总闸门（硬封顶）与短线情绪温度动态校准建议最高总仓位上限；超配超过 5% 将触发风控红灯提醒。" />
              </span>
              <span className="num text-xs text-muted">
                浮动盈亏{" "}
                <strong className={trendClass(portfolio.total_unrealized_pnl)}>
                  {formatSigned(portfolio.total_unrealized_pnl)} (
                  {formatPct(portfolio.total_return_on_capital_pct)})
                </strong>
              </span>
            </div>

            <div className="flex items-center gap-2">
              {editingCapital ? (
                <form
                  onSubmit={(e) => void handleSaveCapital(e)}
                  className="flex items-center gap-1.5"
                >
                  <NumberInput
                    controlSize="sm"
                    step={10000}
                    min={1000}
                    value={capitalInput}
                    onChange={setCapitalInput}
                    className="w-28"
                    placeholder="总本金(元)"
                    aria-label="总本金(元)"
                  />
                  <Button type="submit" size="sm" variant="primary">
                    保存
                  </Button>
                  <Button size="sm" onClick={() => setEditingCapital(false)}>
                    取消
                  </Button>
                </form>
              ) : (
                <Button size="sm" onClick={() => setEditingCapital(true)}>
                  调整本金
                </Button>
              )}
            </div>
          </div>{renderPortfolioRisk(state)}
        </section>
      )}
    </div>
  );
}
