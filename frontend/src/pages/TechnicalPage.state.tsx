import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { preferSocketQuote, useMarketConnection, useQuote } from "../hooks/useMarketSocket";
import { api } from "../lib/api";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { validatePriceAlertInput, validateSizerInput } from "../lib/validation";
import { useRecents } from "../stores/recents";
import { scheduleUndoable, toast } from "../stores/toast";
import type { KlinePeriod, PositionSizeResult } from "../types/market";
import { useChartControls } from "./TechnicalPage.shared";
import { useTechnicalQueries } from "./useTechnicalQueries";

export function useTechnicalWorkspaceState({ symbol, controls }: {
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
  const [turnoverSymbol, setTurnoverSymbol] = useState("");
  const [redlineOpen, setRedlineOpen] = useState(false);
  const [themeModalConcept, setThemeModalConcept] = useState("");
  const [adoptingPlan, setAdoptingPlan] = useState(false);
  const [quickStopEdit, setQuickStopEdit] = useState("");
  const [quickTargetEdit, setQuickTargetEdit] = useState("");
  const [savingHoldingLevels, setSavingHoldingLevels] = useState(false);
  const capitalEditedRef = useRef(false);
  const sizerEditedRef = useRef(false);
  const lastHydratedSymbolRef = useRef<string>("");
  const lastHydratedPlanSymbolRef = useRef<string>("");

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

  const {
    klineQuery, klineReady, secondaryKlineQuery, fundQuery, resonanceQuery, ticksQuery,
    portfolioQuery,
  } = useTechnicalQueries(symbol, controls);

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
    enabled: Boolean(symbol) && klineReady,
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
  const matchedPosition = portfolioQuery.data?.positions.find((p) => p.symbol === currentSymbol);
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

  useEffect(() => {
    setQuickStopEdit(matchedPosition?.stop_loss != null ? String(matchedPosition.stop_loss) : "");
    setQuickTargetEdit(
      matchedPosition?.target_price != null ? String(matchedPosition.target_price) : ""
    );
  }, [currentSymbol, matchedPosition?.stop_loss, matchedPosition?.target_price]);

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

  // 新标的首次加载完成后：记录最近访问、回填以损定仓默认参数；当 tradePlan 随后返回时若用户尚未手改则自动对齐止损/目标位，杜绝盈亏比前后矛盾
  useEffect(() => {
    if (!data || klineQuery.isPlaceholderData) return;
    const isNewSym = lastHydratedSymbolRef.current !== data.symbol;
    const matchedPlan =
      tradePlanQuery.data && tradePlanQuery.data.symbol === data.symbol
        ? tradePlanQuery.data
        : null;
    const needsPlanSync =
      Boolean(matchedPlan) &&
      lastHydratedPlanSymbolRef.current !== data.symbol &&
      !sizerEditedRef.current;

    if (isNewSym) {
      lastHydratedSymbolRef.current = data.symbol;
      lastHydratedPlanSymbolRef.current = "";
      recordSecurity({ symbol: data.symbol, name: data.name, board: data.board });
    }
    if ((!isNewSym && !needsPlanSync) || sizerEditedRef.current) return;

    const klinePx =
      data.quote?.price || (data.bars.length > 0 ? data.bars[data.bars.length - 1].close : 0);
    // 与「买卖价位参考」使用同一快照的 current_price/止损/目标位，杜绝盘中跳价造成 0.01 盈亏比偏差
    const px =
      matchedPlan && matchedPlan.current_price > 0 ? matchedPlan.current_price : klinePx;
    if (px > 0) {
      const digits = priceDigitsOf(data.symbol, data.board);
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
      if (matchedPlan) {
        lastHydratedPlanSymbolRef.current = data.symbol;
      }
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
        group_name: "自选股",
      });
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将 ${activeName} (${activeSym}) 加入自选观察`);
    } catch (err) {
      toast.error((err as Error).message || "加入自选失败");
    }
  };

  const handleSaveHoldingLevels = async (override?: { stop?: number | null; target?: number | null }) => {
    if (!matchedPosition) {
      toast.warn("当前标的暂无模拟持仓，请先在下方以损定仓写入持仓");
      return;
    }
    const stopVal =
      override && "stop" in override
        ? override.stop
        : quickStopEdit.trim()
          ? Number(quickStopEdit.trim())
          : null;
    const targetVal =
      override && "target" in override
        ? override.target
        : quickTargetEdit.trim()
          ? Number(quickTargetEdit.trim())
          : null;
    setSavingHoldingLevels(true);
    try {
      const next = await api.patchPortfolioPosition(currentSymbol, {
        stop_loss: stopVal,
        clear_stop_loss: stopVal === null,
        target_price: targetVal,
        clear_target_price: targetVal === null,
      });
      queryClient.setQueryData(["portfolio"], next);
      toast.ok(`已同步持仓止损(${stopVal ?? "无"}) / 止盈(${targetVal ?? "无"}) 并在K线图刷新`);
    } catch (err) {
      toast.error((err as Error).message || "更新持仓止损止盈失败");
    } finally {
      setSavingHoldingLevels(false);
    }
  };

  const handleQuickLevelFromChart = async (
    kind: "entry" | "stop_loss" | "target_price" | "alert_above" | "alert_below",
    price: number
  ) => {
    if (!data) return;
    const rounded = Number(price.toFixed(priceDigits));
    const pxStr = rounded.toFixed(priceDigits);

    // 画线联动「以损定仓」：同步入场/止损/目标价并即时反算手数与盈亏比
    if (kind === "entry" || kind === "stop_loss" || kind === "target_price") {
      const nextEntry = kind === "entry" ? pxStr : sizerEntry || (q?.price ? q.price.toFixed(priceDigits) : "");
      const nextStop = kind === "stop_loss" ? pxStr : sizerStop;
      const nextTarget = kind === "target_price" ? pxStr : sizerTarget;

      if (kind === "entry") setSizerEntry(pxStr);
      if (kind === "stop_loss") setSizerStop(pxStr);
      if (kind === "target_price") setSizerTarget(pxStr);

      const eNum = Number(nextEntry);
      const sNum = Number(nextStop);
      const tNum = nextTarget.trim() ? Number(nextTarget) : null;
      const capNum = Number(sizerCapital) || 500000;
      const riskNum = Number(sizerRiskPct) || 1.5;

      if (eNum > 0 && sNum > 0 && sNum < eNum) {
        api
          .calculatePositionSize({
            symbol: data.symbol,
            capital: capNum,
            risk_pct: riskNum,
            entry_price: eNum,
            stop_loss_price: sNum,
            target_price: tNum && tNum > eNum ? tNum : null,
            max_single_weight_pct: 25,
          })
          .then((res) => setSizerResult(res))
          .catch(() => {
            // ignore silent background recalc error
          });
      }

      if (kind === "entry") {
        toast.ok(`已将图上价位 ¥${pxStr} 填入「以损定仓」入场价`);
        return;
      }
      if (!matchedPosition) {
        toast.ok(
          `已将 ¥${pxStr} 填入「以损定仓」${kind === "stop_loss" ? "止损价" : "目标价"}并实时反算仓位`
        );
        return;
      }
      await handleSaveHoldingLevels(
        kind === "stop_loss"
          ? { stop: rounded, target: matchedPosition.target_price }
          : { stop: matchedPosition.stop_loss, target: rounded }
      );
      return;
    }
    try {
      const nextAbove = kind === "alert_above" ? rounded : matchedWatch?.alert_above ?? null;
      const nextBelow = kind === "alert_below" ? rounded : matchedWatch?.alert_below ?? null;
      if (watchlistId !== null) {
        await api.updateWatchlistAlerts(watchlistId, {
          alert_above: nextAbove,
          alert_below: nextBelow,
        });
      } else {
        await api.addWatchlist({
          symbol: data.symbol,
          name: data.name,
          group_name: "自选股",
          alert_above: nextAbove,
          alert_below: nextBelow,
        });
      }
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将图上价位 ${rounded} 设为${kind === "alert_above" ? "上破预警" : "下穿预警"}`);
    } catch (err) {
      toast.error((err as Error).message || "图上设预警失败");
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
          group_name: "自选股",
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
  return { symbol, navigate, period, setPeriod, adjust, setAdjust, overlay, setOverlay, subChart,
    setSubChart, subChart2, setSubChart2, showChipFlame, setShowChipFlame, splitView, setSplitView,
    secondaryPeriod, setSecondaryPeriod, tapeTab, setTapeTab, inspectorOpen, setInspectorOpen,
    inspectorTab, setInspectorTab, replayOpen, setReplayOpen, redlineOpen, setRedlineOpen,
    turnoverSymbol, setTurnoverSymbol,
    themeModalConcept, setThemeModalConcept, adoptingPlan, quickStopEdit, setQuickStopEdit,
    quickTargetEdit, setQuickTargetEdit, savingHoldingLevels, capitalEditedRef, sizerEditedRef,
    alertAbove, setAlertAbove, alertBelow, setAlertBelow, sizerCapital, setSizerCapital,
    sizerRiskPct, setSizerRiskPct, sizerEntry, setSizerEntry, sizerStop, setSizerStop,
    sizerTarget, setSizerTarget, debouncedChecklistParams, sizerError, sizerBusy, sizerResult,
    resetSizerResult, klineQuery, secondaryKlineQuery, ticksQuery, tradePlanQuery, data,
    isCurrentData, fundamentals, effectivePeriod, secondaryData, effectiveSecondaryPeriod,
    currentSymbol, canEditAlert, q, liveQuote, matchedWatch, matchedPosition, displayName,
    watchlistId, watchlistItems: watchlistQuery.data?.items || [], recentSecurities,
    handleForceSync, handleToggleWatchlist, handleSaveHoldingLevels, handleQuickLevelFromChart,
    handleSetPriceAlert, handleRunSizer, handleAddSizerToPortfolio, handleAdoptTradePlan,
    risk, priceDigits, pctCls, bias20, atr14, asksReversed, bids, maxObVol, upLimit, isAtLimitUp,
    sealAmountYuan, sealToAmountPct, sealToCircPct, resonance, riskSemanticColor,
  } as const;
}
