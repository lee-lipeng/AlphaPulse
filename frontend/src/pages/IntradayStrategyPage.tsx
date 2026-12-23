/**
 * 盘中实战策略台工作台（IntradayStrategyPage · v2.2 Phase 3）：
 * - 顶部：IntradayGateStatus 大盘红绿灯总闸门（进攻 / 结构分歧 / 退潮防守）+ 连亏/回撤冷静熔断横幅；
 * - 中段左主栏（8列）：7 大 A 股 T+1 实时策略切换器（被总闸门禁用的高风险策略置灰带锁但可点开查看原因）+ 信号明细表（含 VWAP 偏离微条、3m 涨速、关联龙头、止损价、一键跳转 K 线与以损定仓弹窗）；
 * - 中段右辅栏（4列）：主线题材五维共振作战矩阵（OPT-23）+ 打板封单衰减防炸雷达 & 本地持仓做 T 降本提醒（STRAT-06 / 07）；
 * - 底部：尾盘先手及盘中策略历史信号 T+1 兑现胜率闭环验证表。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Calculator,
  ChevronDown,
  ChevronUp,
  Lock,
  Radar,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  AutoRefreshControl,
  Button,
  DataState,
  MicroBar,
  NumberInput,
  PageHeader,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
  SortableTh,
  interactiveRowProps,
  useTableSort,
} from "../components/ui/primitives";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import {
  formatAmount,
  formatPct,
  formatPrice,
  formatSessionLabel,
  priceDigitsOf,
  trendClass,
} from "../lib/format";
import { validateSizerInput } from "../lib/validation";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { toast } from "../stores/toast";
import type {
  IntradayRegimeMode,
  IntradayStrategyId,
  IntradayStrategySignal,
  PositionSizeResult,
} from "../types/market";

type SignalSortField = "price" | "pct_chg" | "dist_vwap" | "ret_3m" | "confidence";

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

export function IntradayStrategyPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [activeStrategy, setActiveStrategy] = useState<IntradayStrategyId>("strat_01_leader_arb");
  const userPickedStrategyRef = useRef(false);
  const autoPickedStrategyRef = useRef(false);
  const [excludeSt, setExcludeSt] = useState(true);
  const [rightTab, setRightTab] = useState<"decay" | "t0">("decay");
  const [tiltCollapsed, setTiltCollapsed] = useState(false);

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

  const data = overviewQuery.data;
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
      const next = await api.upsertPortfolioPosition({
        symbol: sizerResult.symbol,
        shares: sizerResult.suggested_shares,
        avg_cost: sizerResult.entry_price,
        stop_loss: sizerResult.stop_loss_price,
        target_price: sizerResult.target_price,
        theme: sizerSignal.theme,
        thesis: `${sizerSignal.strategy_name} · ${sizerSignal.sub_tag}`,
      });
      queryClient.setQueryData(["portfolio"], next);
      toast.ok(
        `已写入模拟持仓：${sizerSignal.name} ${sizerResult.suggested_shares}股（止损 ${sizerResult.stop_loss_price}）`
      );
      setSizerSignal(null);
    } catch (err) {
      toast.error((err as Error).message || "写入模拟持仓失败");
    }
  };

  const modeMeta = gate ? MODE_META[gate.mode] : MODE_META.STRUCTURAL_DIVERGENCE;

  return (
    <div className="space-y-4">
      <PageHeader
        title="盘中买卖机会"
        meta={
          data
            ? `交易日：${data.trade_date} · 时段：${formatSessionLabel(data.gate.session)} · 刷新于 ${data.as_of.slice(11, 19)}（仅供参考，不自动下单）`
            : "大盘环境提示 + 七类 A 股盘中异动与低吸突破机会监测"
        }
      >
        <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted">
          <input
            type="checkbox"
            checked={excludeSt}
            onChange={(e) => setExcludeSt(e.target.checked)}
            className="accent-[var(--color-accent)]"
          />
          剔除ST
        </label>
        <AutoRefreshControl
          page="intraday"
          session={data?.gate.session}
          updatedAt={overviewQuery.dataUpdatedAt}
          isFetching={overviewQuery.isFetching}
          onRefresh={() => void overviewQuery.refetch()}
        />
      </PageHeader>

      {/* OPT-26：交易员日内回撤/连亏冷静熔断可折叠风控横幅 */}
      {tilt?.triggered && (
        <section
          role="alert"
          className="rounded-[3px] border bg-panel px-3.5 py-2 text-xs"
          style={{ borderColor: "var(--color-warn)" }}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-medium text-warn">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>交易员冷静熔断提醒（Tilt Circuit Breaker）</span>
            </div>
            <button
              type="button"
              onClick={() => setTiltCollapsed((v) => !v)}
              className="inline-flex items-center gap-1 text-muted hover:text-fg-strong"
            >
              {tiltCollapsed ? "展开" : "收起"}
              {tiltCollapsed ? <ChevronDown className="h-3 w-3" /> : <ChevronUp className="h-3 w-3" />}
            </button>
          </div>
          {!tiltCollapsed && (
            <p className="mt-1.5 leading-relaxed text-fg">{tilt.message}</p>
          )}
        </section>
      )}

      <DataState
        loading={overviewQuery.isLoading && !data}
        error={!data ? overviewQuery.error : null}
        onRetry={() => void overviewQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {/* UX-04：盘后/休市当日真实触发信号回放横幅 vs 未挂机收盘形态复盘说明 */}
        {data?.replay_mode && (
          <section
            className="panel flex flex-wrap items-center justify-between gap-2 border-l-2 px-3.5 py-2 text-xs"
            style={{ borderLeftColor: "var(--color-accent)" }}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="tag border-accent text-accent">当日盘后回放</span>
              <span className="font-medium text-fg-strong">
                已收盘 · 仅展示 {data.trade_date} 当天盘中真实触发信号（共{" "}
                {data.replay_timeline?.length ?? 0} 条）
              </span>
            </div>
            <span className="text-2xs text-faint">
              严格剔除跨日历史信号，下表核算「当日首触价 → 当日收盘价」真实日内涨跌
            </span>
          </section>
        )}
        {data?.eod_review_only && (
          <section
            className="panel flex flex-wrap items-center justify-between gap-2 border-l-2 px-3.5 py-2 text-xs"
            style={{ borderLeftColor: "var(--color-muted)" }}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="tag text-muted">收盘截面复盘</span>
              <span className="font-medium text-fg-strong">
                当前休市（最近交易日 {data.trade_date}）· 本机在 {data.trade_date} 盘中未运行实时归档
              </span>
            </div>
            <span className="text-2xs text-faint">
              下方展示 {data.trade_date} 收盘形态候选（无盘中触发时间与触发后涨幅）；过往交易日记录见底部「历史信号 T+1 兑现追踪」
            </span>
          </section>
        )}

        {/* 顶部横幅：GATE-01 盘中大盘环境红绿灯总闸门 */}
        {gate && (
          <section className="panel panel-hero overflow-hidden">
            <div
              className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-3.5 py-2.5"
              style={{ borderLeftWidth: 3, borderLeftColor: modeMeta.colorVar }}
            >
              <div className="flex flex-wrap items-center gap-2.5">
                <span
                  className="inline-flex items-center gap-1.5 rounded-[2px] border px-2 py-0.5 text-xs font-semibold"
                  style={{ borderColor: modeMeta.colorVar, color: modeMeta.colorVar }}
                >
                  {gate.mode === "OFFENSIVE" ? (
                    <ShieldCheck className="h-3.5 w-3.5" />
                  ) : (
                    <ShieldAlert className="h-3.5 w-3.5" />
                  )}
                  {modeMeta.label} · {modeMeta.badgeText}
                </span>
                <span className="num text-md font-semibold text-fg-strong">
                  总闸门 {gate.gate_score.toFixed(1)} / 100
                </span>
                <span className="tag num">建议总仓位上限 ≤ {gate.position_cap_pct}%</span>
              </div>
              <p className="text-xs text-muted">{gate.action_headline}</p>
            </div>
            <div className="grid grid-cols-2 gap-px bg-line @[580px]/main:grid-cols-3 @[960px]/main:grid-cols-6">
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">实时炸板率</div>
                <div
                  className={`num mt-0.5 text-md font-semibold ${
                    gate.broken_board_rate >= 35 ? "down" : gate.broken_board_rate <= 22 ? "up" : "text-fg-strong"
                  }`}
                >
                  {gate.broken_board_rate.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">上涨家数占比</div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.up_ratio - 50)}`}>
                  {gate.up_ratio.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">全市场中位数涨幅</div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.median_pct)}`}>
                  {formatPct(gate.median_pct)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">黄白线剪刀差</div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.yellow_white_diff)}`}>
                  {formatPct(gate.yellow_white_diff)}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">IM 年化基差</div>
                <div
                  className={`num mt-0.5 text-md font-semibold ${
                    gate.im_basis_annualized_pct != null
                      ? trendClass(gate.im_basis_annualized_pct)
                      : "text-faint"
                  }`}
                >
                  {gate.im_basis_annualized_pct != null
                    ? `${gate.im_basis_annualized_pct > 0 ? "+" : ""}${gate.im_basis_annualized_pct.toFixed(1)}%`
                    : "—"}
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2">
                <div className="text-2xs text-faint">
                  {gate.session === "post_market" || gate.session === "closed"
                    ? "全天成交 vs 5日均"
                    : "预计量能 vs 5日均"}
                </div>
                <div className={`num mt-0.5 text-md font-semibold ${trendClass(gate.volume_vs_ma5_pct)}`}>
                  {formatPct(gate.volume_vs_ma5_pct)}
                </div>
              </div>
            </div>
            {gate.derivatives_context &&
              (gate.derivatives_context.option_oi_pcr != null ||
                gate.derivatives_context.option_net_gex_yi != null ||
                gate.derivatives_context.cffex_im_net_chg != null ||
                gate.derivatives_context.notes.length > 0) && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas/80 px-3.5 py-1.5 text-2xs">
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="font-medium text-fg-strong">衍生品总闸门校准</span>
                    {gate.derivatives_context.option_oi_pcr != null && (
                      <span className="num text-muted">
                        期权持仓PCR{" "}
                        <strong className="text-fg">
                          {gate.derivatives_context.option_oi_pcr.toFixed(1)}%
                        </strong>
                      </span>
                    )}
                    {gate.derivatives_context.option_net_gex_yi != null && (
                      <span className="num text-muted">
                        Net GEX{" "}
                        <strong
                          className={
                            gate.derivatives_context.option_net_gex_yi >= 0
                              ? "text-up"
                              : "text-down"
                          }
                        >
                          {gate.derivatives_context.option_net_gex_yi >= 0 ? "+" : ""}
                          {gate.derivatives_context.option_net_gex_yi.toFixed(2)}亿
                        </strong>
                      </span>
                    )}
                    {gate.derivatives_context.cffex_im_net_chg != null && (
                      <span className="num text-muted">
                        中金所IM机构净变{" "}
                        <strong className={trendClass(gate.derivatives_context.cffex_im_net_chg)}>
                          {gate.derivatives_context.cffex_im_net_chg > 0 ? "+" : ""}
                          {Math.round(gate.derivatives_context.cffex_im_net_chg)}手
                        </strong>
                      </span>
                    )}
                    {gate.factors?.derivatives_adj != null && gate.factors.derivatives_adj !== 0 && (
                      <span
                        className={`num font-semibold ${
                          gate.factors.derivatives_adj > 0 ? "text-up" : "text-down"
                        }`}
                      >
                        闸门微调 {gate.factors.derivatives_adj > 0 ? "+" : ""}
                        {gate.factors.derivatives_adj.toFixed(1)}分
                      </span>
                    )}
                  </div>
                  {gate.derivatives_context.notes.length > 0 && (
                    <span className="text-warn">{gate.derivatives_context.notes[0]}</span>
                  )}
                </div>
              )}
            {(gate.global_macro_context || gate.event_guard) && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas/60 px-3.5 py-1.5 text-2xs">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="font-medium text-fg-strong">四层全球宏观 & 事件护栏</span>
                  {gate.global_macro_context?.quadrant && (
                    <span className="text-muted">
                      象限 <strong className="text-fg">{gate.global_macro_context.quadrant.split("（")[0]}</strong>
                    </span>
                  )}
                  {gate.global_macro_context?.real_10y_tips != null && (
                    <span className="num text-muted">
                      10Y TIPS <strong className="text-fg">{gate.global_macro_context.real_10y_tips.toFixed(2)}%</strong>
                    </span>
                  )}
                  {gate.global_macro_context?.vix != null && (
                    <span className="num text-muted">
                      VIX <strong className="text-fg">{gate.global_macro_context.vix.toFixed(1)}</strong>
                    </span>
                  )}
                  {gate.event_guard && (
                    <span
                      className={
                        gate.event_guard.level === "high_alert"
                          ? "font-medium text-danger"
                          : gate.event_guard.level === "elevated"
                            ? "text-warn"
                            : "text-ok"
                      }
                    >
                      {gate.event_guard.level_label}
                      {gate.event_guard.position_penalty_pct > 0
                        ? ` (-${gate.event_guard.position_penalty_pct}%仓)`
                        : ""}
                    </span>
                  )}
                  {gate.base_position_cap_pct != null &&
                    gate.base_position_cap_pct > gate.position_cap_pct && (
                      <span className="num font-semibold text-warn">
                        仓位上限 {gate.base_position_cap_pct}% → {gate.position_cap_pct}%
                      </span>
                    )}
                </div>
                {gate.global_macro_context?.notes?.[0] ? (
                  <span className="text-warn">{gate.global_macro_context.notes[0]}</span>
                ) : gate.event_guard?.reasons?.[0] ? (
                  <span className="text-muted">{gate.event_guard.reasons[0]}</span>
                ) : null}
              </div>
            )}
          </section>
        )}

        {/* 中段 8+4 布局（容器查询自适应，展开 AI 副驾时自动纵向堆叠避免表格挤压） */}
        <div className="grid grid-cols-1 gap-4 @[1080px]/main:grid-cols-12">
          {/* 左主栏 8 列 */}
          <div className="space-y-3 @[1080px]/main:col-span-8">
            {/* 7 大策略切换条（4+3 两行舒适排布保证策略全称清晰不截断；禁用策略置灰带锁仍可点开查看原因） */}
            <section className="panel p-2.5">
              <div className="grid grid-cols-2 gap-1.5 @[560px]/main:grid-cols-3 @[860px]/main:grid-cols-4">
                {tabs.map((t) => {
                  const selected = t.strategy_id === activeStrategy;
                  return (
                    <button
                      key={t.strategy_id}
                      type="button"
                      onClick={() => {
                        userPickedStrategyRef.current = true;
                        setActiveStrategy(t.strategy_id);
                      }}
                      title={t.lock_reason || t.summary}
                      className={`flex flex-col justify-between rounded-[2px] border px-2.5 py-2 text-left transition-colors ${
                        selected
                          ? "border-accent bg-raised text-fg-strong"
                          : "border-line bg-canvas/50 text-muted hover:border-line-strong hover:text-fg"
                      } ${!t.allowed ? "opacity-65" : ""}`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="text-xs font-semibold leading-snug">{t.name}</span>
                        {!t.allowed && <Lock className="h-3 w-3 shrink-0 text-warn" />}
                      </div>
                      <div className="mt-1 flex items-center justify-between text-2xs">
                        <span className="truncate text-faint">{t.window.split(" ")[0]}</span>
                        <span className="num font-semibold text-accent">{t.signal_count}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
              {activeTabMeta && (
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-xs">
                  <div className="text-muted">
                    <strong className="text-fg-strong">{activeTabMeta.name}</strong>
                    <span className="mx-1.5 text-faint">·</span>
                    <span>{activeTabMeta.summary}</span>
                  </div>
                  <span className="num text-2xs text-faint">窗口：{activeTabMeta.window}</span>
                </div>
              )}
              {activeTabMeta && activeTabMeta.lock_reason && (
                <div className="mt-1.5 flex items-center gap-1.5 rounded-[2px] border border-[var(--color-warn)] bg-canvas px-2.5 py-1 text-xs text-warn">
                  <Lock className="h-3 w-3 shrink-0" />
                  <span>{activeTabMeta.lock_reason}</span>
                </div>
              )}
            </section>

            {/* 策略实时信号明细表 */}
            <section className="panel min-h-[320px]">
              <div className="panel-head">
                <span className="panel-title">
                  {activeTabMeta?.name || "策略实时信号"}
                </span>
                <span className="num panel-meta">
                  {data?.eod_review_only
                    ? `${data.trade_date} 收盘候选 ${activeSignals.length} 只`
                    : data?.replay_mode
                      ? `${data.trade_date} 当日触发 ${activeSignals.length} 只`
                      : `当日实时命中 ${activeSignals.length} 只`}
                  {activeStrategy === "strat_05_tail_t1" && data?.tail_t1_stats
                    ? ` · 近20日 T+1 收盘胜率 ${data.tail_t1_stats.t1_close_win_rate.toFixed(1)}% / 冲高均值 ${formatPct(data.tail_t1_stats.avg_t1_high_ret_pct)}`
                    : ""}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>首触 / 标的</th>
                      <th>子标签 / 锚定龙头</th>
                      <SortableTh
                        label="现价 / 涨幅"
                        field="pct_chg"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <SortableTh
                        label="VWAP 偏离"
                        field="dist_vwap"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <SortableTh
                        label="3m涨速 / 爆量"
                        field="ret_3m"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <th className="text-right">硬止损位</th>
                      <SortableTh
                        label="置信分"
                        field="confidence"
                        activeKey={sortKey}
                        direction={sortDir}
                        onToggle={toggleSort}
                      />
                      <th className="sticky right-0 z-10 border-l border-line bg-panel text-right">
                        风控联动
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {sortedRows.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="py-10 text-center text-xs text-faint">
                          {activeTabMeta?.lock_reason
                            ? `当前无有效触发（${activeTabMeta.lock_reason}）`
                            : "当前暂无同时满足日线底座、分时 VWAP 与排雷绿灯的实时信号。"}
                        </td>
                      </tr>
                    ) : (
                      sortedRows.map((sig) => {
                        const digits = priceDigitsOf(sig.symbol);
                        return (
                          <tr
                            key={sig.signal_id}
                            {...interactiveRowProps(() =>
                              navigate(`/technical/${encodeURIComponent(sig.symbol)}`)
                            )}
                            className="group cursor-pointer"
                          >
                            <td className="min-w-[180px] max-w-[240px]">
                              <div className="flex items-center gap-1.5 whitespace-nowrap">
                                <span className="num text-2xs text-faint">{sig.triggered_at}</span>
                                <span className="font-medium text-fg-strong">{sig.name}</span>
                                <span className="num text-2xs text-muted">{sig.symbol}</span>
                              </div>
                              <div
                                className="mt-0.5 line-clamp-2 text-2xs leading-snug text-faint"
                                title={sig.reasons.join("；")}
                              >
                                {sig.theme} · {sig.reasons[0] || sig.entry_zone}
                              </div>
                            </td>
                            <td className="max-w-[155px]">
                              <div className="flex items-center gap-1">
                                <span
                                  className="tag text-2xs"
                                  style={{
                                    borderColor:
                                      sig.risk_level === "yellow"
                                        ? "var(--color-warn)"
                                        : "var(--color-accent)",
                                    color:
                                      sig.risk_level === "yellow"
                                        ? "var(--color-warn)"
                                        : "var(--color-accent)",
                                  }}
                                >
                                  {sig.sub_tag}
                                </span>
                              </div>
                              {sig.linked_leader && (
                                <div className="mt-0.5 truncate text-2xs text-muted" title={sig.linked_leader}>
                                  锚：{sig.linked_leader}
                                </div>
                              )}
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <div className="text-fg">
                                {data?.replay_mode && sig.close_price != null ? (
                                  <>
                                    <span className="text-2xs text-muted" title="当日首次触发价">
                                      触 {formatPrice(sig.trigger_price ?? sig.price, digits)}
                                    </span>
                                    <span className="mx-1 text-2xs text-faint">→</span>
                                    <span>收 {formatPrice(sig.close_price, digits)}</span>
                                  </>
                                ) : sig.trigger_price != null && sig.trigger_price !== sig.price ? (
                                  <>
                                    <span>{formatPrice(sig.price, digits)}</span>
                                    <span className="ml-1 text-2xs text-faint" title="当日首次触发价">
                                      (触 {formatPrice(sig.trigger_price, digits)})
                                    </span>
                                  </>
                                ) : (
                                  formatPrice(sig.price, digits)
                                )}
                              </div>
                              <div
                                className={`text-2xs font-medium ${trendClass(
                                  sig.post_trigger_pnl_pct != null
                                    ? sig.post_trigger_pnl_pct
                                    : sig.pct_chg
                                )}`}
                              >
                                {sig.post_trigger_pnl_pct != null
                                  ? `触发后 ${formatPct(sig.post_trigger_pnl_pct)} (日 ${formatPct(sig.pct_chg)})`
                                  : `当日 ${formatPct(sig.pct_chg)}`}
                              </div>
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <MicroBar
                                value={Math.min(4, Math.abs(sig.dist_vwap_pct))}
                                max={4}
                                tone={sig.dist_vwap_pct >= 0 ? "up" : "down"}
                              >
                                <span className={trendClass(sig.dist_vwap_pct)}>
                                  {formatPct(sig.dist_vwap_pct)}
                                </span>
                              </MicroBar>
                              <div className="text-2xs text-faint">均 {formatPrice(sig.vwap, digits)}</div>
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <div className={trendClass(sig.ret_3m)}>{formatPct(sig.ret_3m)}</div>
                              <div className="text-2xs text-faint">{sig.vol_burst_3m.toFixed(1)}x 量</div>
                            </td>
                            <td
                              className="num whitespace-nowrap text-right text-xs text-warn"
                              title={sig.stop_rule}
                            >
                              {sig.stop_loss_price != null
                                ? formatPrice(sig.stop_loss_price, digits)
                                : "—"}
                            </td>
                            <td className="num whitespace-nowrap text-right font-semibold text-accent">
                              <MicroBar value={sig.confidence_score} max={100} tone="accent">
                                {sig.confidence_score.toFixed(0)}
                              </MicroBar>
                            </td>
                            <td
                              className="sticky right-0 z-10 border-l border-line whitespace-nowrap bg-panel text-right group-hover:bg-raised"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <div className="inline-flex items-center justify-end gap-1">
                                <button
                                  type="button"
                                  onClick={() =>
                                    openLinkage({ concept: sig.theme, symbol: sig.symbol })
                                  }
                                  className="inline-flex items-center gap-0.5 rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs font-medium text-fg transition-colors hover:border-accent hover:text-accent"
                                  title="打开同板块前排/中军/20cm同步分时对比与防诱多诊断"
                                >
                                  <Radar className="h-3 w-3" />
                                  联动
                                </button>
                                <button
                                  type="button"
                                  onClick={() => openSizerModal(sig)}
                                  className="inline-flex items-center gap-0.5 rounded-[2px] border border-accent bg-canvas px-1.5 py-0.5 text-2xs font-medium text-accent transition-colors hover:bg-raised"
                                  title="打开以损定仓头寸测算弹窗"
                                >
                                  <Calculator className="h-3 w-3" />
                                  定仓
                                </button>
                                <QuickSymActions symbol={sig.symbol} alwaysVisible />
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          {/* 右辅栏 4 列：上半区主线五维矩阵 + 下半区防炸雷达与持仓做 T */}
          <div className="space-y-4 @[1080px]/main:col-span-4">
            {/* 主线题材五维共振作战矩阵（OPT-23） */}
            <section className="panel">
              <div className="panel-head">
                <span className="panel-title">主线题材五维共振矩阵</span>
                <span className="panel-meta">热度 · 高标 · 前排 · 20cm · 中军</span>
              </div>
              <div className="divide-y divide-line">
                {(data?.theme_matrix || []).length === 0 ? (
                  <div className="px-3.5 py-8 text-center text-xs text-faint">
                    暂无形成 2 家以上涨停共振的主线题材
                  </div>
                ) : (
                  (data?.theme_matrix || []).map((tm) => (
                    <div key={tm.theme} className="space-y-1.5 px-3 py-2.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              openLinkage({
                                concept: tm.theme,
                                symbol: tm.space_leader.symbol,
                              })
                            }
                            className="font-semibold text-fg-strong hover:text-accent hover:underline"
                            title="点击展开该主线五类角色同屏分时对比与防诱多诊断"
                          >
                            {tm.theme}
                          </button>
                          <span className="tag num text-2xs">涨停 {tm.limit_up_count}</span>
                          <span className="tag num text-2xs text-accent">{tm.max_board}板高度</span>
                          {tm.lifecycle_stage && (
                            <span
                              className={`tag text-2xs ${
                                tm.lifecycle_tone === "danger"
                                  ? "border-[var(--color-danger)] text-danger"
                                  : tm.lifecycle_tone === "warn"
                                    ? "border-[var(--color-warn)] text-warn"
                                    : tm.lifecycle_tone === "up"
                                      ? "border-[var(--color-up)] up"
                                      : "border-accent text-accent"
                              }`}
                              title={tm.lifecycle_action || ""}
                            >
                              {tm.lifecycle_stage}
                            </span>
                          )}
                        </div>
                        <span className="num text-2xs text-muted">
                          热度 <strong className="text-accent">{tm.heat_score.toFixed(0)}</strong>
                          {tm.main_net_inflow !== 0 && (
                            <span className={`ml-1.5 ${trendClass(tm.main_net_inflow)}`}>
                              {formatAmount(tm.main_net_inflow)}
                            </span>
                          )}
                        </span>
                      </div>
                      {tm.lifecycle_action && (
                        <div className="text-2xs leading-snug text-faint">
                          战术：{tm.lifecycle_action}
                        </div>
                      )}
                      <div className="flex flex-wrap items-center gap-1.5 text-2xs">
                        <button
                          type="button"
                          onClick={() =>
                            navigate(`/technical/${encodeURIComponent(tm.fast_leader.symbol)}`)
                          }
                          className="rounded-[2px] border border-[var(--color-up)] bg-canvas px-1.5 py-0.5 text-fg hover:border-accent"
                        >
                          前排 {tm.fast_leader.name} ({tm.space_leader.boards}板·封
                          {tm.fast_leader.seal_amount_yi.toFixed(1)}亿)
                        </button>
                        {tm.pioneer_20cm && (
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/technical/${encodeURIComponent(tm.pioneer_20cm!.symbol)}`)
                            }
                            className="rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-fg hover:border-accent"
                          >
                            20cm {tm.pioneer_20cm.name}{" "}
                            <span className={trendClass(tm.pioneer_20cm.pct_chg)}>
                              {formatPct(tm.pioneer_20cm.pct_chg)}
                            </span>
                          </button>
                        )}
                        {tm.capacity_core && (
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/technical/${encodeURIComponent(tm.capacity_core!.symbol)}`)
                            }
                            className="rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-fg hover:border-accent"
                          >
                            中军 {tm.capacity_core.name}{" "}
                            <span className={trendClass(tm.capacity_core.pct_chg)}>
                              {formatPct(tm.capacity_core.pct_chg)}
                            </span>
                          </button>
                        )}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </section>

            {/* 防炸撤单雷达 & 本地持仓做 T 提醒（STRAT-06 / STRAT-07） */}
            <section className="panel">
              <div className="panel-head flex-wrap gap-2 py-1.5">
                <span className="panel-title">防炸与持仓做 T</span>
                <Segmented<"decay" | "t0">
                  size="sm"
                  ariaLabel="盘中风控辅助视图"
                  value={rightTab}
                  onChange={setRightTab}
                  options={[
                    { value: "decay", label: `封单防炸 (${data?.seal_decay_radar.length ?? 0})` },
                    { value: "t0", label: `持仓做T (${data?.holding_t_signals.length ?? 0})` },
                  ]}
                />
              </div>
              {rightTab === "decay" ? (
                <div className="divide-y divide-line">
                  {(data?.seal_decay_radar || []).length === 0 ? (
                    <div className="px-3.5 py-7 text-center text-xs text-faint">
                      当前已封死涨停标的封单稳定，暂无 1 分钟骤降 ≥45% 或薄封单预警。
                    </div>
                  ) : (
                    (data?.seal_decay_radar || []).map((al) => (
                      <div
                        key={al.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(al.symbol)}`)
                        )}
                        className="cursor-pointer px-3 py-2 text-xs hover:bg-raised"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-fg-strong">{al.name}</span>
                            <span className="num text-2xs text-faint">{al.symbol}</span>
                            {(al.is_held || al.is_watched) && (
                              <span
                                className="tag text-2xs"
                                style={{
                                  borderColor: "var(--color-danger)",
                                  color: "var(--color-danger)",
                                }}
                              >
                                {al.is_held ? "持仓" : "自选"}
                              </span>
                            )}
                          </div>
                          <span className="num text-2xs text-faint">{al.triggered_at}</span>
                        </div>
                        <div
                          className="mt-1 text-2xs font-medium"
                          style={{
                            color:
                              al.severity === "critical"
                                ? "var(--color-danger)"
                                : "var(--color-warn)",
                          }}
                        >
                          {al.alert_label}
                        </div>
                        <div className="num mt-0.5 flex items-center justify-between text-2xs text-muted">
                          <span>封单 {formatAmount(al.seal_amount)}</span>
                          <span>封流 {al.seal_to_circ_pct.toFixed(2)}%</span>
                          <span className={trendClass(al.seal_delta_1m_pct)}>
                            1m变化 {formatPct(al.seal_delta_1m_pct)}
                          </span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              ) : (
                <div className="divide-y divide-line">
                  {(data?.holding_t_signals || []).length === 0 ? (
                    <div className="px-3.5 py-7 text-center text-xs text-faint">
                      本地模拟持仓暂无偏离 VWAP 扣除摩擦后净空间 ≥1.2% 的正 T / 倒 T 机会。
                    </div>
                  ) : (
                    (data?.holding_t_signals || []).map((sig) => (
                      <div
                        key={sig.signal_id}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(sig.symbol)}`)
                        )}
                        className="cursor-pointer px-3 py-2 text-xs hover:bg-raised"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <span className="font-semibold text-fg-strong">{sig.name}</span>
                            <span className="tag text-2xs text-accent">{sig.sub_tag}</span>
                          </div>
                          <span className={`num font-medium ${trendClass(sig.dist_vwap_pct)}`}>
                            偏离VWAP {formatPct(sig.dist_vwap_pct)}
                          </span>
                        </div>
                        <p className="mt-1 text-2xs leading-relaxed text-muted">{sig.stop_rule}</p>
                      </div>
                    ))
                  )}
                </div>
              )}
            </section>
          </div>
        </div>

        {/* 底部：历史信号 T+1 兑现闭环追踪表 */}
        {historyQuery.data && historyQuery.data.items.length > 0 && (
          <section className="panel">
            <div className="panel-head">
              <span className="panel-title">盘中策略历史信号 T+1 兑现追踪</span>
              <span className="num panel-meta">
                已结算 {historyQuery.data.stats.realized_count} / {historyQuery.data.stats.total_signals} 笔 ·
                次日收盘胜率 {historyQuery.data.stats.t1_close_win_rate.toFixed(1)}% ·
                次日最高冲高均值 {formatPct(historyQuery.data.stats.avg_t1_high_ret_pct)}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>触发日期</th>
                    <th>策略 / 子标签</th>
                    <th>标的</th>
                    <th className="text-right">触发价</th>
                    <th className="text-right">T+1 开盘%</th>
                    <th className="text-right">T+1 最高%</th>
                    <th className="text-right">T+1 收盘%</th>
                  </tr>
                </thead>
                <tbody>
                  {historyQuery.data.items.slice(0, 12).map((h) => (
                    <tr
                      key={h.signal_id}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(h.symbol)}`)
                      )}
                      className="cursor-pointer"
                    >
                      <td className="num whitespace-nowrap text-xs text-muted">
                        {h.trade_date} {h.triggered_at}
                      </td>
                      <td className="whitespace-nowrap text-xs">
                        {h.strategy_name} <span className="text-faint">· {h.sub_tag}</span>
                      </td>
                      <td className="whitespace-nowrap font-medium text-fg-strong">
                        {h.name} <span className="num text-2xs text-faint">{h.symbol}</span>
                      </td>
                      <td className="num text-right">{formatPrice(h.trigger_price)}</td>
                      <td className={`num text-right ${trendClass(h.t1_open_ret_pct)}`}>
                        {formatPct(h.t1_open_ret_pct)}
                      </td>
                      <td className={`num text-right ${trendClass(h.t1_high_ret_pct)}`}>
                        {formatPct(h.t1_high_ret_pct)}
                      </td>
                      <td className={`num text-right font-medium ${trendClass(h.t1_close_ret_pct)}`}>
                        {formatPct(h.t1_close_ret_pct)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </DataState>

      {/* 一键「以损定仓」测算弹窗 */}
      {sizerSignal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="sizer-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => setSizerSignal(null)}
        >
          <section
            className="panel w-full max-w-md overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="panel-head">
              <span id="sizer-modal-title" className="panel-title">
                以损定仓测算 · {sizerSignal.name} ({sizerSignal.symbol})
              </span>
              <button
                type="button"
                onClick={() => setSizerSignal(null)}
                aria-label="关闭以损定仓弹窗"
                className="text-faint hover:text-fg-strong"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={(e) => void handleRunSizer(e)} className="space-y-3 p-3.5 text-xs">
              <div className="rounded-[2px] border border-line bg-canvas px-2.5 py-1.5 text-2xs text-muted">
                止损纪律：{sizerSignal.stop_rule}
              </div>
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-1">
                  <span className="text-faint">账户总本金 (元)</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerCapital}
                    onChange={setSizerCapital}
                    step={50000}
                    precision={0}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-faint">单笔最大风险 (%)</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerRiskPct}
                    onChange={setSizerRiskPct}
                    step={0.5}
                    precision={1}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-faint">参考入场价</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerEntry}
                    onChange={setSizerEntry}
                    step={0.1}
                    precision={priceDigitsOf(sizerSignal.symbol)}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-faint">硬止损价</span>
                  <NumberInput
                    controlSize="sm"
                    value={sizerStop}
                    onChange={setSizerStop}
                    step={0.1}
                    precision={priceDigitsOf(sizerSignal.symbol)}
                  />
                </label>
              </div>
              <label className="block space-y-1">
                <span className="text-faint">参考目标价（可选，核算赔率）</span>
                <NumberInput
                  controlSize="sm"
                  value={sizerTarget}
                  onChange={setSizerTarget}
                  step={0.1}
                  precision={priceDigitsOf(sizerSignal.symbol)}
                />
              </label>
              {sizerError && <div className="text-danger">{sizerError}</div>}
              <div className="flex items-center justify-end gap-2 pt-1">
                <Button type="button" size="sm" onClick={() => setSizerSignal(null)}>
                  取消
                </Button>
                <Button type="submit" size="sm" variant="primary" loading={sizerBusy}>
                  计算建议股数
                </Button>
              </div>
              {sizerResult && (
                <div className="space-y-2 rounded-[2px] border border-line bg-canvas p-2.5">
                  <div className="num flex items-center justify-between">
                    <span className="text-muted">建议开仓股数 ({sizerResult.lot_rule})</span>
                    <strong className="text-md text-accent">
                      {sizerResult.suggested_shares} 股 ({sizerResult.position_weight_pct.toFixed(1)}%)
                    </strong>
                  </div>
                  <div className="num flex items-center justify-between text-2xs text-muted">
                    <span>预计市值 {formatAmount(sizerResult.position_value)}</span>
                    <span>最大亏损 {formatAmount(sizerResult.actual_max_loss_yuan)}</span>
                    <span>
                      盈亏比{" "}
                      {sizerResult.risk_reward_ratio != null
                        ? `${sizerResult.risk_reward_ratio}:1`
                        : "—"}
                    </span>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    onClick={() => void handleSaveSizerToPortfolio()}
                    className="w-full justify-center"
                  >
                    记入本地模拟持仓（含止损红线）
                  </Button>
                </div>
              )}
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
