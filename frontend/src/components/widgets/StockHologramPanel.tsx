/**
 * 个股八维全息评分雷达 & 买前组合边际体检卡片（P2）：
 * - 拉通全球宏观顺逆风、行业 RRG 轮动、72h 新闻催化、情绪身位、技术筹码、公告排雷、衍生品风向与现有持仓适配度；
 * - 支持实时输入「拟买入金额」，即时重算组合相关性、同行业暴露与在险热度增量。
 */

import { Select } from "../ui/FormControls";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, Radar, RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { api } from "../../lib/api";
import { Button } from "../ui/primitives";

interface StockHologramPanelProps {
  symbol: string;
}

function dimScoreColor(score: number): string {
  if (score >= 68) return "text-up";
  if (score <= 42) return "text-down";
  if (score <= 52) return "text-warn";
  return "text-fg-strong";
}

function dimBarColor(score: number): string {
  if (score >= 68) return "var(--color-up)";
  if (score <= 42) return "var(--color-down)";
  if (score <= 52) return "var(--color-warn)";
  return "var(--color-accent)";
}

export function StockHologramPanel({ symbol }: StockHologramPanelProps) {
  const [plannedAmount, setPlannedAmount] = useState<number>(50_000);

  const query = useQuery({
    queryKey: ["stock-hologram", symbol, plannedAmount],
    queryFn: ({ signal }) => api.getStockHologram(symbol, plannedAmount, { signal }),
    enabled: Boolean(symbol),
    staleTime: 30_000,
  });

  const data = query.data;
  if (!data && query.isLoading) {
    return (
      <section className="panel px-3.5 py-2.5 text-xs text-faint">
        正在跨模块聚合「{symbol}」八维全息体检与买前组合适配度…
      </section>
    );
  }
  if (!data) return null;

  const toneColor =
    data.verdict_tone === "danger"
      ? "var(--color-down)"
      : data.verdict_tone === "warn"
        ? "var(--color-warn)"
        : data.verdict_tone === "ok"
          ? "var(--color-up)"
          : "var(--color-accent)";

  const imp = data.portfolio_impact;

  return (
    <section className="panel overflow-hidden">
      <div
        className="panel-head flex-wrap gap-2 py-2"
        style={{ borderLeftWidth: 3, borderLeftColor: toneColor }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Radar className="h-3.5 w-3.5 text-accent" />
          <span className="panel-title">个股八维全息评分雷达 & 买前组合边际体检</span>
          <span
            className="tag text-2xs font-medium"
            style={{ borderColor: toneColor, color: toneColor }}
          >
            {data.verdict}
          </span>
          <span className="num text-xs text-muted">
            全息综合{" "}
            <strong className={dimScoreColor(data.composite_score)}>
              {data.composite_score.toFixed(1)}
            </strong>
            /100
            <span className="ml-1.5 text-2xs text-faint">
              (顺风 {data.bull_dim_count} / 逆风 {data.bear_dim_count})
            </span>
          </span>
          <span className="tag text-2xs text-muted">{data.macro_profile.label}</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1 text-2xs text-muted">
            拟买金额
            <Select
              value={plannedAmount}
              onChange={(e) => setPlannedAmount(Number(e.target.value))}
              className="num rounded-xs border border-line bg-canvas px-1.5 py-0.5 text-2xs text-fg"
            >
              <option value={20000}>2万</option>
              <option value={50000}>5万</option>
              <option value={100000}>10万</option>
              <option value={200000}>20万</option>
            </Select>
          </label>
          <Button
            size="sm"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
            title="重算八维全息体检"
          >
            <RefreshCw className={`h-3 w-3 ${query.isFetching ? "animate-spin text-accent" : ""}`} />
            刷新
          </Button>
        </div>
      </div>

      <div className="space-y-2.5 p-3">
        {/* 八维卡片网格 */}
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          {data.dimensions.map((d) => (
            <div
              key={d.key}
              className="rounded-xs border border-line bg-canvas p-2.5"
              title={d.detail}
            >
              <div className="flex items-center justify-between gap-1 text-2xs">
                <span className="font-medium text-muted">{d.label}</span>
                <span className={`num font-semibold ${dimScoreColor(d.score)}`}>
                  {d.score.toFixed(0)}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-[1px] bg-line/60">
                <div
                  className="h-full transition-all"
                  style={{
                    width: `${Math.min(100, Math.max(4, d.score))}%`,
                    backgroundColor: dimBarColor(d.score),
                  }}
                />
              </div>
              <div className="mt-1 text-2xs font-medium text-fg">{d.status}</div>
              <p className="mt-0.5 line-clamp-2 text-2xs leading-snug text-faint">{d.detail}</p>
            </div>
          ))}
        </div>

        {/* 底部结论 + 买前组合边际影响条 */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xs border border-line bg-canvas/70 px-3 py-2 text-2xs">
          <div className="flex items-center gap-1.5 text-fg">
            {data.verdict_tone === "danger" ? (
              <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-down" />
            ) : data.verdict_tone === "ok" ? (
              <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-up" />
            ) : (
              <Activity className="h-3.5 w-3.5 shrink-0 text-accent" />
            )}
            <span>{data.action_note}</span>
          </div>

          <div className="num flex flex-wrap items-center gap-3 text-muted">
            <span>
              拟配仓位 <strong className="text-fg">{imp.planned_weight_pct.toFixed(1)}%</strong>
            </span>
            <span>
              预计热度增量 <strong className="text-fg">+{imp.estimated_heat_delta_pct.toFixed(2)}%</strong>
            </span>
            {imp.max_corr_position && (
              <span>
                最高持仓相关{" "}
                <strong
                  className={
                    imp.max_corr_position.corr >= 0.72
                      ? "text-danger"
                      : imp.max_corr_position.corr <= 0.15
                        ? "text-ok"
                        : "text-fg"
                  }
                >
                  {imp.max_corr_position.name} ({imp.max_corr_position.corr.toFixed(2)})
                </strong>
              </span>
            )}
            {data.industry && (
              <span>
                买后「{data.industry}」敞口{" "}
                <strong className={imp.post_same_industry_pct >= 35 ? "text-warn" : "text-fg"}>
                  {imp.post_same_industry_pct.toFixed(1)}%
                </strong>
              </span>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
