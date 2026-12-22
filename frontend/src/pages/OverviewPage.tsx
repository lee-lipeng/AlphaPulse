/**
 * 市场全景、全市场 5300+ 涨跌分布、隔夜外盘映射与本地模拟持仓风控页（OverviewPage · v2.0）：
 * - 拆分独立 TanStack Query 缓存（指数 / 自选 / 分布 / 外盘 / 持仓），增删自选局部秒更不再整页重拉；
 * - 接入共享单连接 WebSocket 与 TickCell 报价跳动闪烁，关键点位升格为 text-lg；
 * - 移出自选与删除模拟持仓支持乐观更新 + 5 秒 Toast 一键撤销（关闭页面自动 keepalive 落盘）；
 * - 模拟持仓录入内置 A 股手数与科创板规则校验，专业指标挂载 Tooltip 释义。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  CheckCircle2,
  Download,
  Globe,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Upload,
} from "lucide-react";
import { IndexOverviewChart } from "../components/charts/IndexOverviewChart";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { CommandDeckHero } from "../components/widgets/CommandDeckHero";
import { CrossLayerResonanceCard } from "../components/widgets/CrossLayerResonanceCard";
import { MarketCycleResonanceCard } from "../components/widgets/MarketCycleResonanceCard";
import { MarketDeepInsightCard } from "../components/widgets/MarketDeepInsightCard";
import { WatchlistAddForm } from "../components/widgets/WatchlistAddForm";
import {
  AutoRefreshControl,
  Button,
  DataState,
  Input,
  Kbd,
  MicroBar,
  NumberInput,
  PageHeader,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
  SkeletonTable,
  SortableTh,
  TickCell,
  Tooltip,
  interactiveRowProps,
  useTableSort,
} from "../components/ui/primitives";
import { preferSocketQuote, useMarketSocket } from "../hooks/useMarketSocket";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { readFileAsBase64 } from "../lib/exportDoc";
import {
  formatAmount,
  formatMarketCapYi,
  formatPct,
  formatPrice,
  formatSigned,
  priceDigitsOf,
  trendClass,
} from "../lib/format";
import { validatePositionInput } from "../lib/validation";
import { scheduleUndoable, toast } from "../stores/toast";
import type { WatchlistEntry } from "../types/market";

type WatchSortField = "price" | "pct_chg" | "amount" | "turnover" | "total_mv";

/** 指数卡片内嵌日内分时微缩曲线（SVG Sparkline · DATA-COMP-04，零外部依赖且自动跟随主题涨跌色） */
function IndexSparkline({
  points,
  prevClose,
  isUp,
}: {
  points?: number[];
  prevClose: number;
  isUp: boolean;
}) {
  if (!points || points.length < 3) return null;
  const w = 120;
  const h = 24;
  const allVals = prevClose > 0 ? [...points, prevClose] : points;
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const span = maxV - minV || 1;
  const toY = (v: number) => h - 2 - ((v - minV) / span) * (h - 4);
  const coords = points.map((v, i) => {
    const x = (i / Math.max(1, points.length - 1)) * w;
    return `${x.toFixed(1)},${toY(v).toFixed(1)}`;
  });
  const linePath = `M ${coords.join(" L ")}`;
  const areaPath = `${linePath} L ${w},${h} L 0,${h} Z`;
  const strokeColor = isUp ? "var(--color-up)" : "var(--color-down)";
  const fillColor = isUp ? "var(--color-up-soft)" : "var(--color-down-soft)";
  const refY = prevClose > 0 ? toY(prevClose) : null;

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      className="mt-1.5 h-6 w-full overflow-visible"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {refY !== null && (
        <line
          x1="0"
          y1={refY}
          x2={w}
          y2={refY}
          stroke="var(--color-line-strong)"
          strokeWidth="0.8"
          strokeDasharray="2 2"
        />
      )}
      <path d={areaPath} fill={fillColor} />
      <path d={linePath} fill="none" stroke={strokeColor} strokeWidth="1.35" strokeLinecap="round" />
    </svg>
  );
}

export function OverviewPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { intervalMs } = useRefreshPolicy("overview");

  const [distTab, setDistTab] = useState<"full" | "indices">("full");
  const [lowerDeckTab, setLowerDeckTab] = useState<"watch" | "portfolio" | "all">("watch");
  const [syncingEod, setSyncingEod] = useState(false);

  const [showWatchImport, setShowWatchImport] = useState(false);
  const [watchImportText, setWatchImportText] = useState("");
  const [importingWatch, setImportingWatch] = useState(false);
  const watchFileRef = useRef<HTMLInputElement | null>(null);

  // 模拟持仓录入表单与校验态
  const [posSymbol, setPosSymbol] = useState("");
  const [posShares, setPosShares] = useState("");
  const [posCost, setPosCost] = useState("");
  const [posStop, setPosStop] = useState("");
  const [posTouched, setPosTouched] = useState(false);
  const [savingPos, setSavingPos] = useState(false);

  const [capitalInput, setCapitalInput] = useState("");
  const [editingCapital, setEditingCapital] = useState(false);
  const [excludeStBreadth, setExcludeStBreadth] = useState(true);

  const indicesQuery = useQuery({
    queryKey: ["core-indices"],
    queryFn: ({ signal }) => api.getCoreIndices({ signal }),
    refetchInterval: intervalMs,
  });

  const watchlistQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    refetchInterval: intervalMs,
  });

  const breadthQuery = useQuery({
    queryKey: ["breadth-distribution", excludeStBreadth],
    queryFn: ({ signal }) => api.getBreadthDistribution(false, { signal }, excludeStBreadth),
    placeholderData: keepPreviousData,
    refetchInterval: intervalMs,
  });

  const macroQuery = useQuery({
    queryKey: ["macro-overview"],
    queryFn: ({ signal }) => api.getMacroOverview({ signal }),
    refetchInterval: intervalMs ? Math.max(60_000, intervalMs) : false,
  });

  const globalMacroStripQuery = useQuery({
    queryKey: ["global-macro-strip"],
    queryFn: ({ signal }) => api.getGlobalMacroOverview(false, { signal }),
    staleTime: 180_000,
    retry: 0,
  });
  const globalMacroStrip = globalMacroStripQuery.data ?? null;

  const portfolioQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    refetchInterval: intervalMs,
  });

  const autoSyncQuery = useQuery({
    queryKey: ["auto-sync-status"],
    queryFn: ({ signal }) => api.getAutoSyncStatus({ signal }),
    refetchInterval: (q) => (q.state.data?.state === "syncing" ? 3_500 : 60_000),
  });

  const autoSync = autoSyncQuery.data ?? null;
  const prevSyncStateRef = useRef<string>("");

  // 后台自动入库完成后，静默刷新首页分布、指数与跨日深研卡片，无需用户手动刷新
  useEffect(() => {
    const cur = autoSync?.state ?? "";
    if (prevSyncStateRef.current === "syncing" && cur === "up_to_date") {
      void Promise.all([
        queryClient.invalidateQueries({ queryKey: ["breadth-distribution"] }),
        queryClient.invalidateQueries({ queryKey: ["deep-market-insight"] }),
        queryClient.invalidateQueries({ queryKey: ["sentiment-ladder"] }),
        queryClient.invalidateQueries({ queryKey: ["core-indices"] }),
      ]);
    }
    prevSyncStateRef.current = cur;
  }, [autoSync?.state, queryClient]);

  const indices = indicesQuery.data?.items || [];
  const watchlist = watchlistQuery.data?.items || [];
  const breadthDist = breadthQuery.data ?? null;
  const macro = macroQuery.data ?? null;
  const portfolio = portfolioQuery.data ?? null;

  useEffect(() => {
    if (portfolio && !editingCapital) {
      setCapitalInput(String(portfolio.total_capital));
    }
  }, [portfolio, editingCapital]);

  const subscribeSymbols = useMemo(() => {
    const set = new Set<string>();
    indices.forEach((i) => set.add(i.symbol));
    watchlist.forEach((w) => set.add(w.symbol));
    portfolio?.positions.forEach((p) => set.add(p.symbol));
    return Array.from(set);
  }, [indices, watchlist, portfolio]);

  const ws = useMarketSocket(subscribeSymbols);

  const liveIndices = useMemo(
    () =>
      indices.map((item) => {
        const quote = preferSocketQuote(ws.quotes[item.symbol], item);
        return quote !== item && quote ? { ...quote, sparkline: item.sparkline } : item;
      }),
    [indices, ws.quotes]
  );

  const liveWatchlist = useMemo(
    () =>
      watchlist.map((item) => ({
        ...item,
        quote: preferSocketQuote(ws.quotes[item.symbol], item.quote) ?? item.quote,
      })),
    [watchlist, ws.quotes]
  );

  const sortExtractors = useMemo<
    Record<WatchSortField, (row: WatchlistEntry) => number | null | undefined>
  >(
    () => ({
      price: (r) => r.quote?.price,
      pct_chg: (r) => r.quote?.pct_chg,
      amount: (r) => r.quote?.amount,
      turnover: (r) => r.quote?.turnover_rate,
      total_mv: (r) => r.quote?.total_mv,
    }),
    []
  );

  const { sortedRows, sortKey, sortDir, toggleSort } = useTableSort(
    liveWatchlist,
    sortExtractors,
    null,
    "desc",
    "overview-watchlist"
  );

  const maxAmount = useMemo(
    () => Math.max(1, ...liveWatchlist.map((r) => r.quote?.amount || 0)),
    [liveWatchlist]
  );

  const maxBucketCount = useMemo(
    () => Math.max(1, ...(breadthDist?.buckets.map((b) => b.count) || [1])),
    [breadthDist]
  );

  const posValidation = useMemo(
    () =>
      validatePositionInput({
        symbol: posSymbol,
        shares: posShares,
        cost: posCost,
        stop: posStop,
      }),
    [posSymbol, posShares, posCost, posStop]
  );

  const refreshAll = () => {
    void Promise.all([
      indicesQuery.refetch(),
      watchlistQuery.refetch(),
      breadthQuery.refetch(),
      macroQuery.refetch(),
      portfolioQuery.refetch(),
    ]);
  };

  const handleBatchImportWatchlist = async (payload: {
    raw_text?: string;
    content_base64?: string;
  }) => {
    setImportingWatch(true);
    try {
      const res = await api.importWatchlistBatch({ ...payload, group_name: "核心观察" });
      await watchlistQuery.refetch();
      toast.ok(
        `自选导入完成：识别 ${res.parsed_count} 只，新增 ${res.added_count} 只（跳过重复 ${res.skipped_count}）`
      );
      setWatchImportText("");
      setShowWatchImport(false);
    } catch (err) {
      toast.error((err as Error).message || "批量导入自选失败");
    } finally {
      setImportingWatch(false);
    }
  };

  const handleWatchFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const b64 = await readFileAsBase64(file);
      await handleBatchImportWatchlist({ content_base64: b64 });
    } catch (err) {
      toast.error((err as Error).message || "读取自选文件失败");
    }
  };

  const handleDeleteWatchlist = (row: WatchlistEntry) => {
    const prevSnapshot = watchlistQuery.data;
    scheduleUndoable({
      key: `wl-del-${row.id}`,
      message: `已移出 ${row.name} (${row.symbol})`,
      applyOptimistic: () => {
        queryClient.setQueryData(["watchlist"], (old: typeof prevSnapshot) =>
          old ? { ...old, items: old.items.filter((item) => item.id !== row.id) } : old
        );
      },
      rollback: () => {
        if (prevSnapshot) queryClient.setQueryData(["watchlist"], prevSnapshot);
      },
      commit: () => api.deleteWatchlist(row.id),
      keepaliveFlush: () => {
        void api.deleteWatchlist(row.id, { keepalive: true });
      },
    });
  };

  const handleTriggerEodSync = async () => {
    setSyncingEod(true);
    try {
      const res = await api.triggerAutoSyncNow(false);
      queryClient.setQueryData(["auto-sync-status"], res);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["breadth-distribution"] }),
        queryClient.invalidateQueries({ queryKey: ["deep-market-insight"] }),
        queryClient.invalidateQueries({ queryKey: ["sentiment-ladder"] }),
      ]);
      toast.ok(
        res.last_actions.length > 0
          ? `行情自动同步完成：${res.last_actions.join("、")}`
          : `全部市场数据已是最新（截至 ${res.latest_closed_day}）`
      );
    } catch (err) {
      toast.error((err as Error).message || "行情同步失败", {
        action: { label: "重试", onClick: () => void handleTriggerEodSync() },
      });
    } finally {
      setSyncingEod(false);
    }
  };

  const handleSavePosition = async (e: React.FormEvent) => {
    e.preventDefault();
    setPosTouched(true);
    if (posValidation.hasError) return;

    setSavingPos(true);
    try {
      const next = await api.upsertPortfolioPosition({
        symbol: posSymbol.trim(),
        shares: Number(posShares),
        avg_cost: Number(posCost),
        stop_loss: posStop.trim() ? Number(posStop) : null,
      });
      queryClient.setQueryData(["portfolio"], next);
      setPosSymbol("");
      setPosShares("");
      setPosCost("");
      setPosStop("");
      setPosTouched(false);
      if (posValidation.warnings.length > 0) {
        toast.warn("模拟持仓已录入", { detail: posValidation.warnings.join("；") });
      } else {
        toast.ok("模拟持仓已更新");
      }
    } catch (err) {
      toast.error((err as Error).message || "保存模拟持仓失败");
    } finally {
      setSavingPos(false);
    }
  };

  const handleDeletePosition = (sym: string, name: string) => {
    const prevPortfolio = portfolioQuery.data;
    scheduleUndoable({
      key: `pos-del-${sym}`,
      message: `已移除模拟持仓 ${name} (${sym})`,
      applyOptimistic: () => {
        queryClient.setQueryData(["portfolio"], (old: typeof prevPortfolio) =>
          old ? { ...old, positions: old.positions.filter((p) => p.symbol !== sym) } : old
        );
      },
      rollback: () => {
        if (prevPortfolio) queryClient.setQueryData(["portfolio"], prevPortfolio);
      },
      commit: async () => {
        const next = await api.deletePortfolioPosition(sym);
        queryClient.setQueryData(["portfolio"], next);
      },
      keepaliveFlush: () => {
        void api.deletePortfolioPosition(sym, { keepalive: true });
      },
    });
  };

  const handleSaveCapital = async (e: React.FormEvent) => {
    e.preventDefault();
    const val = Number(capitalInput);
    if (!Number.isFinite(val) || val <= 0) {
      toast.error("账户总本金须为大于 0 的数字");
      return;
    }
    try {
      const next = await api.updatePortfolioCapital(val);
      queryClient.setQueryData(["portfolio"], next);
      setEditingCapital(false);
      toast.ok(`账户总本金已更新为 ${(val / 10000).toFixed(2)} 万元`);
    } catch (err) {
      toast.error((err as Error).message || "更新本金失败");
    }
  };

  const anyFetching =
    indicesQuery.isFetching || watchlistQuery.isFetching || breadthQuery.isFetching;

  return (
    <div className="space-y-4">
      <PageHeader
        title="行情首页"
        meta={
          <span className="inline-flex flex-wrap items-center gap-2">
            <span>数据源：{ws.source || indicesQuery.data?.source || "—"}</span>
            {breadthDist && breadthDist.sample_count > 0 && (
              <>
                <span className="text-line-strong">·</span>
                <span className="num">全市场样本 {breadthDist.sample_count} 只</span>
              </>
            )}
          </span>
        }
      >
        <button
          type="button"
          onClick={() => void handleTriggerEodSync()}
          disabled={syncingEod || autoSync?.state === "syncing"}
          className="inline-flex h-7 items-center gap-1.5 rounded-[3px] border border-line bg-panel px-2.5 text-xs text-muted transition-colors hover:border-line-hover hover:text-fg-strong disabled:opacity-75"
          title={
            autoSync
              ? [
                  "系统于启动、收盘后及每30分钟自动补齐入库，无需手动操作（点击可立即复检）",
                  `· 指数日线：${autoSync.coverage.indices_date || "待同步"}`,
                  `· 全市场日线：${autoSync.coverage.daily_bars_full_date || "待同步"} (${autoSync.coverage.daily_bars_target_count} 只)`,
                  `· 市场宽度：${autoSync.coverage.breadth_date || "待同步"}`,
                  `· 情绪周期：${autoSync.coverage.sentiment_date || "待同步"}`,
                  `· 宽基 ETF：${autoSync.coverage.etf_date || "待同步"}`,
                ].join("\n")
              : "系统后台自动同步全市场行情数据"
          }
        >
          {syncingEod || autoSync?.state === "syncing" ? (
            <>
              <RefreshCw className="h-3 w-3 animate-spin text-accent" />
              <span className="text-fg">
                自动同步中{autoSync?.current_step ? ` · ${autoSync.current_step}` : "…"}
              </span>
            </>
          ) : autoSync?.all_fresh ? (
            <>
              <CheckCircle2 className="h-3 w-3 text-[var(--color-ok)]" />
              <span className="num">数据已自动同步 · {autoSync.latest_closed_day.slice(5)}</span>
            </>
          ) : (
            <>
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--color-warn)]" />
              <span>自动补齐待更新</span>
            </>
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
        <CommandDeckHero refetchInterval={intervalMs} />
      </ErrorBoundary>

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

      {/* Phase 3: 全球宏观温度微条（一键直达 /global-macro · 快捷键 G W） */}
      {globalMacroStrip && globalMacroStrip.lake_stats.row_count > 0 && (
        <section
          role="button"
          tabIndex={0}
          onClick={() => navigate("/global-macro")}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              navigate("/global-macro");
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
              <span className="rounded-[2px] border border-line bg-canvas px-1.5 py-0.5 text-2xs text-fg-strong">
                {(globalMacroStrip.banner.cycle_quadrant_label || "").split("（")[0] || "宏观中性"}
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
              {globalMacroStrip.cycle_risk.recession_credit_radar.vix != null && (
                <span className="text-muted">
                  VIX{" "}
                  <span className="num text-fg">
                    {globalMacroStrip.cycle_risk.recession_credit_radar.vix.toFixed(1)}
                  </span>
                </span>
              )}
              {globalMacroStrip.black_swan_alerts.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-[2px] border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-2xs font-medium text-danger">
                  <AlertTriangle className="h-3 w-3" />
                  黑天鹅预警 {globalMacroStrip.black_swan_alerts.length} 项
                </span>
              )}
            </div>
            <span className="inline-flex items-center gap-1 text-2xs text-accent group-hover:underline">
              进入全球宏观终端
              <Kbd>G W</Kbd>
              <ArrowRight className="h-3 w-3" />
            </span>
          </div>
        </section>
      )}

      {/* P1: 全市场六层资金流向共振与背离雷达 + 72h 事件风险护栏 */}
      <ErrorBoundary resetKey="overview-cross-layer">
        <CrossLayerResonanceCard compact />
      </ErrorBoundary>

      {/* 五维跨市场周期顶底共振灯 */}
      <MarketCycleResonanceCard compact />

      {/* v5.0 跨日行情深度解读：结合近5~20日量价、情绪斜率与主线延续性给出独到定调 */}
      <ErrorBoundary resetKey="overview-deep-insight">
        <MarketDeepInsightCard compact />
      </ErrorBoundary>

      {/* 10 大核心宽基指数发丝网格 */}
      <DataState
        loading={indicesQuery.isLoading && liveIndices.length === 0}
        error={liveIndices.length === 0 ? indicesQuery.error : null}
        onRetry={() => void indicesQuery.refetch()}
        skeleton={<SkeletonMetrics cols={5} />}
      >
        <section className="panel-hero overflow-hidden">
          <div className="grid grid-cols-2 gap-px bg-line @[580px]/main:grid-cols-3 @[960px]/main:grid-cols-5">
            {liveIndices.map((idx) => {
              const cls = trendClass(idx.pct_chg);
              return (
                <button
                  key={idx.symbol}
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(idx.symbol)}`)}
                  className="flex flex-col justify-between bg-panel px-3 py-2.5 text-left transition-colors hover:bg-raised"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-sm font-medium text-fg-strong">
                      {idx.name}
                    </span>
                    <span className="num text-2xs text-faint">{idx.symbol}</span>
                  </div>
                  <div className="mt-1.5 flex items-baseline justify-between gap-2">
                    <TickCell
                      value={idx.price}
                      className={`num text-lg font-semibold leading-none ${cls}`}
                    >
                      {formatPrice(idx.price)}
                    </TickCell>
                    <span className={`num text-sm font-medium ${cls}`}>
                      {formatPct(idx.pct_chg)}
                    </span>
                  </div>
                  <IndexSparkline
                    points={idx.sparkline}
                    prevClose={idx.prev_close}
                    isUp={idx.pct_chg >= 0}
                  />
                  <div className="mt-1 flex items-center justify-between text-2xs text-faint">
                    <span className="num">{formatSigned(idx.change)}</span>
                    <span className="num">额 {formatAmount(idx.amount)}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      </DataState>

      {/* 工作台视图分页条：减少首屏长滚动，同时保留一键全展开 */}
      <div className="flex min-h-[32px] flex-wrap items-center justify-between gap-2">
        <Segmented<"watch" | "portfolio" | "all">
          ariaLabel="首页内容切换"
          value={lowerDeckTab}
          onChange={setLowerDeckTab}
          options={[
            { value: "watch", label: `自选股与涨跌分布 (${watchlist.length})` },
            {
              value: "portfolio",
              label: portfolio
                ? `模拟持仓 (${portfolio.positions.length} · ${formatSigned(portfolio.total_unrealized_pnl)})`
                : "模拟持仓",
            },
            { value: "all", label: "全部显示" },
          ]}
        />
        {portfolio && lowerDeckTab === "watch" && portfolio.positions.length > 0 && (
          <button
            type="button"
            onClick={() => setLowerDeckTab("portfolio")}
            className="inline-flex items-center gap-2 rounded-[3px] border border-line bg-panel px-2.5 py-1 text-xs text-muted transition-colors hover:border-line-hover hover:text-fg-strong"
          >
            <span>持仓暴露</span>
            <strong
              className={`num ${
                portfolio.total_exposure_pct > portfolio.regime_cap_pct + 5
                  ? "text-danger"
                  : "text-fg-strong"
              }`}
            >
              {portfolio.total_exposure_pct.toFixed(1)}%
            </strong>
            <span className="text-line-strong">·</span>
            <span className={`num font-medium ${trendClass(portfolio.total_unrealized_pnl)}`}>
              浮盈 {formatSigned(portfolio.total_unrealized_pnl)}
            </span>
          </button>
        )}
      </div>

      {/* 自选表格 + 全市场 5300+ 11档分布与黄白线剪刀差 */}
      {lowerDeckTab !== "portfolio" && (
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <section className="@container panel xl:col-span-8">
          <div className="panel-head flex-wrap gap-2 py-1.5">
            <span className="panel-title">自选观察</span>
            <div className="flex flex-wrap items-center gap-1.5">
              <WatchlistAddForm groupName="核心观察" />
              <Button
                size="sm"
                variant={showWatchImport ? "primary" : "default"}
                onClick={() => setShowWatchImport((v) => !v)}
                title="批量导入通达信 .ebk / 同花顺文本 / 自由粘贴代码"
              >
                <Upload className="h-3 w-3" />
                导入
              </Button>
              <a
                href={api.getWatchlistExportUrl("ebk")}
                download="alphapulse_watchlist.ebk"
                className="inline-flex h-7 items-center gap-1 rounded-[3px] border border-line bg-surface px-2 text-xs text-fg transition-colors hover:border-accent hover:text-fg-strong"
                title="导出当前自选为通达信 .ebk 板块文件"
              >
                <Download className="h-3 w-3" />
                .ebk
              </a>
              <a
                href={api.getWatchlistExportUrl("csv")}
                download="alphapulse_watchlist.csv"
                className="inline-flex h-7 items-center gap-1 rounded-[3px] border border-line bg-surface px-2 text-xs text-muted transition-colors hover:border-accent hover:text-fg-strong"
                title="导出当前自选为带预警价的 CSV 表格"
              >
                .csv
              </a>
            </div>
          </div>

          {showWatchImport && (
            <div className="space-y-2 border-b border-line bg-canvas px-3 py-2.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-fg-strong">
                  批量导入自选（支持通达信 .ebk / 同花顺文本 / CSV / 自由粘贴 6 位代码）
                </span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <input
                    ref={watchFileRef}
                    type="file"
                    accept=".ebk,.txt,.csv,.tsv"
                    className="hidden"
                    onChange={(e) => void handleWatchFileChange(e)}
                  />
                  <Button
                    size="sm"
                    variant="primary"
                    loading={importingWatch}
                    onClick={() => watchFileRef.current?.click()}
                  >
                    <Upload className="h-3 w-3" />
                    选择 .ebk / .txt
                  </Button>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  controlSize="sm"
                  mono
                  value={watchImportText}
                  onChange={(e) => setWatchImportText(e.target.value)}
                  placeholder="或直接粘贴多个代码，如 600519 300750 1688981 0000001..."
                  className="min-w-[220px] flex-1"
                />
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!watchImportText.trim()}
                  loading={importingWatch}
                  onClick={() => void handleBatchImportWatchlist({ raw_text: watchImportText })}
                >
                  解析并导入
                </Button>
              </div>
            </div>
          )}

          {watchlistQuery.isLoading && liveWatchlist.length === 0 ? (
            <SkeletonTable rows={6} cols={6} />
          ) : (
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="涨跌幅"
                      field="pct_chg"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="换手率"
                      field="turnover"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                      className="hidden @[580px]:table-cell"
                    />
                    <SortableTh
                      label="总市值(亿)"
                      field="total_mv"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                      className="hidden @[680px]:table-cell"
                    />
                    <th className="w-24 text-right">快捷操作</th>
                  </tr>
                </thead>
                <tbody>
                  {sortedRows.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-faint">
                        当前分组暂无自选标的，可在右上角输入代码添加或按 <Kbd>Ctrl+K</Kbd> 检索全市场标的。
                      </td>
                    </tr>
                  ) : (
                    sortedRows.map((row) => {
                      const q = row.quote;
                      const digits = priceDigitsOf(row.symbol);
                      const cls = trendClass(q?.pct_chg);
                      const hasAlert = row.alert_above != null || row.alert_below != null;
                      return (
                        <tr
                          key={row.id}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(row.symbol)}`)
                          )}
                          className="group cursor-pointer"
                        >
                          <td className="whitespace-nowrap">
                            <div className="flex items-center gap-2">
                              <span className="font-medium text-fg-strong">{row.name}</span>
                              <span className="num text-xs text-faint">{row.symbol}</span>
                              {hasAlert && (
                                <span
                                  className="inline-flex items-center gap-0.5 text-2xs text-accent"
                                  title={`盘中价格预警：上破 ${row.alert_above ?? "—"} / 下穿 ${row.alert_below ?? "—"}`}
                                >
                                  <Bell className="h-3 w-3" />
                                </span>
                              )}
                            </div>
                          </td>
                          <td className={`num text-right font-medium ${cls}`}>
                            <TickCell value={q?.price}>{formatPrice(q?.price, digits)}</TickCell>
                          </td>
                          <td className={`num text-right font-medium ${cls}`}>
                            {formatPct(q?.pct_chg)}
                          </td>
                          <td className="num text-right text-fg">
                            <MicroBar value={q?.amount} max={maxAmount} tone="accent">
                              {formatAmount(q?.amount)}
                            </MicroBar>
                          </td>
                          <td className="num hidden text-right text-muted @[580px]:table-cell">
                            {q?.turnover_rate ? `${q.turnover_rate.toFixed(2)}%` : "—"}
                          </td>
                          <td className="num hidden text-right text-muted @[680px]:table-cell">
                            {formatMarketCapYi(q?.total_mv)}
                          </td>
                          <td
                            className="whitespace-nowrap text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="inline-flex items-center justify-end gap-1.5">
                              <QuickSymActions symbol={row.symbol} alwaysVisible />
                              <button
                                type="button"
                                onClick={() => handleDeleteWatchlist(row)}
                                aria-label={`将 ${row.name} 移出自选`}
                                className="p-1 text-faint opacity-60 transition-opacity hover:text-danger group-hover:opacity-100"
                                title="移出自选（5秒内可撤销）"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* 全市场 5300+ 11档涨跌分布与黄白线剪刀差 */}
        <section className="panel xl:col-span-4">
          <div className="panel-head">
            <span className="panel-title">市场赚钱效应结构</span>
            <Segmented
              size="sm"
              ariaLabel="分布对比视图"
              value={distTab}
              onChange={setDistTab}
              options={[
                { value: "full", label: "全市场分布" },
                { value: "indices", label: "宽基对比" },
              ]}
            />
          </div>

          {distTab === "full" && breadthDist && breadthDist.sample_count > 0 ? (
            <div className="space-y-3 p-3.5">
              <div className="grid grid-cols-3 gap-2 border-b border-line pb-2.5 text-xs">
                <div>
                  <div className="text-faint">全市场中位数</div>
                  <div
                    className={`num mt-0.5 text-lg font-semibold ${trendClass(
                      breadthDist.median_pct
                    )}`}
                  >
                    {formatPct(breadthDist.median_pct)}
                  </div>
                </div>
                <div>
                  <div className="inline-flex items-center gap-1 text-faint">
                    <span>黄白线剪刀差</span>
                    <Tooltip
                      content={`全市场等权涨跌幅（黄线 ${formatPct(
                        breadthDist.yellow_white_scissors.yellow_line_pct
                      )}）减去上证加权指数涨跌幅（白线 ${formatPct(
                        breadthDist.yellow_white_scissors.white_line_pct
                      )}）。正值代表中小盘题材跑赢权重，赚钱效应扩散；负值代表权重护盘、个股失血。`}
                    />
                  </div>
                  <div
                    className={`num mt-0.5 text-lg font-semibold ${trendClass(
                      breadthDist.yellow_white_scissors.scissors_diff
                    )}`}
                  >
                    {formatPct(breadthDist.yellow_white_scissors.scissors_diff)}
                  </div>
                </div>
                <div>
                  <div className="inline-flex items-center gap-1 text-faint">
                    <span>前5%拥挤度</span>
                    <Tooltip
                      align="right"
                      content="成交额排名前 5% 的个股占全市场总成交额比重。超过 45% 往往意味着资金高度抱团少数核心票，需警惕拥挤瓦解与流动性虹吸。"
                    />
                  </div>
                  <div className="num mt-0.5 text-lg font-semibold text-fg-strong">
                    {breadthDist.crowding.top5_pct_turnover_share.toFixed(1)}%
                  </div>
                </div>
              </div>

              {/* 红平绿总览条 */}
              <div className="space-y-1 text-xs">
                <div className="flex items-center justify-between">
                  <span className="num up">上涨 {breadthDist.up_count}</span>
                  <span className="num text-muted">平盘 {breadthDist.flat_count}</span>
                  <span className="num down">下跌 {breadthDist.down_count}</span>
                </div>
                <div className="flex h-1.5 w-full overflow-hidden rounded-[2px] bg-raised">
                  <div
                    style={{
                      width: `${(breadthDist.up_count / breadthDist.sample_count) * 100}%`,
                      background: "var(--color-up)",
                    }}
                  />
                  <div
                    style={{
                      width: `${(breadthDist.flat_count / breadthDist.sample_count) * 100}%`,
                      background: "var(--color-faint)",
                    }}
                  />
                  <div
                    style={{
                      width: `${(breadthDist.down_count / breadthDist.sample_count) * 100}%`,
                      background: "var(--color-down)",
                    }}
                  />
                </div>
              </div>

              {/* 11 档涨跌分布直方条 */}
              <div className="space-y-1">
                {breadthDist.buckets.map((b) => {
                  const isUp =
                    b.label === "涨停" ||
                    b.label === ">7%" ||
                    b.label === "5~7%" ||
                    b.label === "3~5%" ||
                    b.label === "0~3%";
                  const isFlat = b.label === "平盘";
                  const barColor = isFlat
                    ? "var(--color-flat)"
                    : isUp
                      ? "var(--color-up)"
                      : "var(--color-down)";
                  const widthPct = Math.max(1, (b.count / maxBucketCount) * 100);
                  return (
                    <div key={b.label} className="grid grid-cols-12 items-center gap-2 text-xs">
                      <span className="num col-span-3 text-muted">{b.label}</span>
                      <div className="col-span-7 h-3 rounded-[2px] bg-canvas">
                        <div
                          className="h-full rounded-[2px] opacity-55"
                          style={{ width: `${widthPct}%`, background: barColor }}
                        />
                      </div>
                      <span
                        className={`num col-span-2 text-right ${
                          isFlat ? "text-muted" : isUp ? "up" : "down"
                        }`}
                      >
                        {b.count}
                      </span>
                    </div>
                  );
                })}
              </div>

              <div className="border-t border-line pt-2 text-xs text-muted">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    涨停 <strong className="num up">{breadthDist.limit_up_count}</strong>
                    {breadthDist.exclude_st && (breadthDist.st_limit_up_count ?? 0) > 0 && (
                      <span className="text-2xs text-faint">
                        {" "}
                        (不含ST · ST涨停 {breadthDist.st_limit_up_count})
                      </span>
                    )}{" "}
                    · 炸板 <strong className="num text-accent">{breadthDist.broken_board_count}</strong> ·
                    跌停 <strong className="num down">{breadthDist.limit_down_count}</strong> · 大面{" "}
                    <strong className="num text-warn">{breadthDist.big_drawdown_count}</strong>
                  </span>
                  <label className="inline-flex cursor-pointer items-center gap-1 text-2xs text-faint hover:text-fg">
                    <input
                      type="checkbox"
                      checked={excludeStBreadth}
                      onChange={(e) => setExcludeStBreadth(e.target.checked)}
                      className="h-3 w-3 accent-accent"
                    />
                    剔除ST
                  </label>
                </div>
                <div className="mt-1 text-faint">
                  {breadthDist.yellow_white_scissors.structure_label}
                </div>
              </div>
            </div>
          ) : distTab === "full" ? (
            <div className="p-4 text-center text-xs text-faint">
              {breadthQuery.isLoading ? (
                <div className="py-12">正在聚合全市场 5300+ 涨跌分布…</div>
              ) : breadthQuery.isError ? (
                <div className="space-y-2 py-10">
                  <div className="text-muted">全市场涨跌分布暂不可用</div>
                  <Button size="sm" onClick={() => void breadthQuery.refetch()}>
                    重新获取
                  </Button>
                </div>
              ) : (
                <div className="py-12">后台正在自动同步全市场行情，稍候将自动更新，或切换至「宽基对比」。</div>
              )}
            </div>
          ) : (
            <div className="p-3">
              <IndexOverviewChart indices={liveIndices} />
            </div>
          )}
        </section>
      </div>
      )}

      {/* 本地隐私优先模拟持仓与组合暴露风控账本 */}
      {lowerDeckTab !== "watch" && portfolio && (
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
                  (情绪建议上限 {portfolio.regime_cap_pct.toFixed(0)}%)
                </span>
                <Tooltip content="根据当日短线情绪温度自动动态校准建议最高总仓位上限；超配超过 5% 将触发风控红灯提醒。" />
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
          </div>

          {portfolio.discipline_warnings.length > 0 && (
            <div className="space-y-1 border-b border-line bg-canvas px-3.5 py-2 text-xs">
              {portfolio.discipline_warnings.map((w, idx) => (
                <div key={idx} className="flex items-center gap-1.5 text-warn">
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-danger" aria-hidden="true" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {/* ADVICE-04：隐性赛道共振集中度穿透与单日压力测试 */}
          {portfolio.concentration_report && portfolio.position_count > 0 && (
            <div className="space-y-1.5 border-b border-line bg-canvas/50 px-3.5 py-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-fg-strong">隐性风格暴露穿透</span>
                  {portfolio.concentration_report.style_breakdown.map((sb) => (
                    <span
                      key={sb.style}
                      className={`tag num text-2xs ${
                        sb.share_of_invested_pct >= 65
                          ? "border-[var(--color-warn)] text-warn"
                          : ""
                      }`}
                      title={`包含标的：${sb.members.join("、")}`}
                    >
                      {sb.style} {sb.share_of_invested_pct.toFixed(0)}% (占总资 {sb.weight_pct.toFixed(1)}%)
                    </span>
                  ))}
                </div>
                <span className="num text-2xs text-muted">
                  极端压力单日波动估算{" "}
                  <strong
                    className={
                      portfolio.concentration_report.stress_test_daily_swing_pct >= 4.0
                        ? "text-danger"
                        : "text-accent"
                    }
                  >
                    ±{portfolio.concentration_report.stress_test_daily_swing_pct.toFixed(1)}%
                  </strong>
                </span>
              </div>
              {portfolio.concentration_report.warning && (
                <div
                  className={`flex items-start gap-1.5 text-2xs font-medium ${
                    portfolio.concentration_report.risk_level === "red"
                      ? "text-danger"
                      : "text-warn"
                  }`}
                >
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{portfolio.concentration_report.warning}</span>
                </div>
              )}
            </div>
          )}

          {/* P1-1：组合真·风控 2.0（Portfolio Heat / 渐进式仓位暴露 / DuckDB 60日相关性热力矩阵） */}
          {portfolio.quant_risk && (
            <div className="space-y-2 border-b border-line bg-canvas/40 px-3.5 py-2.5 text-xs">
              <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
                <div className="rounded-[3px] border border-line bg-panel px-2.5 py-1.5">
                  <div className="text-2xs text-faint">总在险风险 (Portfolio Heat)</div>
                  <div
                    className={`num mt-0.5 text-sm font-semibold ${
                      portfolio.quant_risk.heat_level === "red"
                        ? "text-danger"
                        : portfolio.quant_risk.heat_level === "yellow"
                          ? "text-warn"
                          : "text-ok"
                    }`}
                  >
                    {portfolio.quant_risk.portfolio_heat_pct.toFixed(2)}%
                    <span className="ml-1.5 text-2xs font-normal text-muted">
                      (¥{Math.round(portfolio.quant_risk.total_risk_yuan).toLocaleString("zh-CN")})
                    </span>
                  </div>
                  <div className="text-2xs text-faint">
                    {portfolio.quant_risk.stop_missing_count > 0
                      ? `${portfolio.quant_risk.stop_missing_count} 只未设止损(按7%计提)`
                      : "全持仓已设硬止损 · 红线 6%"}
                  </div>
                </div>
                <div className="rounded-[3px] border border-line bg-panel px-2.5 py-1.5">
                  <div className="text-2xs text-faint">渐进式暴露建议</div>
                  <div
                    className={`mt-0.5 text-xs font-semibold ${
                      portfolio.quant_risk.progressive_exposure.tone === "danger"
                        ? "text-danger"
                        : portfolio.quant_risk.progressive_exposure.tone === "warn"
                          ? "text-warn"
                          : portfolio.quant_risk.progressive_exposure.tone === "ok"
                            ? "text-ok"
                            : "text-accent"
                    }`}
                  >
                    {portfolio.quant_risk.progressive_exposure.stage_label}
                  </div>
                  <div className="num text-2xs text-muted">
                    建议上限 {portfolio.quant_risk.progressive_exposure.recommended_max_exposure_pct}% · 可扩{" "}
                    +{portfolio.quant_risk.progressive_exposure.incremental_budget_pct}%
                  </div>
                </div>
                <div className="rounded-[3px] border border-line bg-panel px-2.5 py-1.5">
                  <div className="text-2xs text-faint">95% 历史单日 VaR</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {portfolio.quant_risk.var_95_pct != null
                      ? `-${portfolio.quant_risk.var_95_pct.toFixed(2)}%`
                      : "—"}
                  </div>
                  <div className="num text-2xs text-faint">
                    日波 {portfolio.quant_risk.daily_vol_pct != null ? `${portfolio.quant_risk.daily_vol_pct.toFixed(2)}%` : "待补日线"}
                  </div>
                </div>
                <div className="rounded-[3px] border border-line bg-panel px-2.5 py-1.5">
                  <div className="text-2xs text-faint">组合 Realized Beta</div>
                  <div className="num mt-0.5 text-sm font-semibold text-accent">
                    {portfolio.quant_risk.portfolio_beta != null
                      ? portfolio.quant_risk.portfolio_beta.toFixed(2)
                      : "—"}
                  </div>
                  <div className="text-2xs text-faint">
                    相对沪深300（{portfolio.quant_risk.window_days}日实算）
                  </div>
                </div>
              </div>

              <div className="text-2xs text-muted">
                {portfolio.quant_risk.progressive_exposure.guidance}
              </div>

              {portfolio.quant_risk.correlation_matrix.symbols.length >= 2 && (
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
                    <span className="font-medium text-fg-strong">
                      持仓近 60 日真实收益率相关性矩阵（DuckDB）
                    </span>
                    {portfolio.quant_risk.high_corr_pairs.length > 0 && (
                      <span className="text-warn">
                        高相关共振对：
                        {portfolio.quant_risk.high_corr_pairs
                          .slice(0, 3)
                          .map((p) => `${p.name_a}↔${p.name_b}(${p.corr.toFixed(2)})`)
                          .join("、")}
                      </span>
                    )}
                  </div>
                  <div className="overflow-x-auto">
                    <table className="num w-full border-collapse text-center text-2xs">
                      <thead>
                        <tr className="border-b border-line text-faint">
                          <th className="py-1 pr-2 text-left font-normal">标的</th>
                          {portfolio.quant_risk.correlation_matrix.names.map((nm, idx) => (
                            <th
                              key={`corr-h-${portfolio.quant_risk!.correlation_matrix.symbols[idx]}`}
                              className="px-1.5 py-1 font-normal"
                            >
                              {nm.slice(0, 4)}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {portfolio.quant_risk.correlation_matrix.matrix.map((row, ri) => (
                          <tr
                            key={`corr-r-${portfolio.quant_risk!.correlation_matrix.symbols[ri]}`}
                            className="border-b border-line/50"
                          >
                            <td className="py-1 pr-2 text-left font-medium text-fg">
                              {portfolio.quant_risk!.correlation_matrix.names[ri].slice(0, 5)}
                            </td>
                            {row.map((val, ci) => {
                              const cellCls =
                                ri === ci
                                  ? "bg-raised/60 text-faint"
                                  : val != null && val >= 0.72
                                    ? "bg-danger/15 font-semibold text-danger"
                                    : val != null && val >= 0.45
                                      ? "bg-warn/10 text-warn"
                                      : val != null && val <= -0.1
                                        ? "bg-ok/10 text-ok"
                                        : "text-muted";
                              return (
                                <td key={`c-${ri}-${ci}`} className={`px-1.5 py-1 ${cellCls}`}>
                                  {val != null ? val.toFixed(2) : "—"}
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* P2：组合全球宏观因子敞口与 4 大极端情景压力测试 */}
              {portfolio.quant_risk.macro_stress_test &&
                portfolio.quant_risk.macro_stress_test.available && (
                  <div className="space-y-2 rounded-[2px] border border-line bg-panel px-2.5 py-2">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-2xs">
                      <span className="font-semibold text-fg-strong">
                        组合全球宏观因子敞口 & 极端情景压力测试（120D 跨市场回归）
                      </span>
                      {portfolio.quant_risk.macro_stress_test.dominant_bet && (
                        <span className="text-muted">
                          {portfolio.quant_risk.macro_stress_test.dominant_bet}
                        </span>
                      )}
                    </div>
                    {portfolio.quant_risk.macro_stress_test.stress_scenarios.length > 0 && (
                      <div className="grid grid-cols-2 gap-1.5 lg:grid-cols-4">
                        {portfolio.quant_risk.macro_stress_test.stress_scenarios.map((sc) => (
                          <div
                            key={sc.scenario_id}
                            className={`rounded-[2px] border bg-canvas px-2 py-1.5 text-2xs ${
                              sc.severity === "danger"
                                ? "border-warn/60"
                                : "border-line/80"
                            }`}
                            title={sc.description}
                          >
                            <div className="truncate text-muted">{sc.name}</div>
                            <div className={`num mt-0.5 text-xs font-semibold ${trendClass(sc.est_pnl_pct)}`}>
                              {sc.est_pnl_pct > 0 ? "+" : ""}
                              {sc.est_pnl_pct.toFixed(2)}%
                              <span className="ml-1 font-normal text-faint">
                                ({sc.est_pnl_yuan >= 0 ? "+" : ""}
                                ¥{Math.round(sc.est_pnl_yuan).toLocaleString("zh-CN")})
                              </span>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                    {portfolio.quant_risk.macro_stress_test.factor_exposures.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 text-2xs">
                        {portfolio.quant_risk.macro_stress_test.factor_exposures.map((fx) => (
                          <span
                            key={fx.series_id}
                            className="num rounded-[2px] border border-line bg-canvas px-1.5 py-0.5 text-muted"
                          >
                            {fx.label} r={fx.corr >= 0 ? "+" : ""}
                            {fx.corr.toFixed(2)} ({fx.unit_label}→
                            <strong className={trendClass(fx.impact_pct_per_unit)}>
                              {fx.impact_pct_per_unit > 0 ? "+" : ""}
                              {fx.impact_pct_per_unit.toFixed(2)}%
                            </strong>
                            )
                          </span>
                        ))}
                      </div>
                    )}
                    {portfolio.quant_risk.macro_stress_test.hedge_suggestions[0] && (
                      <div className="text-2xs text-accent">
                        对冲建议：{portfolio.quant_risk.macro_stress_test.hedge_suggestions[0]}
                      </div>
                    )}
                  </div>
                )}
            </div>
          )}

          {/* ADVICE-02：四维卖点与移动保本/ATR追踪止盈教练提醒卡片 */}
          {portfolio.exit_coach &&
            portfolio.exit_coach.some((ec) => ec.alerts.length > 0) && (
              <div className="space-y-1.5 border-b border-line bg-panel px-3.5 py-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-fg-strong">
                    四维卖点与移动保本止盈教练（Exit Coach）
                  </span>
                  <span className="text-2xs text-faint">
                    +7% 激活保本微利锁 · +15% 激活 2×ATR 追踪止盈
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-2 @[760px]/main:grid-cols-2">
                  {portfolio.exit_coach
                    .filter((ec) => ec.alerts.length > 0)
                    .map((ec) => {
                      const topAlert = ec.alerts[0];
                      const toneCls =
                        topAlert.priority === "P0"
                          ? "border-[var(--color-danger)]"
                          : topAlert.priority === "P1"
                            ? "border-[var(--color-warn)]"
                            : "border-accent";
                      return (
                        <button
                          key={ec.symbol}
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(ec.symbol)}`)}
                          className={`rounded-[4px] border border-l-2 bg-canvas/70 px-3 py-2 text-left transition-colors hover:bg-raised ${toneCls}`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={`tag text-2xs font-semibold ${
                                  topAlert.priority === "P0"
                                    ? "border-[var(--color-danger)] text-danger"
                                    : topAlert.priority === "P1"
                                      ? "border-[var(--color-warn)] text-warn"
                                      : "border-accent text-accent"
                                }`}
                              >
                                {topAlert.priority} · {topAlert.label}
                              </span>
                              <span className="font-semibold text-fg-strong">{ec.name}</span>
                            </div>
                            <span className={`num text-2xs font-medium ${trendClass(ec.pnl_pct)}`}>
                              浮盈 {formatPct(ec.pnl_pct)}
                              {ec.recommended_stop != null && (
                                <span className="ml-1.5 text-accent">
                                  保护线 ¥{ec.recommended_stop.toFixed(priceDigitsOf(ec.symbol))}
                                </span>
                              )}
                            </span>
                          </div>
                          <div className="mt-1 text-2xs leading-relaxed text-muted">
                            {topAlert.detail}
                          </div>
                        </button>
                      );
                    })}
                </div>
              </div>
            )}

          <div className="border-b border-line px-3.5 py-2">
            <form
              onSubmit={(e) => void handleSavePosition(e)}
              className="flex flex-wrap items-start gap-2 text-sm"
            >
              <div>
                <Input
                  controlSize="sm"
                  mono
                  invalid={Boolean(posTouched && posValidation.errors.symbol)}
                  value={posSymbol}
                  onChange={(e) => setPosSymbol(e.target.value)}
                  onBlur={() => {
                    if (posSymbol) setPosTouched(true);
                  }}
                  placeholder="代码 如 600519"
                  aria-label="持仓证券代码"
                  className="w-32"
                />
                {posTouched && posValidation.errors.symbol && (
                  <div className="field-error max-w-36">{posValidation.errors.symbol}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={100}
                  min={1}
                  invalid={Boolean(posTouched && posValidation.errors.shares)}
                  value={posShares}
                  onChange={setPosShares}
                  placeholder="持仓股数"
                  aria-label="持仓股数"
                  className="w-24"
                />
                {posTouched && posValidation.errors.shares && (
                  <div className="field-error">{posValidation.errors.shares}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={0.1}
                  min={0.01}
                  invalid={Boolean(posTouched && posValidation.errors.cost)}
                  value={posCost}
                  onChange={setPosCost}
                  placeholder="成本均价"
                  aria-label="成本均价"
                  className="w-24"
                />
                {posTouched && posValidation.errors.cost && (
                  <div className="field-error">{posValidation.errors.cost}</div>
                )}
              </div>

              <div>
                <NumberInput
                  controlSize="sm"
                  step={0.1}
                  min={0.01}
                  invalid={Boolean(posTouched && posValidation.errors.stop)}
                  value={posStop}
                  onChange={setPosStop}
                  placeholder="硬止损价(选填)"
                  aria-label="硬止损价"
                  className="w-28"
                />
                {posTouched && posValidation.errors.stop && (
                  <div className="field-error">{posValidation.errors.stop}</div>
                )}
              </div>

              <Button
                type="submit"
                size="sm"
                variant="primary"
                loading={savingPos}
                disabled={posTouched && posValidation.hasError}
              >
                {!savingPos && <Plus className="h-3 w-3" />}
                录入/更新持仓
              </Button>

              {posSymbol && posShares && posValidation.warnings.length > 0 && (
                <span className="self-center text-xs text-warn">
                  提示：{posValidation.warnings[0]}
                </span>
              )}

              <span className="ml-auto self-center text-xs text-faint">
                {portfolio.compliance_note}
              </span>
            </form>
          </div>

          {portfolio.positions.length > 0 && (
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>持仓标的</th>
                    <th>所属方向</th>
                    <th className="text-right">股数</th>
                    <th className="text-right">成本 / 现价</th>
                    <th className="text-right">浮动盈亏</th>
                    <th className="text-right">仓位占比</th>
                    <th className="text-right">预设止损位</th>
                    <th className="w-16 text-right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {portfolio.positions.map((pos) => {
                    const liveQ = ws.quotes[pos.symbol];
                    const livePx = liveQ?.price ?? pos.market_price;
                    const pnl = (livePx - pos.avg_cost) * pos.shares;
                    const pnlPct =
                      pos.avg_cost > 0 ? ((livePx - pos.avg_cost) / pos.avg_cost) * 100 : 0;
                    const pnlCls = trendClass(pnl);
                    const digits = priceDigitsOf(pos.symbol);

                    return (
                      <tr
                        key={pos.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(pos.symbol)}`)
                        )}
                        className="group cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <span className="font-medium text-fg-strong">{pos.name}</span>
                          <span className="num ml-1.5 text-xs text-faint">{pos.symbol}</span>
                        </td>
                        <td>
                          <span className="tag">{pos.theme}</span>
                        </td>
                        <td className="num text-right">{pos.shares}</td>
                        <td className="num text-right">
                          <span className="text-muted">{pos.avg_cost.toFixed(digits)}</span>
                          <span className="mx-1 text-faint">/</span>
                          <TickCell
                            value={livePx}
                            className={trendClass(liveQ?.pct_chg ?? pos.today_pct_chg)}
                          >
                            {livePx.toFixed(digits)}
                          </TickCell>
                        </td>
                        <td className={`num text-right font-medium ${pnlCls}`}>
                          {formatSigned(pnl)} ({formatPct(pnlPct)})
                        </td>
                        <td className="num text-right text-fg">{pos.weight_pct.toFixed(1)}%</td>
                        <td className="num text-right">
                          {(() => {
                            const ec = portfolio.exit_coach?.find((x) => x.symbol === pos.symbol);
                            const effStop = ec?.recommended_stop ?? pos.stop_loss;
                            const isDynamic = ec && ec.stop_mode !== "initial";
                            if (!effStop) return "—";
                            const effBreached = livePx > 0 && livePx <= effStop;
                            return (
                              <span
                                className={
                                  effBreached
                                    ? "font-semibold text-danger"
                                    : isDynamic
                                      ? "font-medium text-accent"
                                      : "text-muted"
                                }
                                title={ec?.stop_mode_label || "预设止损位"}
                              >
                                {effStop.toFixed(digits)}
                                {effBreached
                                  ? " (破位触发)"
                                  : isDynamic
                                    ? ec.stop_mode === "trailing_atr"
                                      ? " (ATR追踪)"
                                      : " (保本锁)"
                                    : ""}
                              </span>
                            );
                          })()}
                        </td>
                        <td className="text-right" onClick={(e) => e.stopPropagation()}>
                          <button
                            type="button"
                            onClick={() => handleDeletePosition(pos.symbol, pos.name)}
                            aria-label={`移除模拟持仓 ${pos.name}`}
                            className="p-1 text-faint opacity-65 transition-opacity hover:text-danger group-hover:opacity-100"
                            title="移除该笔模拟持仓（5秒内可撤销）"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
