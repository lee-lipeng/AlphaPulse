/**
 * 全市场六层资金流向与风偏共振/背离雷达 + 72h 事件风险护栏卡片（P1 决策总控中枢）。
 * - 统一坐标系 [-100, +100] 横向展示 L1 全球宏观/外资 → L2 国家队宽基 ETF → L3 期权/中金所机构
 *   → L4 国内 5 维周期 → L5 行业 RRG → L6 短线游资情绪；
 * - 点击任意一层直达对应专业模块深度分析；
 * - 自动高亮跨层背离/共振拐点信号与未来 72h 重大宏观/交割/持仓事件窗口护栏。
 */

import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api } from "../../lib/api";
import { useRefreshPolicy } from "../../hooks/useRefreshPolicy";
import { toast } from "../../stores/toast";
import { Button } from "../ui/primitives";

interface CrossLayerResonanceCardProps {
  compact?: boolean;
}

function scoreColorClass(score: number, available: boolean): string {
  if (!available) return "text-faint";
  if (score >= 22) return "text-up";
  if (score >= 8) return "text-fg-strong";
  if (score <= -22) return "text-down";
  if (score <= -8) return "text-warn";
  return "text-muted";
}

function scoreBarColor(score: number, available: boolean): string {
  if (!available) return "var(--color-line)";
  if (score >= 22) return "var(--color-up)";
  if (score >= 8) return "var(--color-accent)";
  if (score <= -22) return "var(--color-down)";
  if (score <= -8) return "var(--color-warn)";
  return "var(--color-muted)";
}

export function CrossLayerResonanceCard({ compact = false }: CrossLayerResonanceCardProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const refreshPolicy = useRefreshPolicy("overview");
  const [refreshing, setRefreshing] = useState(false);
  const refreshAbortRef = useRef<AbortController | null>(null);

  useEffect(() => () => refreshAbortRef.current?.abort(), []);

  const query = useQuery({
    queryKey: ["cross-layer-resonance"],
    queryFn: ({ signal }) => api.getCrossLayerResonance(false, { signal }),
    staleTime: 25_000,
    refetchInterval: refreshPolicy.intervalMs,
  });

  const handleForceRefresh = async () => {
    if (refreshing) return;
    refreshAbortRef.current?.abort();
    const ctrl = new AbortController();
    refreshAbortRef.current = ctrl;
    setRefreshing(true);
    try {
      const fresh = await api.getCrossLayerResonance(true, { signal: ctrl.signal });
      if (!ctrl.signal.aborted) {
        queryClient.setQueryData(["cross-layer-resonance"], fresh);
      }
    } catch (err) {
      if (!ctrl.signal.aborted) {
        toast.error(err instanceof Error ? err.message : "刷新六层资金共振失败");
      }
    } finally {
      if (refreshAbortRef.current === ctrl) {
        setRefreshing(false);
      }
    }
  };

  const data = query.data;
  if (!data && query.isLoading) {
    return (
      <section className="panel px-3.5 py-2.5 text-xs text-faint">
        正在聚合全市场六层跨模块资金共振与事件护栏…
      </section>
    );
  }
  if (!data && query.isError) {
    return (
      <section className="panel flex items-center justify-between gap-2 px-3.5 py-2.5 text-xs text-muted">
        <span>全市场六层资金共振雷达加载失败，请稍后重试。</span>
        <Button size="sm" onClick={() => void query.refetch()}>
          重试
        </Button>
      </section>
    );
  }
  if (!data) return null;

  const evGuard = data.event_risk_guard;
  const regimeTone =
    data.regime_code === "SYSTEMIC_RISK_OFF" || data.regime_code === "TOP_DIVERGENCE"
      ? "var(--color-down)"
      : data.regime_code === "BOTTOM_RESONANCE" || data.regime_code === "BULL_RESONANCE"
        ? "var(--color-up)"
        : "var(--color-accent)";

  const guardColor =
    evGuard?.level === "high_alert"
      ? "var(--color-danger)"
      : evGuard?.level === "elevated"
        ? "var(--color-warn)"
        : "var(--color-ok)";

  return (
    <section className="panel overflow-hidden">
      <div
        className="panel-head flex-wrap gap-2 py-2"
        style={{ borderLeftWidth: 3, borderLeftColor: regimeTone }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Layers className="h-3.5 w-3.5 text-accent" />
          <span className="panel-title">全市场六层资金共振与背离雷达</span>
          <span
            className="tag text-2xs font-medium"
            style={{ borderColor: regimeTone, color: regimeTone }}
          >
            {data.regime_label}
          </span>
          <span className="num text-xs text-muted">
            综合动能{" "}
            <strong className={scoreColorClass(data.composite_score, data.available_layer_count > 0)}>
              {data.composite_score > 0 ? "+" : ""}
              {data.composite_score.toFixed(1)}
            </strong>
            <span className="ml-1.5 text-2xs text-faint">
              (偏多 {data.bull_layer_count} / 承压 {data.bear_layer_count})
            </span>
          </span>
          {evGuard && (
            <span
              className="tag inline-flex items-center gap-1 text-2xs"
              style={{ borderColor: guardColor, color: guardColor }}
              title={evGuard.reasons.join("；")}
            >
              {evGuard.level === "high_alert" ? (
                <ShieldAlert className="h-3 w-3" />
              ) : evGuard.level === "elevated" ? (
                <CalendarClock className="h-3 w-3" />
              ) : (
                <ShieldCheck className="h-3 w-3" />
              )}
              {evGuard.level_label}
              {evGuard.position_penalty_pct > 0 && ` (-${evGuard.position_penalty_pct}%仓)`}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {evGuard?.cffex_settlement && (
            <span className="num hidden text-2xs text-faint sm:inline">
              交割日 {(evGuard.cffex_settlement.date || "").slice(5)} (余 {evGuard.cffex_settlement.days_remaining} 天)
            </span>
          )}
          <Button
            size="sm"
            disabled={refreshing || query.isFetching}
            onClick={() => void handleForceRefresh()}
            title="强制跳过缓存实时重算六层资金共振矩阵"
          >
            <RefreshCw
              className={`h-3 w-3 ${refreshing || query.isFetching ? "animate-spin text-accent" : ""}`}
            />
            刷新
          </Button>
        </div>
      </div>

      <div className="space-y-2.5 p-3">
        {/* 6 层统一坐标系网格 */}
        <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
          {data.layers.map((layer) => {
            const pctWidth = Math.min(100, Math.abs(layer.score));
            const isPos = layer.score >= 0;
            return (
              <button
                key={layer.layer_id}
                type="button"
                onClick={() => navigate(layer.route)}
                className="group flex flex-col justify-between rounded-xs border border-line bg-canvas p-2.5 text-left transition-colors hover:border-accent/60 hover:bg-raised/60"
                title={layer.summary}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="truncate text-2xs font-medium text-muted group-hover:text-fg-strong">
                    L{layer.rank} {layer.short_name}
                  </span>
                  <ArrowRight className="h-3 w-3 shrink-0 text-faint opacity-0 transition-opacity group-hover:opacity-100" />
                </div>

                <div className="mt-1.5 flex items-baseline justify-between gap-1.5">
                  <span
                    className={`num text-base font-semibold leading-none ${scoreColorClass(layer.score, layer.available)}`}
                  >
                    {layer.available ? `${layer.score > 0 ? "+" : ""}${layer.score.toFixed(0)}` : "—"}
                  </span>
                  <span className="num truncate text-2xs text-fg">{layer.key_value}</span>
                </div>

                {/* 居中零轴双向进度条 */}
                <div className="relative mt-2 h-1.5 w-full overflow-hidden rounded-[1px] bg-line/60">
                  <div className="absolute left-1/2 top-0 h-full w-px bg-faint/60" />
                  {layer.available && (
                    <div
                      className="absolute top-0 h-full transition-all"
                      style={{
                        left: isPos ? "50%" : `${50 - pctWidth / 2}%`,
                        width: `${pctWidth / 2}%`,
                        backgroundColor: scoreBarColor(layer.score, layer.available),
                      }}
                    />
                  )}
                </div>

                <div className="mt-1.5 flex items-center justify-between gap-1 text-2xs">
                  <span className={`truncate ${scoreColorClass(layer.score, layer.available)}`}>
                    {layer.stance_label}
                  </span>
                </div>
                {!compact && (
                  <p className="mt-1 line-clamp-2 text-2xs leading-snug text-faint">
                    {layer.summary}
                  </p>
                )}
              </button>
            );
          })}
        </div>

        {/* 跨层共振 / 背离信号高亮条 */}
        {data.divergences.length > 0 ? (
          <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
            {data.divergences.slice(0, 2).map((div) => {
              const isOpp = div.severity === "opportunity";
              const isCrit = div.severity === "critical" || div.severity === "warning";
              const borderCls = isOpp
                ? "border-up/40 bg-up/5"
                : isCrit
                  ? "border-down/40 bg-down/5"
                  : "border-warn/40 bg-warn/5";
              const titleCls = isOpp ? "text-up" : isCrit ? "text-down" : "text-warn";
              return (
                <div key={div.code} className={`rounded-xs border px-3 py-2 text-xs ${borderCls}`}>
                  <div className={`flex items-center gap-1.5 font-semibold ${titleCls}`}>
                    {isOpp ? (
                      <Sparkles className="h-3.5 w-3.5 shrink-0" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                    )}
                    <span>{div.title}</span>
                  </div>
                  <p className="mt-1 text-2xs leading-relaxed text-fg">{div.detail}</p>
                  <p className="mt-1 text-2xs text-muted">应对建议：{div.action}</p>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xs border border-line bg-canvas/70 px-3 py-1.5 text-2xs text-muted">
            <span>{data.headline}</span>
            {evGuard && evGuard.upcoming_macro_events.length > 0 && (
              <span className="num text-warn">
                近72h重磅日历：{evGuard.upcoming_macro_events[0].country}{" "}
                {evGuard.upcoming_macro_events[0].event_name} ({evGuard.upcoming_macro_events[0].event_time.slice(5)})
              </span>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
