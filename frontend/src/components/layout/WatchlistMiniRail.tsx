/**
 * 全局可收起「自选与持仓交互盯盘窄边栏（WatchlistMiniRail · v4.0）」：
 * - 快捷键 `]` 秒开/收起，内置行内「+ 快捷添加自选」，无需跳转全景页即可维护观察池；
 * - 完整键盘可聚焦与触控可见速览按钮，持仓条目实时展示止损距离红灯警告。
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, ArrowUpDown, Bot, Calculator, Eye, RefreshCw, ShieldAlert, X, Zap } from "lucide-react";
import { useBatchIntradayCurves } from "../../hooks/useBatchIntradayCurves";
import { preferSocketQuote, useMarketSocket } from "../../hooks/useMarketSocket";
import { useRightDockResize } from "../../hooks/useRightDockResize";
import { api } from "../../lib/api";
import { evaluatePlanLiveState } from "../../lib/battlePlanEval";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { useQuickPeek } from "../../stores/quickPeek";
import { toast } from "../../stores/toast";
import {
  useSettings,
  WATCHLIST_RAIL_DEFAULT_WIDTH,
  WATCHLIST_RAIL_MIN_WIDTH,
} from "../../stores/settings";
import { IntradaySparkline } from "../charts/IntradaySparkline";
import { WatchlistAddForm } from "../widgets/WatchlistAddForm";
import { DEFAULT_WATCHLIST_GROUP, QuickAlertPopover } from "../widgets/QuickAlertPopover";
import { RedlineSandboxModal } from "../widgets/RedlineSandboxModal";
import { Segmented, TickCell } from "../ui/primitives";
import { InlineT0Calculator } from "./WatchlistMiniRail.InlineT0Calculator";

type WatchSortMode = "default" | "pct_desc" | "pct_asc" | "alert";

interface Props {
  open: boolean;
  onClose: () => void;
  onSwitchToCopilot?: () => void;
}

export function WatchlistMiniRail({ open, onClose, onSwitchToCopilot }: Props) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const storedWidth = useSettings((s) => s.watchlistRailWidth);
  const setStoredWidth = useSettings((s) => s.setWatchlistRailWidth);
  const {
    clampedWidth,
    minWidth,
    maxWidth,
    isResizing,
    startResize,
    resetWidth,
    handleResizeKeyDown,
  } = useRightDockResize({
    width: storedWidth,
    setWidth: setStoredWidth,
    minWidth: WATCHLIST_RAIL_MIN_WIDTH,
    defaultWidth: WATCHLIST_RAIL_DEFAULT_WIDTH,
  });
  const [tab, setTab] = useState<"watch" | "portfolio">("watch");
  const [groupFilter, setGroupFilter] = useState<string>("ALL");
  const [refreshingDyn, setRefreshingDyn] = useState(false);
  const [sortMode, setSortMode] = useState<WatchSortMode>("default");
  const [showSparklines, setShowSparklines] = useState(false);
  const [openT0Sym, setOpenT0Sym] = useState<string | null>(null);
  const [redlineSym, setRedlineSym] = useState<string | null>(null);

  const watchQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    enabled: open,
    staleTime: 25_000,
  });

  const dynamicGroupsQuery = useQuery({
    queryKey: ["dynamic-watchlist-groups"],
    queryFn: ({ signal }) => api.getDynamicWatchlistGroups({ signal }),
    enabled: open,
    staleTime: 30_000,
  });

  const dynamicGroups = useMemo(
    () => dynamicGroupsQuery.data?.items || [],
    [dynamicGroupsQuery.data?.items]
  );

  const activeDynamicGroup = useMemo(
    () => dynamicGroups.find((g) => g.group_id === groupFilter) ?? null,
    [dynamicGroups, groupFilter]
  );

  const dynamicItemsQuery = useQuery({
    queryKey: ["dynamic-watchlist-items", activeDynamicGroup?.group_id ?? ""],
    queryFn: ({ signal }) =>
      api.getDynamicWatchlistGroupItems(activeDynamicGroup!.group_id, false, { signal }),
    enabled: open && Boolean(activeDynamicGroup),
    refetchInterval: activeDynamicGroup
      ? Math.max(30_000, (activeDynamicGroup.refresh_interval_sec || 60) * 1000)
      : false,
    staleTime: 15_000,
  });

  const pfQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    enabled: open,
    staleTime: 25_000,
  });

  const sentimentQuery = useQuery({
    queryKey: ["sentiment-ladder", true],
    queryFn: ({ signal }) => api.getSentimentLadder({ signal }, true),
    enabled: open,
    staleTime: 90_000,
  });

  const battlePlanQuery = useQuery({
    queryKey: ["battle-plan", "today"],
    queryFn: ({ signal }) => api.getBattlePlan(undefined, { signal }),
    enabled: open,
    staleTime: 45_000,
  });

  const planBySym = useMemo(() => {
    const m = new Map<string, (NonNullable<typeof battlePlanQuery.data>["items"])[number]>();
    for (const p of battlePlanQuery.data?.items || []) m.set(p.symbol.toUpperCase(), p);
    return m;
  }, [battlePlanQuery.data?.items]);

  const redlineBySym = useMemo(() => {
    const m = new Map<string, { dev10: number }>();
    for (const item of sentimentQuery.data?.regulatory_watch || []) {
      m.set(item.symbol.toUpperCase(), {
        dev10: item.dev_10d_pct,
      });
    }
    return m;
  }, [sentimentQuery.data?.regulatory_watch]);

  const watchItems = watchQuery.data?.items || [];
  const dynamicItems = dynamicItemsQuery.data?.items || [];
  const positions = pfQuery.data?.positions || [];

  const subSyms = useMemo(() => {
    if (!open) return [];
    const set = new Set<string>();
    watchItems.forEach((w) => set.add(w.symbol));
    dynamicItems.forEach((d) => set.add(d.symbol));
    positions.forEach((p) => set.add(p.symbol));
    return Array.from(set);
  }, [open, watchItems, dynamicItems, positions]);

  const ws = useMarketSocket(subSyms);

  const watchGroups = useMemo(() => {
    const set = new Set<string>();
    const ordered = watchQuery.data?.groups?.length
      ? watchQuery.data.groups
      : [DEFAULT_WATCHLIST_GROUP];
    ordered.forEach((g) => {
      if (g && g !== "ALL" && g !== "全部") set.add(g);
    });
    if (!set.has(DEFAULT_WATCHLIST_GROUP)) set.add(DEFAULT_WATCHLIST_GROUP);
    watchItems.forEach((w) => {
      set.add(w.group_name || DEFAULT_WATCHLIST_GROUP);
    });
    return Array.from(set);
  }, [watchItems, watchQuery.data?.groups]);

  const filteredWatchItems = useMemo(() => {
    const base = activeDynamicGroup
      ? dynamicItems
      : groupFilter === "ALL"
        ? watchItems
        : watchItems.filter((w) => w.group_name === groupFilter);
    if (sortMode === "default") return base;
    const copy = [...base];
    const getPct = (w: (typeof base)[number]) =>
      preferSocketQuote(ws.quotes[w.symbol], w.quote)?.pct_chg ?? -999;
    const hasHit = (w: (typeof base)[number]) => {
      const q = preferSocketQuote(ws.quotes[w.symbol], w.quote);
      if (!q) return 0;
      if (
        (w.alert_above != null && q.price >= w.alert_above) ||
        (w.alert_below != null && q.price <= w.alert_below)
      ) {
        return 2;
      }
      return w.alert_above != null || w.alert_below != null ? 1 : 0;
    };
    copy.sort((a, b) => {
      if (sortMode === "pct_desc") return getPct(b) - getPct(a);
      if (sortMode === "pct_asc") return getPct(a) - getPct(b);
      return hasHit(b) - hasHit(a) || getPct(b) - getPct(a);
    });
    return copy;
  }, [activeDynamicGroup, dynamicItems, watchItems, groupFilter, sortMode, ws.quotes]);

  const sparkSymbols = useMemo(() => {
    if (!open) return [];
    if (tab === "portfolio") {
      return positions.slice(0, 32).map((p) => p.symbol);
    }
    return showSparklines ? subSyms.slice(0, 20) : [];
  }, [open, tab, showSparklines, positions, subSyms]);
  const { seriesMap: sparkMap, isLoading: sparkLoading } = useBatchIntradayCurves(sparkSymbols, {
    enabled: sparkSymbols.length > 0,
  });

  if (!open) return null;

  const peekWatchList = filteredWatchItems.map((w) => ({ symbol: w.symbol, name: w.name }));
  const peekPfList = positions.map((p) => ({ symbol: p.symbol, name: p.name }));

  return (
    <div
      style={{ width: clampedWidth }}
      className="relative my-2.5 mr-2.5 flex h-[calc(100%-20px)] shrink-0"
    >
      {/* 左侧宽度拖拽热区（最大限制为页面宽度的 1/3） */}
      <div
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label="拖拽调节自选个股栏宽度"
        aria-valuemin={minWidth}
        aria-valuemax={maxWidth}
        aria-valuenow={clampedWidth}
        title="拖拽调节自选栏宽度（最大为页面宽度的 1/3，双击恢复默认）"
        onMouseDown={startResize}
        onDoubleClick={resetWidth}
        onKeyDown={handleResizeKeyDown}
        className="group/resize absolute inset-y-2 -left-1.5 z-20 flex w-3 cursor-col-resize items-center justify-center focus-visible:outline-none"
      >
        <span
          className={`h-full w-[2px] rounded-full transition-colors ${
            isResizing
              ? "bg-accent"
              : "bg-transparent group-hover/resize:bg-accent/65 group-focus-visible/resize:bg-accent/80"
          }`}
        />
      </div>

      <aside
        aria-label="自选与持仓盯盘窄边栏"
        className="fey-glass flex h-full w-full flex-col overflow-hidden rounded-[var(--radius-panel)]"
      >
      <div className="flex items-center justify-between gap-1.5 border-b border-line px-2.5 py-2">
        <Segmented<"watch" | "portfolio">
          size="sm"
          ariaLabel="盯盘窄栏切换"
          value={tab}
          onChange={setTab}
          options={[
            { value: "watch", label: `自选 (${watchItems.length})` },
            { value: "portfolio", label: `持仓 (${positions.length})` },
          ]}
        />
        <div className="flex items-center gap-0.5">
          {onSwitchToCopilot && (
            <button
              type="button"
              onClick={onSwitchToCopilot}
              className="rounded-xs p-1 text-muted transition-colors hover:bg-raised hover:text-accent"
              title="切换至 AI 副驾驶 (Ctrl+J)"
              aria-label="切换至 AI 副驾驶"
            >
              <Bot className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="rounded-xs p-1 text-faint hover:bg-raised hover:text-fg-strong"
            title="收起盯盘窄栏 (])"
            aria-label="收起盯盘窄栏"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* 自选快捷行内录入 + 分组过滤（含动态策略组）/ 排序 / 迷你分时开关 */}
      {tab === "watch" && (
        <div className="space-y-1.5 border-b border-line px-2.5 py-2">
          <WatchlistAddForm
            groupName={
              groupFilter === "ALL" || activeDynamicGroup ? DEFAULT_WATCHLIST_GROUP : groupFilter
            }
            compact
          />
          <div className="flex items-center justify-between gap-1 text-2xs">
            <button
              type="button"
              onClick={() => {
                const order: WatchSortMode[] = ["default", "pct_desc", "pct_asc", "alert"];
                const next = order[(order.indexOf(sortMode) + 1) % order.length];
                setSortMode(next);
              }}
              className="inline-flex items-center gap-1 rounded-xs border border-line bg-canvas px-1.5 py-0.5 text-muted hover:border-accent hover:text-fg-strong"
              title="切换自选排序方式"
            >
              <ArrowUpDown className="h-2.5 w-2.5" />
              {sortMode === "default"
                ? "默认序"
                : sortMode === "pct_desc"
                  ? "涨幅↓"
                  : sortMode === "pct_asc"
                    ? "跌幅↓"
                    : "预警优先"}
            </button>
            <div className="flex items-center gap-1">
              {activeDynamicGroup && (
                <button
                  type="button"
                  disabled={refreshingDyn || dynamicItemsQuery.isFetching}
                  onClick={async () => {
                    setRefreshingDyn(true);
                    try {
                      const res = await api.getDynamicWatchlistGroupItems(
                        activeDynamicGroup.group_id,
                        true
                      );
                      queryClient.setQueryData(
                        ["dynamic-watchlist-items", activeDynamicGroup.group_id],
                        res
                      );
                      void queryClient.invalidateQueries({
                        queryKey: ["dynamic-watchlist-groups"],
                      });
                    } catch (error) {
                      toast.error((error as Error).message || "动态分组刷新失败，请稍后重试");
                    } finally {
                      setRefreshingDyn(false);
                    }
                  }}
                  className="inline-flex items-center gap-0.5 rounded-xs border border-info/45 bg-info/12 px-1.5 py-0.5 text-info hover:bg-info/20 disabled:opacity-50"
                  title="按绑定策略立即重新筛选最新满足条件的个股"
                >
                  <RefreshCw
                    className={`h-2.5 w-2.5 ${refreshingDyn || dynamicItemsQuery.isFetching ? "animate-spin" : ""}`}
                  />
                  刷新
                </button>
              )}
              <button
                type="button"
                onClick={() => setShowSparklines((v) => !v)}
                className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-0.5 transition-colors ${
                  showSparklines
                    ? "border-accent bg-accent-deep/50 text-accent"
                    : "border-line bg-canvas text-muted hover:text-fg-strong"
                }`}
                title="在每只自选股下方叠加 1m 实时分时缩略曲线"
              >
                <Activity className="h-2.5 w-2.5" />
                分时线
              </button>
            </div>
          </div>
          {(watchGroups.length > 1 || dynamicGroups.length > 0) && (
            <div className="flex flex-wrap gap-1">
              <button
                type="button"
                onClick={() => setGroupFilter("ALL")}
                className={`rounded-xs border px-1.5 py-0.2 text-2xs ${
                  groupFilter === "ALL"
                    ? "border-accent bg-accent-deep/50 text-accent-strong"
                    : "border-line text-faint hover:text-fg"
                }`}
              >
                全部
              </button>
              {watchGroups.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGroupFilter(g)}
                  className={`rounded-xs border px-1.5 py-0.2 text-2xs ${
                    groupFilter === g
                      ? "border-accent bg-accent-deep/50 text-accent-strong"
                      : "border-line text-faint hover:text-fg"
                  }`}
                >
                  {g}
                </button>
              ))}
              {dynamicGroups.map((dg) => (
                <button
                  key={dg.group_id}
                  type="button"
                  onClick={() => setGroupFilter(dg.group_id)}
                  title={`动态策略分组：${dg.strategy_name} (${dg.universe_scope_label})`}
                  className={`inline-flex max-w-[200px] items-center gap-0.5 rounded-xs border px-1.5 py-0.2 text-2xs ${
                    groupFilter === dg.group_id
                      ? "border-info bg-info/20 font-medium text-fg-strong"
                      : "border-info/35 bg-info/8 text-info hover:border-info"
                  }`}
                >
                  <Zap className="h-2.5 w-2.5 shrink-0" />
                  <span className="truncate">{dg.name}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="min-h-0 flex-1 divide-y divide-line overflow-y-auto">
        {tab === "watch" ? (
          filteredWatchItems.length === 0 ? (
            <div className="px-3 py-8 text-center text-xs text-faint">
              {activeDynamicGroup
                ? (dynamicItemsQuery.data?.group.last_refreshed_at ? "上次扫描未命中标的" : "待刷新，可在任务中心查看进度")
                : "暂无自选股，可在上方搜索证券后添加"}
            </div>
          ) : (
            filteredWatchItems.map((w) => {
              const q = preferSocketQuote(ws.quotes[w.symbol], w.quote);
              const digits = priceDigitsOf(w.symbol);
              const pctCls = trendClass(q?.pct_chg);
              const hitAlert =
                q &&
                ((w.alert_above != null && q.price >= w.alert_above) ||
                  (w.alert_below != null && q.price <= w.alert_below));
              const spark = sparkMap[w.symbol];
              const isDyn = "is_dynamic" in w && w.is_dynamic;
              return (
                <div
                  key={isDyn ? `dyn-${w.symbol}` : w.id}
                  className="group px-2.5 py-2 transition-colors hover:bg-raised"
                >
                <div className="flex items-center justify-between gap-1.5">
                  <button
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(w.symbol)}`)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="flex items-center gap-1">
                      <span className="truncate text-xs font-medium text-fg-strong">
                        {w.name || w.symbol}
                      </span>
                      {w.group_name && w.group_name !== DEFAULT_WATCHLIST_GROUP && (
                        <span className="shrink-0 rounded-xs border border-line px-1 text-2xs text-faint">
                          {w.group_name}
                        </span>
                      )}
                      {hitAlert && (
                        <ShieldAlert
                          className="h-3 w-3 shrink-0 text-warn"
                          aria-label="触发预警价"
                        />
                      )}
                      {(() => {
                        const rl = redlineBySym.get(w.symbol.toUpperCase());
                        if (!rl) return null;
                        return (
                          <span
                            role="button"
                            tabIndex={0}
                            onClick={(e) => {
                              e.stopPropagation();
                              setRedlineSym(w.symbol);
                            }}
                            onKeyDown={(e) => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                e.stopPropagation();
                                setRedlineSym(w.symbol);
                              }
                            }}
                            className="shrink-0 rounded-xs border border-danger/60 bg-danger/10 px-1 text-2xs font-semibold text-danger hover:bg-danger/20"
                            title={`临近交易所严重异动监管红线（10日偏离 ${rl.dev10.toFixed(1)}%），点击打开 5 日压异动沙盘`}
                          >
                            异动红线
                          </span>
                        );
                      })()}
                      {(() => {
                        const bp = planBySym.get(w.symbol.toUpperCase());
                        const st = bp ? evaluatePlanLiveState(bp, q?.price) : null;
                        if (!st) return null;
                        return (
                          <span
                            className={`shrink-0 rounded-xs border px-1 text-2xs font-semibold ${
                              st.code === "invalidated"
                                ? "border-danger/60 bg-danger/15 text-danger"
                                : st.code === "target_hit"
                                  ? "border-[var(--color-up)] text-up"
                                  : "border-accent bg-accent-deep/60 text-accent-strong"
                            }`}
                            title={st.detail}
                          >
                            {st.label}
                          </span>
                        );
                      })()}
                    </div>
                    <div className="num flex items-center gap-1.5 text-2xs text-faint">
                      <span>{w.symbol}</span>
                      {w.alert_above != null && (
                        <span className="text-up">↑{formatPrice(w.alert_above, digits)}</span>
                      )}
                      {w.alert_below != null && (
                        <span className="text-down">↓{formatPrice(w.alert_below, digits)}</span>
                      )}
                    </div>
                  </button>
                  <div className="flex shrink-0 items-center gap-1">
                    <div className="text-right">
                      <TickCell
                        value={q?.price}
                        className={`num block text-xs font-semibold ${pctCls}`}
                      >
                        {q ? formatPrice(q.price, digits) : "—"}
                      </TickCell>
                      <span className={`num block text-2xs ${pctCls}`}>
                        {q ? formatPct(q.pct_chg) : "—"}
                      </span>
                    </div>
                    <QuickAlertPopover
                      symbol={w.symbol}
                      name={w.name}
                      price={q?.price}
                      watchlistId={isDyn ? undefined : w.id}
                      initialGroup={isDyn ? "策略精选" : w.group_name}
                      initialNote={w.note}
                      initialAbove={w.alert_above}
                      initialBelow={w.alert_below}
                      compact
                    />
                    <button
                      type="button"
                      onClick={() => openPeek(w.symbol, w.name, peekWatchList)}
                      className="rounded p-1 text-faint transition-colors hover:bg-canvas hover:text-accent"
                      title="速览分时与日 K"
                      aria-label={`速览 ${w.name || w.symbol}`}
                    >
                      <Eye className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
                {showSparklines && (
                  <div className="mt-1">
                    <IntradaySparkline
                      points={spark?.points}
                      pctChg={q?.pct_chg}
                      height={30}
                      interactive={false}
                      loading={sparkLoading && !spark}
                    />
                  </div>
                )}
                </div>
              );
            })
          )
        ) : positions.length === 0 ? (
          <div className="px-3 py-8 text-center text-xs text-faint">
            暂无模拟持仓，可在个股决策舱点击「一键采纳计划」登记
          </div>
        ) : (
          positions.map((pos) => {
            const q = ws.quotes[pos.symbol];
            const px = q?.price ?? pos.market_price;
            const todayPct = q?.pct_chg ?? pos.today_pct_chg;
            const todayCls = trendClass(todayPct);
            const pnlPct =
              pos.avg_cost > 0 ? ((px - pos.avg_cost) / pos.avg_cost) * 100 : pos.unrealized_pnl_pct;
            const digits = priceDigitsOf(pos.symbol);
            const distStop =
              pos.stop_loss != null && px > 0 ? ((px - pos.stop_loss) / px) * 100 : null;
            const stopDanger = distStop !== null && distStop <= 2.0;
            const spark = sparkMap[pos.symbol] ?? sparkMap[pos.symbol.toUpperCase()];

            return (
              <div
                key={pos.symbol}
                className="group px-2.5 py-2 transition-colors hover:bg-raised"
              >
                <div className="flex items-center justify-between gap-1.5">
                  <button
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(pos.symbol)}`)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="flex items-center gap-1">
                      <span className="truncate text-xs font-medium text-fg-strong">
                        {pos.name || pos.symbol}
                      </span>
                      {pos.available_shares != null && pos.available_shares < pos.shares && (
                        <span
                          className="shrink-0 rounded-xs border border-warn/50 px-1 text-2xs text-warn"
                          title={`T+1 可卖 ${pos.available_shares} 股 / 冻结 ${pos.frozen_shares ?? pos.shares - pos.available_shares} 股`}
                        >
                          {pos.available_shares === 0 ? "T+1冻结" : `可卖${pos.available_shares}`}
                        </span>
                      )}
                      {(() => {
                        const rl = redlineBySym.get(pos.symbol.toUpperCase());
                        if (!rl) return null;
                        return (
                          <span
                            role="button"
                            tabIndex={0}
                            onClick={(e) => {
                              e.stopPropagation();
                              setRedlineSym(pos.symbol);
                            }}
                            onKeyDown={(e) => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                e.stopPropagation();
                                setRedlineSym(pos.symbol);
                              }
                            }}
                            className="shrink-0 rounded-xs border border-danger/60 bg-danger/10 px-1 text-2xs font-semibold text-danger hover:bg-danger/20"
                            title={`持仓临近交易所严重异动红线（10日偏离 ${rl.dev10.toFixed(1)}%），点击打开压异动沙盘`}
                          >
                            红线
                          </span>
                        );
                      })()}
                    </div>
                    <div className="num flex flex-wrap items-center gap-x-1.5 text-2xs text-faint">
                      <span>{pos.symbol}</span>
                      <span>成本 {formatPrice(pos.avg_cost, digits)}</span>
                      <span>{pos.weight_pct.toFixed(0)}%仓</span>
                      <span className={`font-medium ${trendClass(pnlPct)}`}>
                        盈 {formatPct(pnlPct)}
                      </span>
                    </div>
                  </button>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <div className="text-right">
                      <TickCell
                        value={px}
                        className={`num block text-xs font-semibold ${todayCls}`}
                      >
                        {formatPrice(px, digits)}
                      </TickCell>
                      <span className={`num block text-2xs font-medium ${todayCls}`}>
                        {formatPct(todayPct)}
                      </span>
                    </div>
                    <QuickAlertPopover
                      symbol={pos.symbol}
                      name={pos.name}
                      price={px}
                      theme={pos.theme}
                      compact
                    />
                    <button
                      type="button"
                      onClick={() =>
                        setOpenT0Sym((prev) => (prev === pos.symbol ? null : pos.symbol))
                      }
                      className={`rounded p-1 transition-colors ${
                        openT0Sym === pos.symbol
                          ? "bg-accent-deep/60 text-accent"
                          : "text-faint hover:bg-canvas hover:text-accent"
                      }`}
                      title="展开日内做 T 摊薄成本试算"
                      aria-label={`做T试算 ${pos.name || pos.symbol}`}
                    >
                      <Calculator className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => openPeek(pos.symbol, pos.name, peekPfList)}
                      className="rounded p-1 text-faint transition-colors hover:bg-canvas hover:text-accent"
                      title="速览分时与日 K"
                      aria-label={`速览 ${pos.name || pos.symbol}`}
                    >
                      <Eye className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
                <div className="mt-1.5">
                  <IntradaySparkline
                    points={spark?.points}
                    events={spark?.events}
                    pctChg={todayPct}
                    height={34}
                    interactive
                    loading={sparkLoading && !spark}
                  />
                </div>
                {(distStop !== null || pos.target_price != null) && (
                  <div
                    className={`num mt-1 flex flex-wrap items-center justify-between gap-1 text-2xs ${
                      stopDanger ? "font-semibold text-danger" : "text-faint"
                    }`}
                  >
                    <span>
                      {pos.stop_loss != null ? `止损 ${formatPrice(pos.stop_loss, digits)}` : ""}
                      {pos.target_price != null
                        ? `${pos.stop_loss != null ? " · " : ""}止盈 ${formatPrice(pos.target_price, digits)}`
                        : ""}
                    </span>
                    {distStop !== null && (
                      <span>
                        {distStop <= 0 ? "⚠ 已破止损" : `距止损 +${distStop.toFixed(1)}%`}
                      </span>
                    )}
                  </div>
                )}
                {openT0Sym === pos.symbol && (
                  <InlineT0Calculator
                    shares={pos.shares}
                    availableShares={pos.available_shares}
                    avgCost={pos.avg_cost}
                    livePrice={px}
                    digits={digits}
                  />
                )}
              </div>
            );
          })
        )}
      </div>
      <RedlineSandboxModal symbol={redlineSym} onClose={() => setRedlineSym(null)} />
      </aside>
    </div>
  );
}
