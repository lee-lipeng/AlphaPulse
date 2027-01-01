import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTableSort } from "../components/ui/primitives";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { refreshWatchlistAfterWrite } from "../lib/queryClient";
import { priceDigitsOf } from "../lib/format";
import { validateSizerInput } from "../lib/validation";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { useQuickPeek } from "../stores/quickPeek";
import { toast } from "../stores/toast";
import type {
  IntradayRegimeMode,
  IntradayStrategyId,
  IntradayStrategySignal,
  PositionSizeResult,
} from "../types/market";

type SignalSortField = "price" | "pct_chg" | "dist_vwap" | "ret_3m" | "turnover" | "confidence";

const MODE_META: Record<
  IntradayRegimeMode,
  { label: string; colorVar: string; badgeText: string }
> = {
  OFFENSIVE: {
    label: "主升进攻局",
    colorVar: "var(--color-up)",
    badgeText: "全策略开放",
  },
  STRUCTURAL_DIVERGENCE: {
    label: "结构分歧局",
    colorVar: "var(--color-warn)",
    badgeText: "屏蔽追高打板",
  },
  DEFENSIVE_FREEZE: {
    label: "退潮防守局",
    colorVar: "var(--color-down)",
    badgeText: "冻结新开仓",
  },
};

export { type SignalSortField, MODE_META };

export function useIntradayStrategyPageState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const openPeek = useQuickPeek((s) => s.openPeek);

  const [activeStrategy, setActiveStrategy] = useState<IntradayStrategyId>("strat_01_leader_arb");
  const userPickedStrategyRef = useRef(false);
  const autoPickedStrategyRef = useRef(false);
  const [excludeSt, setExcludeSt] = useState(true);
  const [rightTab, setRightTab] = useState<"decay" | "t0">("decay");
  const [tiltCollapsed, setTiltCollapsed] = useState(false);

  // 盘中临盘覆写总控条与黑名单状态（v5.0）
  const [overrideVwap, setOverrideVwap] = useState("");
  const [overrideConf, setOverrideConf] = useState("");
  const [overrideBusy, setOverrideBusy] = useState(false);
  const [showBlacklist, setShowBlacklist] = useState(false);

  // 一键「以损定仓」弹窗状态
  const [sizerSignal, setSizerSignal] = useState<IntradayStrategySignal | null>(null);
  const [sizerCapital, setSizerCapital] = useState("500000");
  const [sizerRiskPct, setSizerRiskPct] = useState("1.5");
  const [sizerEntry, setSizerEntry] = useState("");
  const [sizerStop, setSizerStop] = useState("");
  const [sizerTarget, setSizerTarget] = useState("");
  const [sizerError, setSizerError] = useState<string | null>(null);
  const [sizerBusy, setSizerBusy] = useState(false);
  const [sizerResult, setSizerResult] = useState<PositionSizeResult | null>(null);

  const policy = useRefreshPolicy("intraday");
  const overviewQuery = useQuery({
    queryKey: ["intraday-overview", excludeSt],
    queryFn: ({ signal }) => api.getIntradayOverview(undefined, excludeSt, { signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const historyQuery = useQuery({
    queryKey: ["intraday-signal-history"],
    queryFn: ({ signal }) => api.getIntradaySignalHistory(undefined, 20, { signal }),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });

  const blacklistQuery = useQuery({
    queryKey: ["intraday-blacklist"],
    queryFn: ({ signal }) => api.listBlacklist({ signal }),
    staleTime: 30_000,
  });

  const data = overviewQuery.data;
  const liveOverride = data?.live_override;
  const blacklistItems = blacklistQuery.data?.items || [];

  useEffect(() => {
    if (!liveOverride) return;
    setOverrideVwap(
      liveOverride.max_dist_vwap_override != null ? String(liveOverride.max_dist_vwap_override) : ""
    );
    setOverrideConf(
      liveOverride.min_confidence_override != null ? String(liveOverride.min_confidence_override) : ""
    );
  }, [liveOverride?.max_dist_vwap_override, liveOverride?.min_confidence_override]);

  const handlePatchOverride = async (
    patch: Parameters<typeof api.updateIntradayOverride>[0],
    msg?: string
  ) => {
    setOverrideBusy(true);
    try {
      await api.updateIntradayOverride({
        gate_mode_override: liveOverride?.gate_mode_override ?? "auto",
        ignore_vix_discount: liveOverride?.ignore_vix_discount ?? false,
        unlock_strategies: liveOverride?.unlock_strategies ?? false,
        max_dist_vwap_override: liveOverride?.max_dist_vwap_override ?? null,
        min_confidence_override: liveOverride?.min_confidence_override ?? null,
        ...patch,
      });
      await queryClient.invalidateQueries({ queryKey: ["intraday-overview"] });
      toast.ok(msg || "盘中临盘参数已实时生效");
    } catch (err) {
      toast.error((err as Error).message || "更新盘中临盘覆写失败");
    } finally {
      setOverrideBusy(false);
    }
  };

  const handleResetOverride = async () => {
    setOverrideBusy(true);
    try {
      await api.resetIntradayOverride();
      setOverrideVwap("");
      setOverrideConf("");
      await queryClient.invalidateQueries({ queryKey: ["intraday-overview"] });
      toast.ok("已恢复盘中模型默认闸门与阈值");
    } catch (err) {
      toast.error((err as Error).message || "复位失败");
    } finally {
      setOverrideBusy(false);
    }
  };

  const handleSignalAction = async (
    sig: IntradayStrategySignal,
    action: "ignored" | "entered" | "clear" | "blacklisted"
  ) => {
    try {
      await api.actOnIntradaySignal(sig.signal_id, {
        symbol: sig.symbol,
        name: sig.name,
        action,
        blacklist_days: action === "blacklisted" ? 3 : undefined,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["intraday-overview"] }),
        queryClient.invalidateQueries({ queryKey: ["intraday-blacklist"] }),
      ]);
      const msgMap: Record<typeof action, string> = {
        entered: `已标记「${sig.name}」为已上车`,
        ignored: `已忽略「${sig.name}」本次信号`,
        clear: `已清除「${sig.name}」信号标记`,
        blacklisted: `已将「${sig.name}」加入 3 日交易黑名单`,
      };
      toast.ok(msgMap[action]);
    } catch (err) {
      toast.error((err as Error).message || "信号操作失败");
    }
  };

  const handleRemoveBlacklist = async (sym: string, name?: string) => {
    try {
      await api.removeBlacklist(sym);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["intraday-blacklist"] }),
        queryClient.invalidateQueries({ queryKey: ["intraday-overview"] }),
      ]);
      toast.ok(`已将 ${name || sym} 移出黑名单`);
    } catch (err) {
      toast.error((err as Error).message || "移出黑名单失败");
    }
  };
  const gate = data?.gate;
  const tilt = data?.tilt_alert;
  const tabs = data?.strategy_tabs || [];
  const activeTabMeta = tabs.find((t) => t.strategy_id === activeStrategy);
  const activeSignals = data?.signals_by_strategy?.[activeStrategy] || [];

  // 首次拿到盘中数据时，若用户未手动切 Tab 且默认策略无实时信号，自动切到首个有信号的策略 Tab
  useEffect(() => {
    if (userPickedStrategyRef.current || autoPickedStrategyRef.current || !data) return;
    autoPickedStrategyRef.current = true;
    const currentSignals = data.signals_by_strategy?.[activeStrategy] || [];
    if (currentSignals.length > 0) return;
    const firstWithSignals = (data.strategy_tabs || []).find(
      (t) => (data.signals_by_strategy?.[t.strategy_id]?.length || 0) > 0
    );
    if (firstWithSignals && firstWithSignals.strategy_id !== activeStrategy) {
      setActiveStrategy(firstWithSignals.strategy_id);
    }
  }, [data, activeStrategy]);

  const extractors = useMemo<
    Record<SignalSortField, (r: IntradayStrategySignal) => number | null | undefined>
  >(
    () => ({
      price: (r) => r.price,
      pct_chg: (r) => r.pct_chg,
      dist_vwap: (r) => r.dist_vwap_pct,
      ret_3m: (r) => r.ret_3m,
      turnover: (r) => r.turnover_rate,
      confidence: (r) => r.confidence_score,
    }),
    []
  );

  const { sortedRows, sortKey, sortDir, toggleSort } = useTableSort<
    IntradayStrategySignal,
    SignalSortField
  >(activeSignals, extractors, "confidence", "desc", `intraday-${activeStrategy}`);

  const openSizerModal = (sig: IntradayStrategySignal) => {
    const digits = priceDigitsOf(sig.symbol);
    const stopPx = sig.stop_loss_price ?? Number((sig.price * 0.96).toFixed(digits));
    const targetPx = Number((sig.price * 1.08).toFixed(digits));
    setSizerSignal(sig);
    setSizerEntry(sig.price.toFixed(digits));
    setSizerStop(stopPx.toFixed(digits));
    setSizerTarget(targetPx.toFixed(digits));
    setSizerError(null);
    setSizerResult(null);
  };

  // 以损定仓弹窗支持 Esc 一键关闭
  useEffect(() => {
    if (!sizerSignal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSizerSignal(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sizerSignal]);

  const handleRunSizer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sizerSignal) return;
    const errMsg = validateSizerInput({
      capital: sizerCapital,
      riskPct: sizerRiskPct,
      entry: sizerEntry,
      stop: sizerStop,
      target: sizerTarget,
    });
    setSizerError(errMsg);
    if (errMsg) return;

    setSizerBusy(true);
    try {
      const res = await api.calculatePositionSize({
        capital: Number(sizerCapital),
        risk_pct: Number(sizerRiskPct),
        symbol: sizerSignal.symbol,
        entry_price: Number(sizerEntry),
        stop_loss_price: Number(sizerStop),
        target_price: sizerTarget.trim() ? Number(sizerTarget) : null,
      });
      setSizerResult(res);
    } catch (err) {
      toast.error((err as Error).message || "头寸测算失败");
    } finally {
      setSizerBusy(false);
    }
  };

  const handleSaveSizerToPortfolio = async () => {
    if (!sizerResult || sizerResult.suggested_shares <= 0 || !sizerSignal) return;
    try {
      await api.adoptTradePlan({
        symbol: sizerResult.symbol,
        entry_price: sizerResult.entry_price,
        stop_loss: sizerResult.stop_loss_price,
        target_price: sizerResult.target_price,
        shares: sizerResult.suggested_shares,
        thesis: `${sizerSignal.strategy_name} · ${sizerSignal.sub_tag}`,
        strategy_tag: sizerSignal.strategy_name,
        add_to_watchlist: true,
        add_to_portfolio: true,
        record_journal: true,
      });
      await api.actOnIntradaySignal(sizerSignal.signal_id, {
        symbol: sizerSignal.symbol,
        name: sizerSignal.name,
        action: "entered",
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["portfolio"] }),
        refreshWatchlistAfterWrite(queryClient),
        queryClient.invalidateQueries({ queryKey: ["intraday-overview"] }),
      ]);
      toast.ok(
        `已写入模拟持仓+自选预警+日志：${sizerSignal.name} ${sizerResult.suggested_shares}股（止损 ${sizerResult.stop_loss_price}）`
      );
      setSizerSignal(null);
    } catch (err) {
      toast.error((err as Error).message || "写入模拟持仓失败");
    }
  };

  const modeMeta = gate ? MODE_META[gate.mode] : MODE_META.STRUCTURAL_DIVERGENCE;
  return { navigate, openLinkage, openPeek, activeStrategy, setActiveStrategy, userPickedStrategyRef,
    excludeSt, setExcludeSt, rightTab, setRightTab, tiltCollapsed, setTiltCollapsed, overrideVwap,
    setOverrideVwap, overrideConf, setOverrideConf, overrideBusy, showBlacklist, setShowBlacklist,
    sizerSignal, setSizerSignal, sizerCapital, setSizerCapital, sizerRiskPct, setSizerRiskPct,
    sizerEntry, setSizerEntry, sizerStop, setSizerStop, sizerTarget, setSizerTarget, sizerError,
    sizerBusy, sizerResult, overviewQuery, historyQuery, data, liveOverride, blacklistItems,
    handlePatchOverride, handleResetOverride, handleSignalAction, handleRemoveBlacklist,
    gate, tilt, tabs, activeTabMeta, activeSignals, sortedRows, sortKey, sortDir, toggleSort,
    openSizerModal, handleRunSizer, handleSaveSizerToPortfolio, modeMeta,
  } as const;
}
