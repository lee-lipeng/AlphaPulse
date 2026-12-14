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

const GATE_BADGE: Record<string, { label: string; cls: string }> = {
  OFFENSIVE: { label: "偏多可做", cls: "border-ok/40 bg-ok/10 text-ok" },
  STRUCTURAL_DIVERGENCE: { label: "震荡分化", cls: "border-warn/40 bg-warn/10 text-warn" },
  DEFENSIVE_FREEZE: { label: "注意防守", cls: "border-danger/40 bg-danger/10 text-danger" },
};

export function CommandDeckHero({ refetchInterval }: { refetchInterval: number | false }) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);

  const deckQuery = useQuery({
    queryKey: ["command-deck"],
    queryFn: ({ signal }) => api.getCommandDeck({ signal }),
    staleTime: 10_000,
    refetchInterval,
  });

  const d = deckQuery.data;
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
  const br = d.breadth;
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
          <p className="text-sm text-muted">{gate?.headline || d.deck.subtitle}</p>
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

      {/* 三列高密度态势仪表 */}
      <div className="grid grid-cols-1 divide-y divide-line lg:grid-cols-3 lg:divide-x lg:divide-y-0">
        {/* 列 1：今日涨跌家数与成交额 */}
        <div className="space-y-2 p-3.5">
          <div className="flex items-center justify-between text-xs text-muted">
            <span className="font-medium text-fg">今日涨跌概况</span>
            <span className="num text-faint">
              两市成交{" "}
              {br.total_amount_yi != null && br.total_amount_yi > 0
                ? br.total_amount_yi >= 10000
                  ? `${(br.total_amount_yi / 10000).toFixed(2)}万亿`
                  : `${br.total_amount_yi.toFixed(0)}亿`
                : "—"}
            </span>
          </div>
          <div className="flex items-baseline justify-between gap-2">
            <div className="num flex items-baseline gap-2">
              <span className={`text-lg font-semibold ${trendClass(br.median_pct_chg)}`}>
                中位 {br.median_pct_chg != null ? formatPct(br.median_pct_chg) : "—"}
              </span>
              <span className="text-xs text-muted">上涨占比 {upRatioPct}%</span>
            </div>
            <div className="num flex items-center gap-2 text-xs">
              <span className="up">涨停 {br.limit_up_count ?? 0}</span>
              <span className="down">跌停 {br.limit_down_count ?? 0}</span>
            </div>
          </div>
          <div className="h-2 w-full overflow-hidden rounded-full bg-surface">
            <div
              className="h-full rounded-full transition-all duration-300"
              style={{
                width: `${Math.min(100, Math.max(4, upRatioPct))}%`,
                background: upRatioPct >= 50 ? "var(--color-up)" : "var(--color-down)",
              }}
            />
          </div>
          <div className="num flex justify-between text-2xs text-faint">
            <span className="up">涨 {upCnt} 家</span>
            <span>平 {br.flat_count ?? 0}</span>
            <span className="down">跌 {downCnt} 家</span>
          </div>
        </div>

        {/* 列 2：我的模拟持仓与止损提醒 */}
        <div className="space-y-2 p-3.5">
          <div className="flex items-center justify-between text-xs text-muted">
            <span className="font-medium text-fg">模拟持仓与止损提醒</span>
            <span className="num text-faint">
              {pf.position_count} 只 · 仓位 {pf.position_ratio_pct.toFixed(0)}%
            </span>
          </div>
          <div className="flex items-baseline justify-between gap-2">
            <span className={`num text-lg font-semibold ${trendClass(pf.total_unrealized_pnl)}`}>
              {formatSignedAmount(pf.total_unrealized_pnl)}
            </span>
            <span className={`num text-xs font-medium ${trendClass(pf.total_unrealized_pnl_pct)}`}>
              浮盈 {formatPct(pf.total_unrealized_pnl_pct)}
            </span>
          </div>
          {pf.stop_warnings.length > 0 ? (
            <div className="space-y-1">
              {pf.stop_warnings.slice(0, 2).map((w) => (
                <button
                  key={w.symbol}
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(w.symbol)}`)}
                  className="flex w-full items-center justify-between rounded-[var(--radius-xs)] border border-danger/35 bg-danger/10 px-2 py-1 text-left text-xs transition-colors hover:bg-danger/15"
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
            <div className="space-y-1">
              {d.watchlist_alerts.slice(0, 2).map((al) => (
                <button
                  key={`${al.symbol}-${al.type}`}
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(al.symbol)}`)}
                  className="flex w-full items-center justify-between rounded-[var(--radius-xs)] bg-surface px-2 py-1 text-left text-xs transition-colors hover:bg-raised"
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
            <div className="rounded-[var(--radius-xs)] bg-surface px-2.5 py-1.5 text-xs text-muted">
              当前持仓与自选股均未触发止损或价格提醒
            </div>
          )}
        </div>

        {/* 列 3：盘中重点机会提醒 */}
        <div className="space-y-2 p-3.5">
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
              查看全部机会
            </button>
          </div>
          {d.top_signals.length === 0 ? (
            <div className="rounded-[var(--radius-xs)] bg-surface px-2.5 py-3 text-xs text-faint">
              当前暂无触发信号，可前往「条件选股」筛选明日关注股票
            </div>
          ) : (
            <div className="space-y-1">
              {d.top_signals.slice(0, 3).map((sig) => (
                <div
                  key={sig.symbol}
                  className="flex items-center justify-between gap-2 rounded-[var(--radius-xs)] bg-surface px-2 py-1 text-xs transition-colors hover:bg-raised"
                >
                  <button
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(sig.symbol)}`)}
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                  >
                    <span className="truncate font-medium text-fg-strong">{sig.name}</span>
                    <span className="truncate text-2xs text-faint">{sig.sub_tag || sig.strategy_name}</span>
                  </button>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className={`num font-medium ${trendClass(sig.pct_chg)}`}>
                      {formatPct(sig.pct_chg)}
                    </span>
                    <span className="num rounded bg-accent-deep px-1.5 py-0.5 text-2xs text-accent-strong">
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
