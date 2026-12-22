/**
 * 个股技术分析、多周期共振、五档盘口、巨潮公告排雷与以损定仓工作台（TechnicalPage · v2.0）：
 * - 接入全局单连接 WebSocket 实时行情（useQuote + TickCell 跳动闪烁）并动态更新窗口标题；
 * - 切换标的时隔离交易表单及请求，只有同一标的和复权口径可暂留上一帧 K 线；
 * - 顶部三栏精简合并为双行紧凑工具头，K 线主图首屏上移约 80px；
 * - 风险徽章与盈亏比全面切换为系统语义色（ok / warn / danger），消除与行情涨跌色混淆；
 * - 预警价与以损定仓接入表单级输入校验与全局 Toast 反馈。
 */

import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  Bot,
  Calculator,
  CheckCircle2,
  Columns2,
  Compass,
  ExternalLink,
  Flame,
  Layers,
  PanelRightClose,
  PanelRightOpen,
  PlayCircle,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Star,
} from "lucide-react";
import { StockDiagnosisDrawer } from "../components/ai/StockDiagnosisDrawer";
import {
  CandlestickWorkspace,
  type MainOverlayMode,
  type SubIndicatorMode,
} from "../components/charts/CandlestickWorkspace";
import { ChipProfileChart } from "../components/charts/ChipProfileChart";
import { ThemeLeaderModal } from "../components/modals/ThemeLeaderModal";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { HistoryRhymesCard } from "../components/widgets/HistoryRhymesCard";
import { PreTradeChecklistCard } from "../components/widgets/PreTradeChecklistCard";
import { StockDerivativesPanel } from "../components/widgets/StockDerivativesPanel";
import { StockHologramPanel } from "../components/widgets/StockHologramPanel";
import {
  Button,
  DataState,
  FreshnessBadge,
  Kv,
  NumberInput,
  Segmented,
  TickCell,
} from "../components/ui/primitives";
import { preferSocketQuote, useMarketConnection, useQuote } from "../hooks/useMarketSocket";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";

const BarReplayTrainer = lazy(() =>
  import("../components/widgets/BarReplayTrainer").then((m) => ({
    default: m.BarReplayTrainer,
  }))
);
import { sanitizeExternalUrl } from "../lib/env";
import {
  boardLabel,
  formatAmount,
  formatPct,
  formatPrice,
  formatSigned,
  priceDigitsOf,
  trendClass,
} from "../lib/format";
import { validatePriceAlertInput, validateSizerInput } from "../lib/validation";
import { useRecents } from "../stores/recents";
import { scheduleUndoable, toast } from "../stores/toast";
import type { KlinePeriod, PositionSizeResult } from "../types/market";

function useChartControls() {
  const [period, setPeriod] = useState<KlinePeriod>("day");
  const [adjust, setAdjust] = useState<"qfq" | "hfq" | "none">("qfq");
  const [overlay, setOverlay] = useState<MainOverlayMode>("ma");
  const [subChart, setSubChart] = useState<SubIndicatorMode>("macd");
  const [subChart2, setSubChart2] = useState<SubIndicatorMode | "none">("none");
  const [showChipFlame, setShowChipFlame] = useState(true);
  const [splitView, setSplitView] = useState(false);
  const [secondaryPeriod, setSecondaryPeriod] = useState<KlinePeriod>("60m");
  const [tapeTab, setTapeTab] = useState<"orderbook" | "ticks">("orderbook");
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [inspectorTab, setInspectorTab] = useState<"rhymes" | "ai">("rhymes");
  return {
    period, setPeriod, adjust, setAdjust, overlay, setOverlay, subChart, setSubChart,
    subChart2, setSubChart2, showChipFlame, setShowChipFlame, splitView, setSplitView,
    secondaryPeriod, setSecondaryPeriod, tapeTab, setTapeTab, inspectorOpen,
    setInspectorOpen, inspectorTab, setInspectorTab,
  };
}

export function TechnicalPage() {
  const { symbol = "600519.SH" } = useParams();
  const normalized = symbol.trim().toUpperCase();
  const controls = useChartControls();
  return <TechnicalWorkspace key={normalized} symbol={normalized} controls={controls} />;
}

function TechnicalWorkspace({ symbol, controls }: {
  symbol: string;
  controls: ReturnType<typeof useChartControls>;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const recordSecurity = useRecents((s) => s.recordSecurity);
  const {
    period, setPeriod, adjust, setAdjust, overlay, setOverlay, subChart, setSubChart,
    subChart2, setSubChart2, showChipFlame, setShowChipFlame, splitView, setSplitView,
    secondaryPeriod, setSecondaryPeriod, tapeTab, setTapeTab, inspectorOpen,
    setInspectorOpen, inspectorTab, setInspectorTab,
  } = controls;
  const [replayOpen, setReplayOpen] = useState(false);
  const [themeModalConcept, setThemeModalConcept] = useState("");
  const [adoptingPlan, setAdoptingPlan] = useState(false);
  const capitalEditedRef = useRef(false);
  const sizerEditedRef = useRef(false);
  const lastHydratedSymbolRef = useRef<string>("");

  const [alertAbove, setAlertAbove] = useState("");
  const [alertBelow, setAlertBelow] = useState("");

  // 以损定仓交互参数
  const [sizerCapital, setSizerCapital] = useState("500000");
  const [sizerRiskPct, setSizerRiskPct] = useState("1.5");
  const [sizerEntry, setSizerEntry] = useState("");
  const [sizerStop, setSizerStop] = useState("");
  const [sizerTarget, setSizerTarget] = useState("");
  const [debouncedChecklistParams, setDebouncedChecklistParams] = useState<{
    symbol?: string;
    entry?: number;
    stop?: number;
    target?: number;
  }>({});
  const [sizerError, setSizerError] = useState<string | null>(null);
  const [sizerBusy, setSizerBusy] = useState(false);
  const sizerRequest = useRef<AbortController | null>(null);
  const [sizerResult, setSizerResult] = useState<PositionSizeResult | null>(null);

  const resetSizerResult = useCallback(() => {
    sizerRequest.current?.abort();
    sizerRequest.current = null;
    setSizerBusy(false);
    setSizerResult(null);
    setSizerError(null);
  }, []);

  useEffect(() => () => sizerRequest.current?.abort(), []);

  const techRefresh = useRefreshPolicy("technical");

  const klineQuery = useQuery({
    queryKey: ["kline", symbol, period, adjust, 240],
    queryFn: ({ signal }) => api.getKline(symbol, adjust, 240, false, period, { signal }),
    placeholderData: (prior) => prior?.adjust === adjust ? prior : undefined,
    staleTime: period === "1m" ? 5_000 : 20_000,
    refetchInterval: techRefresh.intervalMs,
  });

  const secondaryKlineQuery = useQuery({
    queryKey: ["kline", symbol, secondaryPeriod, adjust, 180],
    queryFn: ({ signal }) => api.getKline(symbol, adjust, 180, false, secondaryPeriod, { signal }),
    enabled: splitView && secondaryPeriod !== period,
    placeholderData: (prior) => prior?.adjust === adjust ? prior : undefined,
    staleTime: secondaryPeriod === "1m" ? 5_000 : 25_000,
    refetchInterval: splitView && secondaryPeriod !== period ? techRefresh.intervalMs : false,
  });

  const fundQuery = useQuery({
    queryKey: ["fundamentals", symbol],
    queryFn: ({ signal }) => api.getFundamentals(symbol, { signal }),
    staleTime: 120_000,
    retry: 0,
  });

  const resonanceQuery = useQuery({
    queryKey: ["resonance", symbol],
    queryFn: ({ signal }) => api.getResonance(symbol, { signal }),
    staleTime: 25_000,
    retry: 0,
  });

  const ticksQuery = useQuery({
    queryKey: ["intraday-ticks", symbol],
    queryFn: ({ signal }) => api.getIntradayTicks(symbol, 50, { signal }),
    enabled: Boolean(symbol) && (tapeTab === "ticks" || period === "1m"),
    staleTime: 5_000,
    refetchInterval:
      (tapeTab === "ticks" || period === "1m") && techRefresh.intervalMs
        ? Math.min(8_000, techRefresh.intervalMs)
        : false,
    retry: 0,
  });

  const portfolioQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    staleTime: 60_000,
    retry: 0,
  });

  // 自动将本地真实账户总本金回填到以损定仓测算器，避免永远默认 50 万
  useEffect(() => {
    const cap = portfolioQuery.data?.total_capital;
    if (cap && cap > 0 && !capitalEditedRef.current) {
      resetSizerResult();
      setSizerCapital(String(Math.round(cap)));
    }
  }, [portfolioQuery.data?.total_capital, resetSizerResult]);

  const tradePlanQuery = useQuery({
    queryKey: ["stock-trade-plan", symbol],
    queryFn: ({ signal }) => api.getStockTradePlan(symbol, { signal }),
    staleTime: 30_000,
    retry: 0,
  });

  const watchlistQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    staleTime: 30_000,
  });

  const recentSecurities = useRecents((s) => s.securities);

  const matchesSymbol = (value?: string) =>
    value?.toUpperCase() === symbol ||
    (symbol.length === 6 && value?.toUpperCase().startsWith(`${symbol}.`));
  const data = matchesSymbol(klineQuery.data?.symbol) ? klineQuery.data : undefined;
  const isCurrentData = Boolean(data);
  const fundamentals = matchesSymbol(fundQuery.data?.symbol) ? fundQuery.data : undefined;
  // 同一标的切换周期时，保留的 K 线必须按响应自身的周期渲染。
  const effectivePeriod: KlinePeriod = data?.period ?? period;
  const secondaryData = matchesSymbol(secondaryKlineQuery.data?.symbol)
    ? secondaryKlineQuery.data
    : undefined;
  const effectiveSecondaryPeriod: KlinePeriod = secondaryData?.period ?? secondaryPeriod;
  const currentSymbol = data?.symbol ?? symbol;
  const canEditAlert = Boolean(data && !klineQuery.isPlaceholderData && watchlistQuery.isSuccess);

  const wsConn = useMarketConnection();
  const wsQuote = useQuote(currentSymbol);
  const q = preferSocketQuote(wsConn.warning ? undefined : wsQuote, data?.quote);
  const liveQuote = Boolean(q && q === wsQuote && wsConn.connected && wsConn.isLive && !wsConn.warning);

  const matchedWatch = watchlistQuery.data?.items.find((i) => i.symbol === currentSymbol);
  const matchedRecent = recentSecurities.find((r) => r.symbol === currentSymbol);
  const displayName =
    (isCurrentData ? data?.name : undefined) ||
    matchedWatch?.name ||
    matchedRecent?.name ||
    currentSymbol;
  const watchlistId = matchedWatch?.id ?? null;

  useEffect(() => {
    setAlertAbove(matchedWatch?.alert_above != null ? String(matchedWatch.alert_above) : "");
    setAlertBelow(matchedWatch?.alert_below != null ? String(matchedWatch.alert_below) : "");
  }, [currentSymbol, matchedWatch?.id, matchedWatch?.alert_above, matchedWatch?.alert_below]);

  // 400ms 防抖再触发买前 6 项体检接口，绑定标的符号杜绝切股瞬间串用旧股价格
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const eNum = Number(sizerEntry);
      const sNum = Number(sizerStop);
      const tNum = Number(sizerTarget);
      setDebouncedChecklistParams({
        symbol: currentSymbol,
        entry: Number.isFinite(eNum) && eNum > 0 ? eNum : undefined,
        stop: Number.isFinite(sNum) && sNum > 0 ? sNum : undefined,
        target: Number.isFinite(tNum) && tNum > 0 ? tNum : undefined,
      });
    }, 400);
    return () => window.clearTimeout(timer);
  }, [currentSymbol, sizerEntry, sizerStop, sizerTarget]);

  // 新标的首次加载完成后：记录最近访问、回填以损定仓默认参数，15s 轮询不重复覆写
  useEffect(() => {
    if (!data || klineQuery.isPlaceholderData) return;
    if (lastHydratedSymbolRef.current === data.symbol) return;
    lastHydratedSymbolRef.current = data.symbol;
    recordSecurity({ symbol: data.symbol, name: data.name, board: data.board });
    if (sizerEditedRef.current) return;

    const px =
      data.quote?.price || (data.bars.length > 0 ? data.bars[data.bars.length - 1].close : 0);
    if (px > 0) {
      const digits = priceDigitsOf(data.symbol, data.board);
      const matchedPlan =
        tradePlanQuery.data && tradePlanQuery.data.symbol === data.symbol
          ? tradePlanQuery.data
          : null;
      const atrArr = data.indicators.atr14 || [];
      const lastAtr = atrArr.length > 0 ? atrArr[atrArr.length - 1] : null;
      const autoStop =
        matchedPlan && matchedPlan.stop_loss_price > 0
          ? matchedPlan.stop_loss_price
          : lastAtr && lastAtr > 0
            ? Math.max(0.01, px - 2 * lastAtr)
            : px * 0.94;
      const autoTarget =
        matchedPlan && matchedPlan.target_price_1 > 0
          ? matchedPlan.target_price_1
          : data.levels?.resistance_60d && data.levels.resistance_60d > px * 1.03
            ? data.levels.resistance_60d
            : px * 1.12;
      setSizerEntry(px.toFixed(digits));
      setSizerStop(autoStop.toFixed(digits));
      setSizerTarget(autoTarget.toFixed(digits));
    }
  }, [data, klineQuery.isPlaceholderData, tradePlanQuery.data, recordSecurity]);

  // 实时更新窗口标题，Tauri 窗口栏与多标签一目了然
  useEffect(() => {
    if (q?.price != null) {
      const digits = priceDigitsOf(currentSymbol, isCurrentData ? data?.board : undefined);
      document.title = `${displayName} ${formatPrice(q.price, digits)} ${formatPct(q.pct_chg)} · AlphaPulse`;
    } else {
      document.title = `${displayName} · AlphaPulse`;
    }
  }, [displayName, isCurrentData, data?.board, currentSymbol, q?.price, q?.pct_chg]);

  const handleForceSync = async () => {
    try {
      const fresh = await api.getKline(symbol, adjust, 240, true, period);
      queryClient.setQueryData(["kline", symbol, period, adjust, 240], fresh);
      void fundQuery.refetch();
      toast.ok(`已同步 ${fresh.name} 最新行情与指标`, { durationMs: 2000 });
    } catch (err) {
      toast.error((err as Error).message || "同步失败");
    }
  };

  const handleToggleWatchlist = async () => {
    if (!canEditAlert || !data) return;
    const activeSym = data.symbol;
    const activeName = data.name;

    if (matchedWatch) {
      const prevData = watchlistQuery.data;
      scheduleUndoable({
        key: `wl-del-${matchedWatch.id}`,
        message: `已将 ${activeName} 移出自选`,
        applyOptimistic: () => {
          queryClient.setQueryData(["watchlist"], (old: typeof prevData) =>
            old ? { ...old, items: old.items.filter((x) => x.id !== matchedWatch.id) } : old
          );
        },
        rollback: () => {
          if (prevData) queryClient.setQueryData(["watchlist"], prevData);
        },
        commit: () => api.deleteWatchlist(matchedWatch.id),
        keepaliveFlush: () => {
          void api.deleteWatchlist(matchedWatch.id, { keepalive: true });
        },
      });
      return;
    }

    try {
      await api.addWatchlist({
        symbol: activeSym,
        name: activeName,
        group_name: "核心观察",
      });
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将 ${activeName} (${activeSym}) 加入自选观察`);
    } catch (err) {
      toast.error((err as Error).message || "加入自选失败");
    }
  };

  const handleSetPriceAlert = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canEditAlert || !data) return;

    const check = validatePriceAlertInput({
      above: alertAbove,
      below: alertBelow,
      currentPrice: q?.price,
    });
    if (check.error) {
      toast.error(check.error);
      return;
    }

    const aboveVal = alertAbove.trim() ? Number(alertAbove.trim()) : null;
    const belowVal = alertBelow.trim() ? Number(alertBelow.trim()) : null;

    try {
      if (watchlistId !== null) {
        await api.updateWatchlistAlerts(watchlistId, {
          alert_above: aboveVal,
          alert_below: belowVal,
        });
      } else {
        await api.addWatchlist({
          symbol: data.symbol,
          name: data.name,
          group_name: "核心观察",
          alert_above: aboveVal,
          alert_below: belowVal,
        });
      }
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      if (check.warning) {
        toast.warn(`预警已保存（上破 ${aboveVal ?? "—"} / 下穿 ${belowVal ?? "—"}）`, {
          detail: check.warning,
        });
      } else {
        toast.ok(`已保存 ${data.name} 价格预警（上破 ${aboveVal ?? "—"} / 下穿 ${belowVal ?? "—"}）`);
      }
    } catch (err) {
      toast.error((err as Error).message || "保存预警失败");
    }
  };

  const handleRunSizer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!data || klineQuery.isPlaceholderData) return;
    resetSizerResult();
    const errMsg = validateSizerInput({
      capital: sizerCapital,
      riskPct: sizerRiskPct,
      entry: sizerEntry,
      stop: sizerStop,
      target: sizerTarget,
    });
    setSizerError(errMsg);
    if (errMsg) return;

    const ctrl = new AbortController();
    sizerRequest.current = ctrl;
    setSizerBusy(true);
    try {
      const res = await api.calculatePositionSize({
        capital: Number(sizerCapital),
        risk_pct: Number(sizerRiskPct),
        symbol: currentSymbol,
        entry_price: Number(sizerEntry),
        stop_loss_price: Number(sizerStop),
        target_price: sizerTarget.trim() ? Number(sizerTarget) : null,
      }, { signal: ctrl.signal });
      if (sizerRequest.current !== ctrl || ctrl.signal.aborted) return;
      if (res.symbol !== currentSymbol) throw new Error("测算响应标的与当前标的不一致");
      setSizerResult(res);
    } catch (err) {
      if (sizerRequest.current === ctrl && !ctrl.signal.aborted) {
        toast.error((err as Error).message || "头寸测算失败");
      }
    } finally {
      if (sizerRequest.current === ctrl && !ctrl.signal.aborted) {
        sizerRequest.current = null;
        setSizerBusy(false);
      }
    }
  };

  const handleAddSizerToPortfolio = async () => {
    if (!data || klineQuery.isPlaceholderData || !sizerResult ||
      sizerResult.symbol !== currentSymbol || sizerResult.suggested_shares <= 0) return;
    try {
      const next = await api.upsertPortfolioPosition({
        symbol: sizerResult.symbol,
        shares: sizerResult.suggested_shares,
        avg_cost: sizerResult.entry_price,
        stop_loss: sizerResult.stop_loss_price,
        target_price: sizerResult.target_price,
      });
      queryClient.setQueryData(["portfolio"], next);
      toast.ok(
        `已将 ${sizerResult.symbol} (${sizerResult.suggested_shares}股，止损 ${sizerResult.stop_loss_price}) 记入模拟持仓`
      );
    } catch (err) {
      toast.error((err as Error).message || "写入模拟持仓失败");
    }
  };

  /** 一键采纳完整交易计划：同时写入自选预警价 + 可选模拟持仓 + 复盘次日计划 */
  const handleAdoptTradePlan = async (opts?: {
    entry?: number;
    stop?: number;
    target?: number | null;
    shares?: number;
    addToPortfolio?: boolean;
    thesis?: string;
  }) => {
    if (!data || klineQuery.isPlaceholderData || adoptingPlan) return;
    const currentPlan = tradePlanQuery.data?.symbol === currentSymbol ? tradePlanQuery.data : undefined;
    const entry = opts?.entry ?? Number(sizerEntry);
    const stop = opts?.stop ?? Number(sizerStop);
    const targetRaw = opts?.target !== undefined ? opts.target : Number(sizerTarget);
    const target = targetRaw && Number.isFinite(targetRaw) && targetRaw > 0 ? targetRaw : null;

    if (!Number.isFinite(entry) || entry <= 0 || !Number.isFinite(stop) || stop <= 0) {
      toast.error("请先填写有效的计划买入价与硬止损价");
      return;
    }

    setAdoptingPlan(true);
    try {
      const res = await api.adoptTradePlan({
        symbol: currentSymbol,
        entry_price: entry,
        stop_loss: stop,
        target_price: target,
        shares: opts?.shares ?? 0,
        thesis: opts?.thesis || currentPlan?.verdict_label || "技术结构观察计划",
        strategy_tag: currentPlan?.theme_position || "决策舱计划",
        add_to_watchlist: true,
        add_to_portfolio: Boolean(opts?.addToPortfolio && (opts?.shares ?? 0) > 0),
        record_journal: true,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["watchlist"] }),
        queryClient.invalidateQueries({ queryKey: ["portfolio"] }),
        queryClient.invalidateQueries({ queryKey: ["command-deck"] }),
        queryClient.invalidateQueries({ queryKey: ["review-calendar"] }),
        queryClient.invalidateQueries({ queryKey: ["daily-review"] }),
      ]);
      toast.ok(`已一键采纳 ${res.name} 交易计划`, {
        detail: res.actions.join("；"),
      });
    } catch (err) {
      toast.error((err as Error).message || "采纳交易计划失败");
    } finally {
      setAdoptingPlan(false);
    }
  };

  const risk = isCurrentData ? data?.risk_radar : undefined;
  const priceDigits = priceDigitsOf(currentSymbol, isCurrentData ? data?.board : undefined);
  const pctCls = trendClass(q?.pct_chg);

  const lastValue = (key: string): number | null => {
    const arr = data?.indicators[key];
    if (!arr || arr.length === 0) return null;
    return arr[arr.length - 1] ?? null;
  };

  const bias20 = lastValue("bias20");
  const atr14 = lastValue("atr14");

  const asksReversed = q?.asks ? [...q.asks].reverse() : [];
  const bids = q?.bids || [];
  const maxObVol = Math.max(
    1,
    ...asksReversed.map((x) => x.volume_lots),
    ...bids.map((x) => x.volume_lots)
  );

  // FIX-08：涨停封单微观指标（封单金额 / 封成比 / 封流比）
  const upLimit = isCurrentData && data?.up_limit ? data.up_limit : 0;
  const bid1 = bids[0];
  const isAtLimitUp = Boolean(
    q && upLimit > 0 && q.price >= upLimit - 0.01 && q.pct_chg > 0 && bid1 && bid1.volume_lots > 0
  );
  const sealAmountYuan = isAtLimitUp && bid1 ? bid1.price * bid1.volume_lots * 100 : 0;
  const sealToAmountPct =
    isAtLimitUp && q && q.amount > 0 ? (sealAmountYuan / q.amount) * 100 : null;
  const circMvYuan =
    q?.circ_mv != null && q.circ_mv > 0
      ? q.circ_mv < 1e7
        ? q.circ_mv * 1e8
        : q.circ_mv
      : 0;
  const sealToCircPct =
    isAtLimitUp && circMvYuan > 0 ? (sealAmountYuan / circMvYuan) * 100 : null;

  const resonance = resonanceQuery.data;

  const riskSemanticColor =
    risk?.risk_level === "red"
      ? "var(--color-danger)"
      : risk?.risk_level === "yellow"
        ? "var(--color-warn)"
        : "var(--color-ok)";

  return (
    <div className="space-y-3">
      {/* 紧凑综合头部（含十维标准看盘报价头与核心概念胶囊条 · DATA-COMP-01） */}
      <section className="panel panel-hero divide-y divide-line">
        {/* 第一行：证券身份、概念胶囊、实时跳动报价与跨工作台流转 */}
        <div className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2">
          <div className="flex flex-wrap items-center gap-3.5">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <h1 className="text-md font-semibold text-fg-strong">{displayName}</h1>
                {displayName !== currentSymbol && (
                  <span className="num text-sm text-muted">{currentSymbol}</span>
                )}
                {isCurrentData && data?.board && (
                  <span className="tag">{boardLabel(data.board)}</span>
                )}
                {isCurrentData && data?.industry && (
                  <span className="tag">{data.industry}</span>
                )}
                {isCurrentData &&
                  (data?.concepts || []).map((c) => (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setThemeModalConcept(c)}
                      className="tag border-accent/45 text-accent transition-colors hover:border-accent hover:bg-accent-deep"
                      title={`点击查看「${c}」同板块个股涨跌对比`}
                    >
                      {c}
                    </button>
                  ))}
                {risk && (
                  <span
                    className="tag inline-flex items-center gap-1"
                    style={{
                      borderColor: riskSemanticColor,
                      color: riskSemanticColor,
                    }}
                    title={risk.summary}
                  >
                    {risk.risk_level === "green" ? (
                      <ShieldCheck className="h-3 w-3" />
                    ) : (
                      <ShieldAlert className="h-3 w-3" />
                    )}
                    {risk.label}
                  </span>
                )}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-faint">
                <span>数据源：{q?.source || data?.bar_source || "—"}</span>
                {q?.updated_at && (
                  <span className="num">
                    · 行情时间 {q.updated_at.replace("T", " ").slice(0, 16)}
                  </span>
                )}
                {data?.news_events && data.news_events.length > 0 && (
                  <span>· K线叠加 {data.news_events.length} 个催化事件</span>
                )}
                <FreshnessBadge
                  updatedAt={liveQuote && q?.updated_at ? Date.parse(q.updated_at) : klineQuery.dataUpdatedAt}
                  isLive={liveQuote}
                />
              </div>
            </div>

            {q && (
              <div className="flex flex-wrap items-baseline gap-2.5 border-l border-line pl-3.5">
                <TickCell
                  value={q.price}
                  className={`num text-xl font-semibold leading-none ${pctCls}`}
                >
                  {formatPrice(q.price, priceDigits)}
                </TickCell>
                <span className={`num text-sm font-medium ${pctCls}`}>
                  {formatSigned(q.change, priceDigits)} ({formatPct(q.pct_chg)})
                </span>
                <span className="num whitespace-nowrap text-sm text-muted">
                  额 {formatAmount(q.amount)}
                </span>
                {q.turnover_rate != null && q.turnover_rate > 0 && (
                  <span className="num whitespace-nowrap text-sm text-muted">
                    换 {q.turnover_rate.toFixed(2)}%
                  </span>
                )}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              variant={watchlistId !== null ? "primary" : "default"}
              disabled={!canEditAlert}
              onClick={() => void handleToggleWatchlist()}
              title={watchlistId !== null ? "点击移出自选（支持撤销）" : "加入自选观察"}
            >
              <Star
                className={`h-3 w-3 ${
                  watchlistId !== null ? "fill-current text-accent" : "text-muted"
                }`}
              />
              {watchlistId !== null ? "已自选" : "+自选"}
            </Button>
            <Button
              size="sm"
              onClick={() => navigate(`/trend?symbol=${encodeURIComponent(currentSymbol)}`)}
              title="前往左右侧六维评分与 ATR 止损位分析"
            >
              <Compass className="h-3 w-3 text-accent" />
              左右侧
            </Button>
            <Button
              size="sm"
              onClick={() => navigate(`/agents?symbol=${encodeURIComponent(currentSymbol)}`)}
              title="前往 7 节点多智能体多空对抗辩论"
            >
              <Bot className="h-3 w-3 text-accent" />
              多空辩论
            </Button>
            <Button size="sm" onClick={() => void handleForceSync()} title="强制拉取最新 K 线">
              <RefreshCw
                className={`h-3 w-3 ${klineQuery.isFetching ? "animate-spin text-accent" : ""}`}
              />
              同步
            </Button>
          </div>
        </div>

        {/* 标准十维看盘报价条（DATA-COMP-01：今开/最高/最低/均价/涨停/跌停/量比/振幅/总市值/流通市值） */}
        {q && (
          <div className="grid grid-cols-5 gap-x-3 gap-y-1 bg-canvas/35 px-3.5 py-1.5 text-2xs [&>div]:whitespace-nowrap @[880px]/main:grid-cols-10">
            <div>
              <span className="text-faint">今开 </span>
              <span className={`num font-medium ${trendClass(q.open - q.prev_close)}`}>
                {q.open > 0 ? formatPrice(q.open, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">最高 </span>
              <span className={`num font-medium ${trendClass(q.high - q.prev_close)}`}>
                {q.high > 0 ? formatPrice(q.high, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">最低 </span>
              <span className={`num font-medium ${trendClass(q.low - q.prev_close)}`}>
                {q.low > 0 ? formatPrice(q.low, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">均价 </span>
              <span className="num font-medium text-accent">
                {data?.vwap != null ? formatPrice(data.vwap, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">涨停 </span>
              <span className="num font-medium up">
                {upLimit > 0 ? formatPrice(upLimit, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">跌停 </span>
              <span className="num font-medium down">
                {isCurrentData && data?.down_limit ? formatPrice(data.down_limit, priceDigits) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">量比 </span>
              <span className="num font-medium text-fg">
                {q.volume_ratio != null && q.volume_ratio > 0 ? q.volume_ratio.toFixed(2) : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">振幅 </span>
              <span className="num font-medium text-fg">
                {data?.amplitude_pct != null
                  ? `${data.amplitude_pct.toFixed(2)}%`
                  : q.prev_close > 0 && q.high > 0 && q.low > 0
                    ? `${(((q.high - q.low) / q.prev_close) * 100).toFixed(2)}%`
                    : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">总市值 </span>
              <span className="num font-medium text-fg">
                {q.total_mv != null && q.total_mv > 0
                  ? `${(q.total_mv < 1e7 ? q.total_mv : q.total_mv / 1e8).toFixed(1)}亿`
                  : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">流通值 </span>
              <span className="num font-medium text-fg">
                {q.circ_mv != null && q.circ_mv > 0
                  ? `${(q.circ_mv < 1e7 ? q.circ_mv : q.circ_mv / 1e8).toFixed(1)}亿`
                  : "—"}
              </span>
            </div>
          </div>
        )}

        {/* 第二行：周期·复权·主副图控制（扩容 EXPMA/BBI/SAR + CCI/OBV/WR/DMI + 筹码峰开关） */}
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 px-3.5 py-1.5 text-xs">
          <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
            <Segmented<KlinePeriod>
              size="sm"
              ariaLabel="K线周期"
              value={period}
              onChange={setPeriod}
              options={[
                { value: "1m", label: "分时" },
                { value: "5m", label: "5m" },
                { value: "15m", label: "15m" },
                { value: "30m", label: "30m" },
                { value: "60m", label: "60m" },
                { value: "day", label: "日K" },
                { value: "week", label: "周K" },
                { value: "month", label: "月K" },
              ]}
            />
            <Segmented
              size="sm"
              ariaLabel="复权方式"
              value={adjust}
              onChange={setAdjust}
              options={[
                { value: "qfq", label: "前复" },
                { value: "hfq", label: "后复" },
                { value: "none", label: "不复" },
              ]}
            />
            {period !== "1m" && (
              <Segmented<MainOverlayMode>
                size="sm"
                ariaLabel="主图叠加"
                value={overlay}
                onChange={setOverlay}
                options={[
                  { value: "ma", label: "均线" },
                  { value: "supertrend", label: "超级趋势" },
                  { value: "boll", label: "布林" },
                  { value: "expma", label: "EXPMA" },
                  { value: "bbi", label: "BBI" },
                  { value: "sar", label: "SAR" },
                  { value: "none", label: "裸K" },
                ]}
              />
            )}
            <div className="max-w-full overflow-x-auto">
              <Segmented<SubIndicatorMode>
                size="sm"
                ariaLabel="副图指标"
                value={
                  subChart.startsWith("plugin:") &&
                  !(data?.plugin_indicators || []).some(
                    (p) => !p.overlay && `plugin:${p.plugin_id}` === subChart
                  )
                    ? "macd"
                    : subChart
                }
                onChange={setSubChart}
                options={[
                  { value: "macd", label: "MACD" },
                  { value: "kdj", label: "KDJ" },
                  { value: "rsi", label: "RSI" },
                  { value: "squeeze", label: "Squeeze" },
                  { value: "mfi", label: "MFI" },
                  { value: "rs", label: "RS" },
                  { value: "cci", label: "CCI" },
                  { value: "obv", label: "OBV" },
                  { value: "wr", label: "WR" },
                  { value: "dmi", label: "DMI" },
                  ...(data?.plugin_indicators || [])
                    .filter((p) => !p.overlay)
                    .map((p) => ({
                      value: `plugin:${p.plugin_id}` as SubIndicatorMode,
                      label: p.name,
                    })),
                ]}
              />
            </div>
            <button
              type="button"
              onClick={() =>
                setSubChart2((prev) =>
                  prev === "none" ? (subChart === "rsi" ? "dmi" : "rsi") : "none"
                )
              }
              className={`rounded-[3px] border px-2 py-0.5 text-2xs transition-colors ${
                subChart2 !== "none"
                  ? "border-accent bg-accent-deep text-accent"
                  : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
              }`}
              title="增开或关闭第 4 窗格双副图对比"
            >
              {subChart2 !== "none" ? `副图2:${subChart2.toUpperCase()}` : "+双副图"}
            </button>
            {period !== "1m" && (
              <button
                type="button"
                onClick={() => setShowChipFlame((v) => !v)}
                className={`inline-flex items-center gap-1 rounded-[3px] border px-2 py-0.5 text-2xs transition-colors ${
                  showChipFlame
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
                }`}
                title="展开或收起右侧筹码火焰图 (CYQ) 与量价分布 (VPVR)"
              >
                <Layers className="h-3 w-3" />
                筹码/VPVR
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setSplitView((prev) => {
                  const next = !prev;
                  if (next && secondaryPeriod === period) {
                    setSecondaryPeriod(period === "day" ? "60m" : "day");
                  }
                  return next;
                });
              }}
              className={`inline-flex items-center gap-1 rounded-[3px] border px-2 py-0.5 text-2xs transition-colors ${
                splitView
                  ? "border-accent bg-accent-deep text-accent"
                  : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
              }`}
              title="开启或关闭双周期并排联屏（如 日K + 60m / 日K + 分时）"
            >
              <Columns2 className="h-3 w-3" />
              双周期联屏
            </button>
            {period === "day" && (
              <button
                type="button"
                onClick={() => setReplayOpen((v) => !v)}
                className={`inline-flex items-center gap-1 rounded-[3px] border px-2 py-0.5 text-2xs transition-colors ${
                  replayOpen
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
                }`}
                title="开启历史 K 线 Bar Replay 盲测盘感训练器（A股 T+1 仿真，不污染模拟账本）"
              >
                <PlayCircle className="h-3 w-3" />
                盲测训练
              </button>
            )}
            {splitView && (
              <Segmented<KlinePeriod>
                size="sm"
                ariaLabel="副屏联屏周期"
                value={secondaryPeriod}
                onChange={setSecondaryPeriod}
                options={[
                  { value: "1m", label: "副:分时" },
                  { value: "15m", label: "副:15m" },
                  { value: "60m", label: "副:60m" },
                  { value: "day", label: "副:日K" },
                  { value: "week", label: "副:周K" },
                ]}
              />
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {fundamentals?.valuation && (
              <div className="hidden items-center gap-2.5 xl:flex">
                <span className="num text-muted" title="滚动市盈率 PE(TTM)">
                  PE(TTM) <strong className="text-fg-strong">{fundamentals.valuation.pe_ttm ?? "—"}</strong>
                </span>
                <span className="num text-muted" title="市净率 PB">
                  PB <strong className="text-fg-strong">{fundamentals.valuation.pb_mrq ?? "—"}</strong>
                </span>
                {fundamentals.financials?.roe != null && (
                  <span
                    className="num text-muted"
                    title={
                      fundamentals.financials.report_period
                        ? `净资产收益率（报告期 ${fundamentals.financials.report_period}）`
                        : "净资产收益率"
                    }
                  >
                    ROE{" "}
                    <strong className="text-accent">
                      {Number(fundamentals.financials.roe).toFixed(1)}%
                    </strong>
                  </span>
                )}
                <span className="h-3 w-px bg-line-strong" />
              </div>
            )}

            <form onSubmit={(e) => void handleSetPriceAlert(e)} className="flex items-center gap-1.5">
              <Bell className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
              <NumberInput
                controlSize="sm"
                step={priceDigits === 3 ? 0.005 : 0.1}
                precision={priceDigits}
                value={alertAbove}
                onChange={setAlertAbove}
                placeholder="上破价"
                disabled={!canEditAlert}
                aria-label="盘中上破预警价"
                className="w-20"
              />
              <NumberInput
                controlSize="sm"
                step={priceDigits === 3 ? 0.005 : 0.1}
                precision={priceDigits}
                value={alertBelow}
                onChange={setAlertBelow}
                placeholder="下穿价"
                disabled={!canEditAlert}
                aria-label="盘中下穿止损价"
                className="w-20"
              />
              <Button type="submit" size="sm" disabled={!canEditAlert}>
                设预警
              </Button>
            </form>

            <Button
              size="sm"
              variant={inspectorOpen ? "default" : "primary"}
              onClick={() => setInspectorOpen((v) => !v)}
              title={inspectorOpen ? "隐藏右侧分析栏，拓宽 K 线视野" : "显示右侧相似走势与 AI 诊股栏"}
            >
              {inspectorOpen ? (
                <PanelRightClose className="h-3.5 w-3.5" />
              ) : (
                <PanelRightOpen className="h-3.5 w-3.5" />
              )}
              {inspectorOpen ? "隐藏侧栏" : "显示侧栏"}
            </Button>
          </div>
        </div>

        {/* 第三行：多周期共振状态条（FIX-08：周线趋势 / 日线结构 / 60m MACD / 15m 动能 / 分时相对 VWAP） */}
        {resonance && resonance.items.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 bg-canvas/50 px-3.5 py-1.5 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-muted">多周期共振</span>
              <span className="tag border-accent text-accent">{resonance.summary}</span>
              <div className="flex flex-wrap items-center gap-1.5">
                {resonance.items.map((it) => (
                  <span
                    key={it.period}
                    className="inline-flex items-center gap-1 rounded-[2px] border border-line bg-panel px-2 py-0.5 text-2xs"
                  >
                    <span className="text-faint">{it.period}</span>
                    <span
                      className={
                        it.tone === "up"
                          ? "font-medium up"
                          : it.tone === "down"
                            ? "font-medium down"
                            : "text-muted"
                      }
                    >
                      {it.signal}
                    </span>
                  </span>
                ))}
              </div>
            </div>
            {isAtLimitUp && (
              <div className="num flex flex-wrap items-center gap-2.5 text-2xs">
                <span className="tag border-[var(--color-up)] text-[var(--color-up)]">
                  涨停封单 {formatAmount(sealAmountYuan)}
                </span>
                {sealToAmountPct !== null && (
                  <span className="text-muted">
                    封成比 <strong className="up">{sealToAmountPct.toFixed(1)}%</strong>
                  </span>
                )}
                {sealToCircPct !== null && (
                  <span className="text-muted">
                    封流比 <strong className="up">{sealToCircPct.toFixed(2)}%</strong>
                  </span>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 gap-4 @[860px]/main:grid-cols-12">
        <div
          className={`min-w-0 space-y-4 ${
            inspectorOpen ? "@[860px]/main:col-span-8" : "@[860px]/main:col-span-12"
          }`}
        >
          <DataState
            loading={(klineQuery.isLoading && !data) || (!isCurrentData && klineQuery.isFetching)}
            error={!isCurrentData ? klineQuery.error : null}
            empty={Boolean(isCurrentData && data && data.bars.length === 0)}
            emptyText="当前标的暂无该周期 K 线数据"
            onRetry={() => void klineQuery.refetch()}
            skeleton={
              <div className="panel flex h-[560px] items-center justify-center text-sm text-faint">
                正在加载三窗格多周期 K 线与技术指标…
              </div>
            }
          >
            {isCurrentData && data && (
              <div className="space-y-3">
                {replayOpen && period === "day" && effectivePeriod === "day" && (
                  <Suspense
                    fallback={
                      <div className="panel flex h-40 items-center justify-center text-xs text-faint">
                        正在加载 K 线盲盘重演训练器…
                      </div>
                    }
                  >
                    <BarReplayTrainer
                      symbol={currentSymbol}
                      name={q?.name || data.name}
                      bars={data.bars}
                      precision={priceDigits}
                      onClose={() => setReplayOpen(false)}
                    />
                  </Suspense>
                )}
              <div
                className={`flex flex-col gap-3 ${
                  inspectorOpen
                    ? "@[1120px]/main:flex-row @[1120px]/main:items-start"
                    : "@[820px]/main:flex-row @[820px]/main:items-start"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <ErrorBoundary resetKey={`${currentSymbol}-${effectivePeriod}-${adjust}`}>
                    <CandlestickWorkspace
                      symbol={currentSymbol}
                      bars={data.bars}
                      indicators={data.indicators}
                      pluginIndicators={data.plugin_indicators}
                      period={effectivePeriod}
                      overlay={overlay}
                      subChart={subChart}
                      subChart2={subChart2}
                      precision={priceDigits}
                      prevClose={q?.prev_close || data.quote?.prev_close || data.prev_close || undefined}
                      upLimit={data.up_limit}
                      downLimit={data.down_limit}
                      events={data.news_events}
                      volFlags={data.vol_flags}
                      candleTags={data.candle_tags}
                      tdSeq={data.td_seq}
                      unfilledGaps={data.unfilled_gaps}
                      divergences={data.divergences}
                      refreshing={klineQuery.isFetching}
                    />
                  </ErrorBoundary>
                </div>
                {period === "1m" && (
                  <aside className="panel w-full shrink-0 overflow-hidden @[860px]/main:w-[208px]">
                    <div className="panel-head py-1.5">
                      <span className="panel-title text-xs">盘口与明细</span>
                      <span className="num panel-meta text-2xs">
                        委比{" "}
                        {q?.committee_ratio != null ? (
                          <strong className={trendClass(q.committee_ratio)}>
                            {q.committee_ratio > 0 ? "+" : ""}
                            {q.committee_ratio.toFixed(1)}%
                          </strong>
                        ) : (
                          "—"
                        )}
                      </span>
                    </div>

                    {isAtLimitUp && (
                      <div className="border-b border-line bg-canvas/70 px-2.5 py-1.5 text-2xs">
                        <div className="flex items-center justify-between">
                          <span className="text-faint">涨停封单</span>
                          <strong className="num up">{formatAmount(sealAmountYuan)}</strong>
                        </div>
                        <div className="mt-0.5 flex items-center justify-between">
                          <span className="text-faint">封成 / 封流</span>
                          <span className="num up">
                            {sealToAmountPct !== null ? `${sealToAmountPct.toFixed(1)}%` : "—"} /{" "}
                            {sealToCircPct !== null ? `${sealToCircPct.toFixed(2)}%` : "—"}
                          </span>
                        </div>
                      </div>
                    )}

                    {asksReversed.length > 0 || bids.length > 0 ? (
                      <div className="space-y-0.5 border-b border-line px-2.5 py-1.5 text-xs">
                        {asksReversed.map((lv, idx) => {
                          const rank = asksReversed.length - idx;
                          const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                          return (
                            <div
                              key={`side-ask-${rank}`}
                              className="relative flex items-center justify-between py-0.5 text-2xs"
                            >
                              <span
                                className="pointer-events-none absolute inset-y-0 right-0 rounded-[2px]"
                                style={{ width: `${wPct}%`, background: "var(--color-down-soft)" }}
                              />
                              <span className="relative text-muted">卖{rank}</span>
                              <span
                                className={`num relative font-medium ${trendClass(
                                  lv.price - (q?.prev_close || lv.price)
                                )}`}
                              >
                                {lv.price > 0 ? formatPrice(lv.price, priceDigits) : "—"}
                              </span>
                              <span className="num relative text-fg">{lv.volume_lots}</span>
                            </div>
                          );
                        })}
                        <div className="my-1 border-t border-dashed border-line" />
                        {bids.map((lv, idx) => {
                          const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                          return (
                            <div
                              key={`side-bid-${idx + 1}`}
                              className="relative flex items-center justify-between py-0.5 text-2xs"
                            >
                              <span
                                className="pointer-events-none absolute inset-y-0 right-0 rounded-[2px]"
                                style={{ width: `${wPct}%`, background: "var(--color-up-soft)" }}
                              />
                              <span className="relative text-muted">买{idx + 1}</span>
                              <span
                                className={`num relative font-medium ${trendClass(
                                  lv.price - (q?.prev_close || lv.price)
                                )}`}
                              >
                                {lv.price > 0 ? formatPrice(lv.price, priceDigits) : "—"}
                              </span>
                              <span className="num relative text-fg">{lv.volume_lots}</span>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="border-b border-line px-2.5 py-4 text-center text-2xs text-faint">
                        暂无五档挂单快照
                      </div>
                    )}

                    <div className="px-2.5 py-1.5">
                      <div className="mb-1 flex items-center justify-between text-2xs text-faint">
                        <span>分时明细</span>
                        <span className="num">
                          {ticksQuery.data?.items.length
                            ? `近${Math.min(24, ticksQuery.data.items.length)}笔`
                            : "逐笔"}
                        </span>
                      </div>
                      {ticksQuery.data && ticksQuery.data.items.length > 0 ? (
                        <div className="max-h-[210px] space-y-0.5 overflow-y-auto pr-0.5">
                          {ticksQuery.data.items.slice(0, 24).map((tk, idx) => (
                            <div
                              key={`side-tk-${tk.time}-${idx}`}
                              className="flex items-center justify-between py-0.5 text-2xs"
                            >
                              <span className="num text-faint">
                                {tk.time.slice(0, 5)}
                                {tk.is_after_hours || tk.time >= "15:05:00" ? "后" : ""}
                              </span>
                              <span
                                className={`num font-medium ${
                                  tk.side === "B" ? "up" : tk.side === "S" ? "down" : "text-fg"
                                }`}
                              >
                                {formatPrice(tk.price, priceDigits)}
                              </span>
                              <span
                                className={`num ${
                                  tk.side === "B" ? "up" : tk.side === "S" ? "down" : "text-muted"
                                }`}
                              >
                                {tk.volume_lots}手
                              </span>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="py-5 text-center text-2xs text-faint">
                          {ticksQuery.isLoading ? "加载逐笔…" : "暂无实时逐笔明细"}
                        </div>
                      )}
                    </div>
                  </aside>
                )}
                {period !== "1m" && showChipFlame && !splitView && (
                  <aside
                    className={`panel w-full shrink-0 overflow-hidden ${
                      inspectorOpen ? "@[1120px]/main:w-[196px]" : "@[820px]/main:w-[196px]"
                    }`}
                  >
                    <div className="panel-head py-1.5">
                      <span className="panel-title text-xs">筹码 / VPVR</span>
                      <span className="panel-meta">{period === "day" ? "CYQ·VPVR" : "VPVR"}</span>
                    </div>
                    <ErrorBoundary resetKey={`chip-${currentSymbol}-${period}`}>
                      <ChipProfileChart
                        chip={period === "day" ? data.chip_summary : null}
                        bars={data.bars}
                        precision={priceDigits}
                        height={370}
                      />
                    </ErrorBoundary>
                  </aside>
                )}
                {splitView && (
                  <div className="min-w-0 flex-1">
                    {secondaryPeriod === period ? (
                      <div className="panel flex h-[540px] items-center justify-center text-xs text-faint">
                        请选择与主周期不同的副屏周期以开启联屏对照
                      </div>
                    ) : secondaryData && secondaryData.bars.length > 0 ? (
                      <CandlestickWorkspace
                        symbol={currentSymbol}
                        bars={secondaryData.bars}
                        indicators={secondaryData.indicators}
                        pluginIndicators={secondaryData.plugin_indicators}
                        period={effectiveSecondaryPeriod}
                        overlay={overlay}
                        subChart={subChart}
                        subChart2="none"
                        precision={priceDigits}
                        prevClose={q?.prev_close || secondaryData.quote?.prev_close || secondaryData.prev_close || undefined}
                        upLimit={secondaryData.up_limit}
                        downLimit={secondaryData.down_limit}
                        volFlags={secondaryData.vol_flags}
                        candleTags={secondaryData.candle_tags}
                        tdSeq={secondaryData.td_seq}
                        unfilledGaps={secondaryData.unfilled_gaps}
                        divergences={secondaryData.divergences}
                        refreshing={secondaryKlineQuery.isFetching}
                      />
                    ) : (
                      <DataState
                        loading={secondaryKlineQuery.isPending}
                        error={secondaryKlineQuery.error}
                        empty
                        emptyText="当前标的暂无该副屏周期 K 线数据"
                        onRetry={() => void secondaryKlineQuery.refetch()}
                        skeleton={
                          <div className="panel flex h-[540px] items-center justify-center text-xs text-faint">
                            正在加载副屏 ({secondaryPeriod}) K 线与技术指标…
                          </div>
                        }
                      >
                        {null}
                      </DataState>
                    )}
                  </div>
                )}
              </div>
              </div>
            )}
          </DataState>

          {/* P2：个股八维全息评分雷达 & 买前组合边际体检 */}
          <ErrorBoundary resetKey={`hologram-${currentSymbol}`}>
            <StockHologramPanel symbol={currentSymbol} />
          </ErrorBoundary>

          {/* ADVICE-01：个股一站式结构化交易作战卡（融合大盘闸门 + 题材身位 + 三档价位带 + T+1 风险） */}
          {tradePlanQuery.data && tradePlanQuery.data.symbol === currentSymbol && (() => {
            const plan = tradePlanQuery.data;
            const verdictBorder =
              plan.verdict_tone === "danger"
                ? "var(--color-danger)"
                : plan.verdict_tone === "warn"
                  ? "var(--color-warn)"
                  : plan.verdict_tone === "up"
                    ? "var(--color-up)"
                    : "var(--color-accent)";
            return (
              <section
                className="panel panel-hero overflow-hidden"
                style={{ borderLeftWidth: 3, borderLeftColor: verdictBorder }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3.5 py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold text-fg-strong">买卖价位参考</span>
                    <span
                      className="tag font-semibold"
                      style={{ borderColor: verdictBorder, color: verdictBorder }}
                    >
                      {plan.verdict_label}
                    </span>
                  </div>
                  <div className="num flex flex-wrap items-center gap-2 text-2xs text-muted">
                    <span>大盘闸门 {plan.gate_score.toFixed(0)}分</span>
                    <span>·</span>
                    <span>{plan.theme_position}</span>
                    <Button
                      size="sm"
                      variant="primary"
                      loading={adoptingPlan}
                      disabled={!data || klineQuery.isPlaceholderData}
                      onClick={() =>
                        void handleAdoptTradePlan({
                          entry: q?.price || plan.pullback_zone[1] || plan.breakout_trigger.price,
                          stop: plan.stop_loss_price,
                          target: plan.target_price_1,
                          addToPortfolio: false,
                          thesis: `${plan.verdict_label} · ${plan.theme_position}`,
                        })
                      }
                      title="自动加入自选、设置止损与目标预警价并写入今日交易计划日志"
                    >
                      {!adoptingPlan && <CheckCircle2 className="h-3 w-3" />}
                      加入关注并设提醒
                    </Button>
                  </div>
                </div>

                {/* 三档精确量化价位带 */}
                <div className="grid grid-cols-1 gap-px bg-line @[720px]/main:grid-cols-3">
                  <div className="bg-panel px-3.5 py-2.5">
                    <div className="text-2xs text-faint">低吸观察带（回踩分时/均线）</div>
                    <div className="num mt-1 text-base font-semibold text-accent">
                      ¥{formatPrice(plan.pullback_zone[0], priceDigits)} ~ ¥
                      {formatPrice(plan.pullback_zone[1], priceDigits)}
                    </div>
                    <div className="mt-0.5 text-2xs text-faint">{plan.pullback_basis}</div>
                  </div>
                  <div className="bg-panel px-3.5 py-2.5">
                    <div className="text-2xs text-faint">右侧放量突破确认位</div>
                    <div className="num mt-1 text-base font-semibold up">
                      ¥{formatPrice(plan.breakout_trigger.price, priceDigits)}
                    </div>
                    <div className="mt-0.5 text-2xs text-muted">
                      需伴随量比 ≥ {plan.breakout_trigger.volume_ratio_req.toFixed(1)} 放量站稳
                    </div>
                  </div>
                  <div className="bg-panel px-3.5 py-2.5">
                    <div className="text-2xs text-faint">硬证伪止损 / 第一目标位 & 盈亏比</div>
                    <div className="num mt-1 flex items-baseline gap-2 text-base font-semibold">
                      <span className="text-danger">
                        损 ¥{formatPrice(plan.stop_loss_price, priceDigits)}
                      </span>
                      <span className="text-faint">/</span>
                      <span className="up">
                        目 ¥{formatPrice(plan.target_price_1, priceDigits)}
                      </span>
                    </div>
                    <div
                      className={`num mt-0.5 text-2xs font-medium ${
                        plan.risk_reward_ratio >= 1.8 ? "text-ok" : "text-warn"
                      }`}
                    >
                      现价实时盈亏比 {plan.risk_reward_ratio.toFixed(2)} : 1
                      {plan.risk_reward_ratio < 1.8 ? "（偏低 · 忌追高）" : "（具备赔率优势）"}
                    </div>
                  </div>
                </div>

                {/* 盈亏比预警 + T+1 隔夜风险 + 量化依据 */}
                <div className="space-y-1.5 border-t border-line bg-canvas/45 px-3.5 py-2 text-xs">
                  {plan.rr_warning && (
                    <div className="font-medium text-warn">⚠ {plan.rr_warning}</div>
                  )}
                  <div className="flex flex-wrap items-center gap-1.5 text-2xs">
                    <span
                      className={`tag ${
                        plan.t1_overnight_risk.level === "high"
                          ? "border-[var(--color-danger)] text-danger"
                          : plan.t1_overnight_risk.level === "low"
                            ? "border-[var(--color-ok)] text-ok"
                            : "border-[var(--color-warn)] text-warn"
                      }`}
                    >
                      T+1 锁仓风险：
                      {plan.t1_overnight_risk.level === "high"
                        ? "高"
                        : plan.t1_overnight_risk.level === "low"
                          ? "低"
                          : "中"}
                    </span>
                    <span className="text-muted">{plan.t1_overnight_risk.note}</span>
                  </div>
                  {plan.reasons.length > 0 && (
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-faint">
                      {plan.reasons.map((r, i) => (
                        <span key={i}>• {r}</span>
                      ))}
                    </div>
                  )}
                </div>
              </section>
            );
          })()}

          {data && (
            <div className="grid grid-cols-1 gap-4 @[760px]/main:grid-cols-3">
              {/* 五档实时盘口 / 分时逐笔大单流切换卡（DATA-COMP-02） */}
              <div className="panel">
                <div className="panel-head flex-wrap gap-1.5 py-1.5">
                  <Segmented<"orderbook" | "ticks">
                    size="sm"
                    ariaLabel="盘口与逐笔切换"
                    value={tapeTab}
                    onChange={setTapeTab}
                    options={[
                      { value: "orderbook", label: "五档盘口" },
                      { value: "ticks", label: "逐笔大单" },
                    ]}
                  />
                  {tapeTab === "orderbook" ? (
                    <span className="num panel-meta">
                      委比{" "}
                      {q?.committee_ratio != null ? (
                        <strong className={trendClass(q.committee_ratio)}>
                          {q.committee_ratio > 0 ? "+" : ""}
                          {q.committee_ratio.toFixed(1)}%
                        </strong>
                      ) : (
                        "—"
                      )}
                    </span>
                  ) : (
                    <span className="num panel-meta">
                      {ticksQuery.data?.items.length ? `${ticksQuery.data.items.length}笔` : "实时"}
                    </span>
                  )}
                </div>
                {tapeTab === "ticks" ? (
                  <div className="px-2.5 py-2 text-xs">
                    {ticksQuery.data && ticksQuery.data.items.length > 0 ? (
                      <>
                        <div className="mb-1.5 flex items-center justify-between border-b border-line pb-1 text-2xs">
                          <span className="text-muted">
                            大买{" "}
                            <strong className="num up">
                              {formatAmount(ticksQuery.data.large_buy_amount)}
                            </strong>
                          </span>
                          <span className="text-muted">
                            大卖{" "}
                            <strong className="num down">
                              {formatAmount(ticksQuery.data.large_sell_amount)}
                            </strong>
                          </span>
                        </div>
                        <div className="max-h-[228px] space-y-0.5 overflow-y-auto pr-1">
                          {ticksQuery.data.items.slice(0, 40).map((tk, idx) => (
                            <div
                              key={`${tk.time}-${idx}`}
                              className={`flex items-center justify-between rounded-[2px] px-1 py-0.5 text-2xs ${
                                tk.is_super_large
                                  ? "bg-accent-deep/70 font-semibold"
                                  : tk.is_large
                                    ? "bg-raised/70"
                                    : ""
                              }`}
                            >
                              <span className="num text-faint">
                                {tk.time}
                                {tk.is_after_hours || tk.time >= "15:05:00" ? " 后" : ""}
                              </span>
                              <span
                                className={`num font-medium ${
                                  tk.side === "B" ? "up" : tk.side === "S" ? "down" : "text-fg"
                                }`}
                              >
                                {formatPrice(tk.price, priceDigits)}
                              </span>
                              <span className="num inline-flex items-center gap-1 text-fg">
                                {tk.is_large && (
                                  <Flame
                                    className={`h-2.5 w-2.5 ${
                                      tk.is_super_large ? "text-accent" : "text-warn"
                                    }`}
                                  />
                                )}
                                {tk.volume_lots}手
                              </span>
                              <span
                                className={`num w-4 text-right font-semibold ${
                                  tk.side === "B" ? "up" : tk.side === "S" ? "down" : "text-faint"
                                }`}
                              >
                                {tk.side === "B" ? "B" : tk.side === "S" ? "S" : "—"}
                              </span>
                            </div>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="py-6 text-center text-xs text-faint">
                        {ticksQuery.isLoading
                          ? "加载逐笔成交明细…"
                          : "当前暂无公开逐笔成交明细（指数或休市数据源未下发）"}
                      </div>
                    )}
                  </div>
                ) : (
                  <>
                {isAtLimitUp && (
                  <div className="grid grid-cols-3 gap-1 border-b border-line bg-canvas/70 px-3 py-1.5 text-2xs">
                    <div>
                      <div className="text-faint">涨停封单</div>
                      <div className="num font-semibold up">{formatAmount(sealAmountYuan)}</div>
                    </div>
                    <div>
                      <div className="text-faint">封成比</div>
                      <div className="num font-semibold up">
                        {sealToAmountPct !== null ? `${sealToAmountPct.toFixed(1)}%` : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-faint">封流比</div>
                      <div className="num font-semibold up">
                        {sealToCircPct !== null ? `${sealToCircPct.toFixed(2)}%` : "—"}
                      </div>
                    </div>
                  </div>
                )}
                {asksReversed.length > 0 || bids.length > 0 ? (
                  <div className="space-y-1 px-3 py-2 text-xs">
                    {asksReversed.map((lv, idx) => {
                      const rank = asksReversed.length - idx;
                      const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                      return (
                        <div
                          key={`ask-${rank}`}
                          className="relative flex items-center justify-between py-0.5"
                        >
                          <span
                            className="pointer-events-none absolute inset-y-0 right-0 rounded-[2px]"
                            style={{ width: `${wPct}%`, background: "var(--color-down-soft)" }}
                          />
                          <span className="relative text-muted">卖{rank}</span>
                          <span
                            className={`num relative font-medium ${trendClass(
                              lv.price - (q?.prev_close || lv.price)
                            )}`}
                          >
                            {lv.price > 0 ? formatPrice(lv.price, priceDigits) : "—"}
                          </span>
                          <span className="num relative text-fg">{lv.volume_lots}</span>
                        </div>
                      );
                    })}
                    <div className="my-1 border-t border-dashed border-line" />
                    {bids.map((lv, idx) => {
                      const wPct = Math.min(100, (lv.volume_lots / maxObVol) * 100);
                      return (
                        <div
                          key={`bid-${idx + 1}`}
                          className="relative flex items-center justify-between py-0.5"
                        >
                          <span
                            className="pointer-events-none absolute inset-y-0 right-0 rounded-[2px]"
                            style={{ width: `${wPct}%`, background: "var(--color-up-soft)" }}
                          />
                          <span className="relative text-muted">买{idx + 1}</span>
                          <span
                            className={`num relative font-medium ${trendClass(
                              lv.price - (q?.prev_close || lv.price)
                            )}`}
                          >
                            {lv.price > 0 ? formatPrice(lv.price, priceDigits) : "—"}
                          </span>
                          <span className="num relative text-fg">{lv.volume_lots}</span>
                        </div>
                      );
                    })}
                    {(q?.outer_vol != null || q?.inner_vol != null) && (
                      <div className="flex items-center justify-between border-t border-line pt-1.5 text-2xs text-muted">
                        <span>
                          外盘 <strong className="num up">{q?.outer_vol ?? 0}</strong>
                        </span>
                        <span>
                          内盘 <strong className="num down">{q?.inner_vol ?? 0}</strong>
                        </span>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="px-3.5 py-6 text-center text-xs text-faint">
                    指数或休市快照暂无五档挂单数据
                  </div>
                )}
                  </>
                )}
              </div>

              {/* 筹码分布常驻卡片与关键支撑压力位（FIX-08：盘中始终可见平均成本/获利盘/90%集中度/主峰） */}
              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title">筹码与关键位</span>
                  <span className="panel-meta">成本 / 支撑阻力</span>
                </div>
                <div className="px-3.5 py-2">
                  <Kv label="平均成本 / 主峰">
                    <span className="num">
                      {formatPrice(data.chip_summary?.avg_cost, priceDigits)}
                      <span className="mx-1 text-faint">/</span>
                      <strong className="text-accent">
                        {formatPrice(data.chip_summary?.peak_price, priceDigits)}
                      </strong>
                    </span>
                  </Kv>
                  <Kv label="获利盘 / 90%集中">
                    {data.chip_summary
                      ? `${data.chip_summary.profit_ratio.toFixed(1)}% / ${data.chip_summary.concentration_90.toFixed(1)}%`
                      : "—"}
                  </Kv>
                  <Kv label="20日区间">
                    <span className="up">
                      {formatPrice(data.levels?.resistance_20d, priceDigits)}
                    </span>
                    <span className="mx-1 text-faint">/</span>
                    <span className="down">
                      {formatPrice(data.levels?.support_20d, priceDigits)}
                    </span>
                  </Kv>
                  <Kv label="60日区间">
                    <span className="up">
                      {formatPrice(data.levels?.resistance_60d, priceDigits)}
                    </span>
                    <span className="mx-1 text-faint">/</span>
                    <span className="down">
                      {formatPrice(data.levels?.support_60d, priceDigits)}
                    </span>
                  </Kv>
                  <Kv label="BIAS20 / ATR14">
                    <span className="num">
                      {bias20 !== null ? `${bias20 > 0 ? "+" : ""}${bias20.toFixed(1)}%` : "—"} /{" "}
                      {atr14 !== null ? atr14.toFixed(2) : "—"}
                    </span>
                  </Kv>
                  {data.chip_summary?.overhead_supply_pct != null && (
                    <Kv label="上方套牢盘(+3~15%)">
                      <span
                        className={`num font-medium ${
                          data.chip_summary.overhead_supply_pct >= 35
                            ? "text-danger"
                            : data.chip_summary.overhead_supply_pct >= 20
                              ? "text-warn"
                              : "text-ok"
                        }`}
                      >
                        {data.chip_summary.overhead_supply_pct.toFixed(1)}%
                        {data.chip_summary.max_overhead_peak_price
                          ? ` (峰 ${formatPrice(data.chip_summary.max_overhead_peak_price, priceDigits)})`
                          : ""}
                      </span>
                    </Kv>
                  )}
                  {data.rs_summary && (
                    <Kv label={`RS 相对强度(${data.rs_summary.benchmark_symbol.slice(0, 6)})`}>
                      <span className={`num font-medium ${data.rs_summary.rs_60d_new_high ? "text-ok" : data.rs_summary.above_rs_ma20 ? "text-accent" : "text-muted"}`}>
                        20日超额 {data.rs_summary.excess_20d_pct >= 0 ? "+" : ""}
                        {data.rs_summary.excess_20d_pct.toFixed(1)}%
                        {data.rs_summary.rs_60d_new_high ? " · 60日RS新高" : ""}
                      </span>
                    </Kv>
                  )}
                  {data.vcp_analysis && (
                    <Kv label="VCP 波动收缩">
                      <span className={`num font-medium ${data.vcp_analysis.detected ? "text-ok" : "text-muted"}`}>
                        {data.vcp_analysis.score.toFixed(0)}分
                        {data.vcp_analysis.detected ? " · 形态成型" : ""}
                      </span>
                    </Kv>
                  )}
                  <Kv label="威科夫量价(近15日)">
                    {data.wyckoff_flags && data.wyckoff_flags.length > 0 ? (
                      <div className="flex flex-wrap justify-end gap-1">
                        {data.wyckoff_flags.slice(-2).map((wf, idx) => (
                          <span
                            key={`${wf.time}-${idx}`}
                            title={wf.detail}
                            className={`rounded px-1.5 py-0.5 text-2xs ${
                              wf.bias === "bullish"
                                ? "bg-up/15 text-up"
                                : wf.bias === "bearish"
                                  ? "bg-down/15 text-down"
                                  : "bg-warn/15 text-warn"
                            }`}
                          >
                            {wf.label}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <span className="text-muted">量价常态</span>
                    )}
                  </Kv>
                </div>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title">技术信号</span>
                  <span className="num panel-meta">{data.signals.length}</span>
                </div>
                <div className="space-y-2 p-3">
                  {data.signals.length === 0 ? (
                    <div className="py-4 text-sm text-faint">当前无显著拐点信号</div>
                  ) : (
                    data.signals.map((sig, i) => (
                      <div
                        key={i}
                        className="border-l-2 pl-2.5 text-sm"
                        style={{
                          borderLeftColor:
                            sig.type === "bullish"
                              ? "var(--color-up)"
                              : sig.type === "bearish"
                                ? "var(--color-down)"
                                : "var(--color-info)",
                        }}
                      >
                        <div className="font-medium text-fg-strong">{sig.label}</div>
                        <div className="text-xs text-muted">{sig.detail}</div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}

          {/* 买前 6 项反冲动风控体检（400ms 防抖输入，杜绝键入风暴与切股串价） */}
          {data && (
            <PreTradeChecklistCard
              symbol={currentSymbol}
              entryPrice={
                debouncedChecklistParams.symbol === currentSymbol
                  ? debouncedChecklistParams.entry
                  : undefined
              }
              stopLoss={
                debouncedChecklistParams.symbol === currentSymbol
                  ? debouncedChecklistParams.stop
                  : undefined
              }
              targetPrice={
                debouncedChecklistParams.symbol === currentSymbol
                  ? debouncedChecklistParams.target
                  : undefined
              }
              plannedAmount={sizerResult?.position_value}
            />
          )}

          {/* 个股每日机构多空与期权衍生品联动 */}
          {data && <StockDerivativesPanel symbol={currentSymbol} />}

          {/* 巨潮正式公告排雷 + 以损定仓测算器双栏 */}
          {data && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title">最新公告与风险提示</span>
                  <span className="panel-meta" style={{ color: riskSemanticColor }}>
                    {risk?.label || "常态"}
                  </span>
                </div>
                <div className="space-y-2 p-3 text-xs">
                  {risk && (risk.red_flags.length > 0 || risk.yellow_flags.length > 0) && (
                    <div className="space-y-1 rounded-[3px] border border-line bg-canvas p-2">
                      {risk.red_flags.map((f, i) => (
                        <div key={`rf-${i}`} className="text-danger">
                          · {f}
                        </div>
                      ))}
                      {risk.yellow_flags.map((f, i) => (
                        <div key={`yf-${i}`} className="text-warn">
                          · {f}
                        </div>
                      ))}
                    </div>
                  )}
                  {risk?.announcements && risk.announcements.length > 0 ? (
                    <div className="max-h-48 space-y-1.5 overflow-y-auto">
                      {risk.announcements.slice(0, 6).map((ann) => (
                        <div
                          key={ann.ann_id}
                          className="flex items-start justify-between gap-2 border-b border-line pb-1.5 last:border-b-0"
                        >
                          <div className="min-w-0">
                            <span
                              className={`mr-1.5 text-2xs ${
                                ann.risk_level === "red"
                                  ? "text-danger"
                                  : ann.risk_level === "yellow"
                                    ? "text-warn"
                                    : "text-muted"
                              }`}
                            >
                              [{ann.category}]
                            </span>
                            {(() => {
                              const safeUrl = sanitizeExternalUrl(ann.url);
                              return safeUrl ? (
                                <a
                                  href={safeUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-fg hover:text-accent"
                                >
                                  <span className="line-clamp-1">{ann.title}</span>
                                  <ExternalLink className="h-3 w-3 shrink-0" />
                                </a>
                              ) : (
                                <span className="text-fg">{ann.title}</span>
                              );
                            })()}
                          </div>
                          <span className="num shrink-0 text-2xs text-faint">
                            {ann.publish_date}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="py-4 text-faint">
                      {risk?.summary || "指数/ETF 或近期无巨潮风险公告记录"}
                    </div>
                  )}
                </div>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title inline-flex items-center gap-1.5">
                    <Calculator className="h-3.5 w-3.5 text-accent" />
                    仓位计算器（以损定仓）
                  </span>
                  <span className="panel-meta">含印花税/佣金摩擦</span>
                </div>
                <form onSubmit={(e) => void handleRunSizer(e)} className="space-y-2.5 p-3 text-xs">
                  <div className="grid grid-cols-2 gap-2">
                    <label className="space-y-0.5">
                      <span className="text-faint">总本金 (元)</span>
                      <NumberInput
                        controlSize="sm"
                        step={10000}
                        min={1000}
                        value={sizerCapital}
                        onChange={(v) => {
                          capitalEditedRef.current = true;
                          resetSizerResult();
                          setSizerCapital(v);
                        }}
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-faint">单笔容忍亏损 (%)</span>
                      <NumberInput
                        controlSize="sm"
                        step={0.25}
                        min={0.1}
                        max={20}
                        value={sizerRiskPct}
                        onChange={(v) => {
                          resetSizerResult();
                          setSizerRiskPct(v);
                        }}
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-faint">计划买入价</span>
                      <NumberInput
                        controlSize="sm"
                        step={priceDigits === 3 ? 0.005 : 0.1}
                        precision={priceDigits}
                        value={sizerEntry}
                        onChange={(v) => {
                          sizerEditedRef.current = true;
                          resetSizerResult();
                          setSizerEntry(v);
                        }}
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-faint">硬止损价</span>
                      <NumberInput
                        controlSize="sm"
                        step={priceDigits === 3 ? 0.005 : 0.1}
                        precision={priceDigits}
                        value={sizerStop}
                        onChange={(v) => {
                          sizerEditedRef.current = true;
                          resetSizerResult();
                          setSizerStop(v);
                        }}
                      />
                    </label>
                  </div>
                  <div className="flex items-end gap-2">
                    <label className="flex-1 space-y-0.5">
                      <span className="text-faint">预期目标价 (测算赔率)</span>
                      <NumberInput
                        controlSize="sm"
                        step={priceDigits === 3 ? 0.005 : 0.1}
                        precision={priceDigits}
                        value={sizerTarget}
                        onChange={(v) => {
                          sizerEditedRef.current = true;
                          resetSizerResult();
                          setSizerTarget(v);
                        }}
                      />
                    </label>
                    <Button type="submit" size="sm" variant="primary" loading={sizerBusy} disabled={klineQuery.isPlaceholderData}>
                      测算头寸
                    </Button>
                  </div>

                  {sizerError && (
                    <div role="alert" className="field-error">
                      {sizerError}
                    </div>
                  )}

                  {sizerResult && (
                    <div className="space-y-1.5 rounded-[3px] border border-line bg-canvas p-2.5">
                      <div className="flex items-center justify-between">
                        <span className="text-muted">建议买入股数</span>
                        <span className="num text-md font-semibold text-accent">
                          {sizerResult.suggested_shares} 股 ({sizerResult.suggested_lots} 手 ·{" "}
                          {sizerResult.position_weight_pct}%)
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-xs">
                        <span className="text-muted">
                          最大亏损 {sizerResult.actual_max_loss_yuan} 元 ({sizerResult.actual_risk_pct}%)
                        </span>
                        {sizerResult.risk_reward_ratio != null && (
                          <span
                            className={`num font-medium ${
                              sizerResult.risk_reward_ratio >= 2.0 ? "text-ok" : "text-warn"
                            }`}
                          >
                            净盈亏比 {sizerResult.risk_reward_ratio}:1
                          </span>
                        )}
                      </div>
                      {sizerResult.warnings.map((w, i) => (
                        <div key={i} className="text-xs text-warn">
                          · {w}
                        </div>
                      ))}
                      {sizerResult.suggested_shares > 0 && (
                        <div className="mt-1 grid grid-cols-2 gap-1.5">
                          <Button
                            size="sm"
                            onClick={() => void handleAddSizerToPortfolio()}
                            disabled={klineQuery.isPlaceholderData}
                            className="justify-center"
                          >
                            记入模拟持仓
                          </Button>
                          <Button
                            size="sm"
                            variant="primary"
                            loading={adoptingPlan}
                            disabled={klineQuery.isPlaceholderData}
                            onClick={() =>
                              void handleAdoptTradePlan({
                                entry: sizerResult.entry_price,
                                stop: sizerResult.stop_loss_price,
                                target: sizerResult.target_price,
                                shares: sizerResult.suggested_shares,
                                addToPortfolio: true,
                                thesis: `以损定仓方案 (${sizerResult.suggested_shares}股 · 风险${sizerResult.actual_risk_pct}%)`,
                              })
                            }
                            className="justify-center"
                            title="一键写入自选预警 + 模拟持仓 + 复盘交易日志"
                          >
                            {!adoptingPlan && <Sparkles className="h-3 w-3" />}
                            一键保存交易计划
                          </Button>
                        </div>
                      )}
                    </div>
                  )}
                </form>
              </div>
            </div>
          )}
        </div>

        {/* 右侧可折叠双模决策研判栏：历史相似 K 线量化扇形 + AI 深度诊股 */}
        {inspectorOpen && (
          <div className="flex min-h-[480px] min-w-0 flex-col gap-2.5 @[860px]/main:sticky @[860px]/main:top-0 @[860px]/main:col-span-4 @[860px]/main:h-[calc(100vh-7.5rem)]">
            <div className="flex items-center justify-between gap-2 rounded-[4px] border border-line bg-panel px-2.5 py-1.5">
              <Segmented<"rhymes" | "ai">
                size="sm"
                ariaLabel="右侧研判面板切换"
                value={inspectorTab}
                onChange={setInspectorTab}
                options={[
                  { value: "rhymes", label: "相似走势" },
                  { value: "ai", label: "AI 诊股" },
                ]}
              />
              <button
                type="button"
                onClick={() => setInspectorOpen(false)}
                className="text-2xs text-faint transition-colors hover:text-fg-strong"
                title="收起研判侧栏"
              >
                收起
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {inspectorTab === "rhymes" ? (
                <ErrorBoundary resetKey={`rhymes-${currentSymbol}`}>
                  <HistoryRhymesCard symbol={currentSymbol} />
                </ErrorBoundary>
              ) : (
                <div className="h-full">
                  <StockDiagnosisDrawer symbol={currentSymbol} name={data?.name || symbol} />
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* v4.0 同题材四维身位比价浮层（点击任意概念胶囊打开） */}
      <ThemeLeaderModal
        open={Boolean(themeModalConcept)}
        concept={themeModalConcept}
        focusSymbol={currentSymbol}
        onClose={() => setThemeModalConcept("")}
      />
    </div>
  );
}
