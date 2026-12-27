/**
 * 交易时钟智能驾驶舱主控卡（CommandDeckHero · v4.0）：
 * - 随 A 股北京时间交易阶段自动演进（盘前作战 / 集合竞价 / 盘中主控 / 尾盘先手 / 盘后复盘）；
 * - 单屏汇聚大盘总闸门红绿灯、市场广度体温、持仓止损风险雷达与盘中最高置信度信号 Top 4，大幅降低盘中切页复杂度。
 */

import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bell,
  Clock,
  Crosshair,
  Eye,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, formatPrice, formatSignedAmount, priceDigitsOf, trendClass } from "../../lib/format";
import { useQuickPeek } from "../../stores/quickPeek";
import { Button } from "../ui/Button";
import { ArcGauge, SplitPrice, StockAvatar } from "../ui/feyPrimitives";
import type { MarketBreadthDistributionResponse } from "../../types/market";

const GATE_BADGE: Record<string, { label: string; cls: string }> = {
  OFFENSIVE: { label: "偏多可做", cls: "border-ok/40 bg-ok/10 text-ok" },
  STRUCTURAL_DIVERGENCE: { label: "震荡分化", cls: "border-warn/40 bg-warn/10 text-warn" },
  DEFENSIVE_FREEZE: { label: "注意防守", cls: "border-danger/40 bg-danger/10 text-danger" },
};

function formatBreadthAmount(yi?: number | null) {
  if (yi == null || yi <= 0) return "—";
  return yi >= 10000 ? `${(yi / 10000).toFixed(2)}万亿` : `${yi.toFixed(0)}亿`;
}

export function CommandDeckHero({
  refetchInterval,
  breadthFallback,
  breadthLoading,
}: {
  refetchInterval: number | false;
  breadthFallback?: MarketBreadthDistributionResponse | null;
  breadthLoading?: boolean;
}) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);

  const deckQuery = useQuery({
    queryKey: ["command-deck"],
    queryFn: ({ signal }) => api.getCommandDeck({ signal }),
    staleTime: 10_000,
    // 休市时也允许冷启动缺项在全市场分布就绪后补取一次。
    refetchInterval: (query) => {
      const br = query.state.data?.breadth;
      return breadthFallback?.sample_count && br && br.max_board == null && query.state.dataUpdateCount < 2
        ? 3000 : refetchInterval;
    },
  });

  const d = deckQuery.data;
  // 市场快照独立于持仓、情绪等慢分项，先展示已取得的真实数据。
  if (!d && breadthFallback?.sample_count) {
    return (
      <section role="status" className="panel-hero flex flex-wrap items-center gap-3 p-4 text-xs">
        <span className="font-medium">今日涨跌概况</span>
        <span className="num up">涨 {breadthFallback.up_count} 家</span>
        <span className="num">平 {breadthFallback.flat_count}</span>
        <span className="num down">跌 {breadthFallback.down_count} 家</span>
        <span className="num">样本成交 {formatBreadthAmount(breadthFallback.total_amount_yi)}</span>
        {deckQuery.isError ? (
          <Button size="sm" onClick={() => void deckQuery.refetch()} loading={deckQuery.isFetching}>
            重试驾驶舱
          </Button>
        ) : <span className="text-muted">正在加载驾驶舱…</span>}
      </section>
    );
  }
  if (!d && deckQuery.isError) {
    return (
      <section role="status" className="panel-hero flex flex-wrap items-center justify-between gap-3 p-4">
        <span className="text-xs text-muted">暂无法获取交易驾驶舱，请检查行情服务。</span>
        <Button size="sm" onClick={() => void deckQuery.refetch()} loading={deckQuery.isFetching}>
          重试驾驶舱
        </Button>
      </section>
    );
  }
  if (!d) {
    return (
      <section className="panel-hero p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 max-w-full space-y-2">
            <div className="skeleton-block h-5 w-44 max-w-full" />
            <div className="skeleton-block h-3.5 w-80 max-w-full" />
          </div>
          <div className="flex max-w-full flex-wrap gap-2">
            <div className="skeleton-block h-8 w-28" />
            <div className="skeleton-block h-8 w-24" />
          </div>
        </div>
      </section>
    );
  }

  const gate = d.gate;
  const gateStyle = gate ? GATE_BADGE[gate.mode] || GATE_BADGE.STRUCTURAL_DIVERGENCE : null;
  const rawBr = d.breadth;
  const hasDeckBreadth = (rawBr.up_count ?? 0) + (rawBr.down_count ?? 0) + (rawBr.flat_count ?? 0) > 0;
  const hasBreadth = hasDeckBreadth || !!breadthFallback?.sample_count;
  const br =
    !breadthFallback?.sample_count
      ? rawBr
      : {
          ...rawBr,
          up_count: breadthFallback.up_count,
          down_count: breadthFallback.down_count,
          flat_count: breadthFallback.flat_count,
          median_pct_chg: breadthFallback.median_pct,
          total_amount_yi: breadthFallback.total_amount_yi ?? rawBr.total_amount_yi,
          limit_up_count: breadthFallback.limit_up_count,
          limit_down_count: breadthFallback.limit_down_count,
        };
  const upCnt = br.up_count ?? 0;
  const downCnt = br.down_count ?? 0;
  const totalBreadth = Math.max(1, upCnt + downCnt + (br.flat_count ?? 0));
  const upRatioPct = Math.round((upCnt / totalBreadth) * 100);
  const pf = d.portfolio_summary;
  const peekSignalList = d.top_signals.map((s) => ({ symbol: s.symbol, name: s.name }));

  return (
    <section className="panel-hero overflow-hidden">
      {/* 顶部交易时钟指挥带 */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-2.5 py-0.5 text-xs font-semibold text-accent-strong">
              <Clock className="h-3.5 w-3.5" />
              {d.deck.title}
            </span>
            {gate && gateStyle && (
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${gateStyle.cls}`}
                title={gate.action_rule}
              >
                {gate.mode === "DEFENSIVE_FREEZE" ? (
                  <ShieldAlert className="h-3.5 w-3.5" />
                ) : (
                  <ShieldCheck className="h-3.5 w-3.5" />
                )}
                {gateStyle.label} · 建议仓位 ≤ {gate.position_cap_pct}%
              </span>
            )}
            {d.tilt_alert?.active && (
              <span className="inline-flex items-center gap-1 rounded-full border border-danger/40 bg-danger/10 px-2.5 py-0.5 text-xs font-medium text-danger">
                <AlertTriangle className="h-3.5 w-3.5" />
                {d.tilt_alert.headline}
              </span>
            )}
          </div>
          <p className="text-xs leading-relaxed text-muted">
            {gate?.action_headline || gate?.headline || d.deck.subtitle}
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button variant="primary" onClick={() => navigate(d.deck.primary_route)}>
            <Crosshair className="h-3.5 w-3.5" />
            {d.deck.primary_label}
          </Button>
          <Button onClick={() => navigate(d.deck.secondary_route)}>
            {d.deck.secondary_label}
          </Button>
        </div>
      </div>

      {/* 三列高密度 Fey 态势仪表 */}
      <div className="grid grid-cols-1 divide-y divide-line @[860px]/main:grid-cols-3 @[860px]/main:divide-x @[860px]/main:divide-y-0">
        {/* 列 1：今日涨跌概况 + 弧形温度仪表 */}
        <div className="flex flex-col justify-between gap-2.5 p-4">
          <div className="flex items-start justify-between gap-2">
            <div>
              <div className="text-xs font-medium text-fg">今日涨跌概况</div>
              <div className="num mt-0.5 text-2xs text-faint">
                样本成交 {formatBreadthAmount(br.total_amount_yi)}
              </div>
              {hasBreadth && (
                <div className="num mt-2 flex items-baseline gap-2">
                  <span className={`text-xl font-medium leading-none ${trendClass(br.median_pct_chg)}`}>
                    {br.median_pct_chg != null ? formatPct(br.median_pct_chg) : "—"}
                  </span>
                  <span className="text-2xs text-muted">中位</span>
                </div>
              )}
            </div>
            {hasBreadth && (
              <ArcGauge
                value={upRatioPct}
                label={`${upRatioPct}%`}
                subLabel={gate ? `仓位 ≤${gate.position_cap_pct}%` : "上涨占比"}
                size={88}
              />
            )}
          </div>
          {!hasBreadth ? (
            <p role="status" className="py-2 text-xs text-muted">
              {breadthLoading ? "正在加载全市场涨跌分布…" : "全市场涨跌分布暂不可用"}
            </p>
          ) : (
            <div className="num flex items-center justify-between text-2xs text-faint">
              <span className="up">涨 {upCnt} 家</span>
              <span>平 {br.flat_count ?? 0}</span>
              <span className="down">跌 {downCnt} 家</span>
              <span className="text-muted">
                <strong className="up">{br.limit_up_count ?? 0}</strong>/<strong className="down">{br.limit_down_count ?? 0}</strong>停
              </span>
            </div>
          )}
          <button
            type="button"
            onClick={() => navigate("/sentiment")}
            className="num flex w-full items-center justify-between gap-2 rounded-[var(--radius-sm)] bg-surface/70 px-2.5 py-1.5 text-2xs transition-colors hover:bg-hover"
            title="点击进入情绪连板梯队"
          >
            <span className="text-muted">
              最高{" "}
              <strong className="text-accent">
                {br.max_board != null ? `${br.max_board}板` : "—"}
              </strong>
            </span>
            <span className="text-muted">
              封板率{" "}
              <strong
                className={
                  br.broken_board_rate == null
                    ? "text-faint"
                    : br.broken_board_rate >= 35
                      ? "down"
                      : br.broken_board_rate <= 22
                        ? "up"
                        : "text-fg"
                }
              >
                {br.broken_board_rate != null ? `${(100 - br.broken_board_rate).toFixed(0)}%` : "—"}
              </strong>
            </span>
            <span className="text-muted">
              昨板溢价{" "}
              <strong className={trendClass(br.prev_zt_premium)}>
                {br.prev_zt_premium != null ? formatPct(br.prev_zt_premium) : "—"}
              </strong>
            </span>
          </button>
        </div>

        {/* 列 2：我的模拟持仓与止损提醒（大号弱化小数） */}
        <div className="flex flex-col justify-between gap-2.5 p-4">
          <div>
            <div className="flex items-center justify-between text-xs text-muted">
              <span className="font-medium text-fg">模拟持仓与止损提醒</span>
              <span className="num text-2xs text-faint">
                {pf.position_count} 只 · 仓位 {pf.position_ratio_pct.toFixed(0)}%
              </span>
            </div>
            <div className="mt-2 flex items-baseline justify-between gap-2">
              <SplitPrice
                value={Math.abs(pf.total_unrealized_pnl)}
                prefix={pf.total_unrealized_pnl > 0 ? "+¥" : pf.total_unrealized_pnl < 0 ? "-¥" : "¥"}
                className={`text-xl font-medium leading-none ${trendClass(pf.total_unrealized_pnl)}`}
              />
              <span
                className={`num rounded-full px-2 py-0.5 text-2xs font-medium ${
                  pf.total_unrealized_pnl_pct >= 0
                    ? "bg-[var(--color-up-soft)] up"
                    : "bg-[var(--color-down-soft)] down"
                }`}
                title={formatSignedAmount(pf.total_unrealized_pnl)}
              >
                浮盈 {formatPct(pf.total_unrealized_pnl_pct)}
              </span>
            </div>
          </div>
          {pf.stop_warnings.length > 0 ? (
            <div className="space-y-1.5">
              {pf.stop_warnings.slice(0, 2).map((w) => (
                <button
                  key={w.symbol}
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(w.symbol)}`)}
                  className="flex w-full items-center justify-between rounded-[var(--radius-sm)] bg-danger/10 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-danger/15"
                >
                  <span className="truncate font-medium text-danger">
                    ⚠ {w.name} 距止损 {w.dist_pct <= 0 ? "已跌破" : `+${w.dist_pct.toFixed(1)}%`}
                  </span>
                  <span className="num shrink-0 text-2xs text-fg">
                    {formatPrice(w.price, priceDigitsOf(w.symbol))} / {formatPrice(w.stop_loss, priceDigitsOf(w.symbol))}
                  </span>
                </button>
              ))}
            </div>
          ) : d.watchlist_alerts.length > 0 ? (
            <div className="space-y-1.5">
              {d.watchlist_alerts.slice(0, 2).map((al) => (
                <button
                  key={`${al.symbol}-${al.type}`}
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(al.symbol)}`)}
                  className="flex w-full items-center justify-between rounded-[var(--radius-sm)] bg-surface/70 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-hover"
                >
                  <span className="inline-flex items-center gap-1 truncate text-warn">
                    <Bell className="h-3 w-3 shrink-0" />
                    {al.name} · {al.label}
                  </span>
                  <span className="num shrink-0 text-fg">{formatPrice(al.price)}</span>
                </button>
              ))}
            </div>
          ) : (
            <div className="rounded-[var(--radius-sm)] bg-surface/65 px-3 py-2 text-xs text-muted">
              当前持仓与自选股均未触发止损或价格提醒
            </div>
          )}
        </div>

        {/* 列 3：盘中重点机会提醒 */}
        <div className="flex flex-col justify-between gap-2.5 p-4">
          <div className="flex items-center justify-between text-xs text-muted">
            <span className="inline-flex items-center gap-1 font-medium text-fg">
              <Sparkles className="h-3.5 w-3.5 text-accent" />
              盘中重点信号
            </span>
            <button
              type="button"
              onClick={() => navigate("/intraday")}
              className="text-2xs text-accent hover:underline"
            >
              查看全部 →
            </button>
          </div>
          {d.top_signals.length === 0 ? (
            <div className="rounded-[var(--radius-sm)] bg-surface/65 px-3 py-3 text-xs text-faint">
              当前暂无触发信号，可前往「条件选股」筛选明日关注股票
            </div>
          ) : (
            <div className="space-y-1.5">
              {d.top_signals.slice(0, 3).map((sig) => (
                <div
                  key={sig.symbol}
                  className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] bg-surface/65 px-2.5 py-1.5 text-xs transition-colors hover:bg-hover"
                >
                  <button
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(sig.symbol)}`)}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                  >
                    <StockAvatar symbol={sig.symbol} name={sig.name} size="xs" />
                    <span className="truncate font-medium text-fg-strong">{sig.name}</span>
                    <span className="truncate text-2xs text-faint">{sig.sub_tag || sig.strategy_name}</span>
                  </button>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className={`num font-medium ${trendClass(sig.pct_chg)}`}>
                      {formatPct(sig.pct_chg)}
                    </span>
                    <span className="num rounded-full bg-accent-soft px-2 py-0.5 text-2xs font-medium text-accent-strong">
                      {sig.confidence_score.toFixed(0)}分
                    </span>
                    <button
                      type="button"
                      onClick={() => openPeek(sig.symbol, sig.name, peekSignalList)}
                      className="rounded p-0.5 text-faint hover:bg-canvas hover:text-accent"
                      title="空格速览分时与日 K"
                      aria-label={`速览 ${sig.name}`}
                    >
                      <Eye className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
