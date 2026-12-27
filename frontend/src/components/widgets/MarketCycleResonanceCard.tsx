/**
 * 跨市场五维周期顶底共振温度计（MarketCycleResonanceCard）：
 * 聚合市场宽度(28%)、ETF期权PCR/QVIX(24%)、中金所机构净多空(18%)、国家队宽基资金(15%)、宏观ERP/基差(15%)，
 * 直观给出 0-100 周期温度、左侧黄金坑 / 右侧顶背离共振警示与仓位纪律建议。
 */

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Gauge, RefreshCw } from "lucide-react";
import { api } from "../../lib/api";

function tempColorClass(temp: number): string {
  if (temp <= 25) return "text-ok";
  if (temp <= 42) return "text-accent";
  if (temp <= 65) return "text-fg-strong";
  if (temp <= 78) return "text-warn";
  return "text-danger";
}

function tempBarColor(temp: number): string {
  if (temp <= 25) return "var(--color-ok)";
  if (temp <= 42) return "var(--color-accent)";
  if (temp <= 65) return "var(--color-muted)";
  if (temp <= 78) return "var(--color-warn)";
  return "var(--color-danger)";
}

export function MarketCycleResonanceCard({ compact = false }: { compact?: boolean }) {
  const query = useQuery({
    queryKey: ["market-cycle-resonance"],
    queryFn: ({ signal }) => api.getMarketCycleResonance({ signal }),
    staleTime: 60_000,
    retry: 0,
  });

  const d = query.data;

  return (
    <div className="panel">
      <div className="panel-head">
        <span className="panel-title inline-flex items-center gap-1.5">
          <Gauge className="h-3.5 w-3.5 text-accent" />
          大盘强弱晴雨表
          <span
            className="tag text-2xs font-normal text-muted"
            title="衡量中线周期顶底与左侧配置水位，与「盘中机会」的日内短线进攻闸门分属不同决策周期"
          >
            中线配置水位
          </span>
        </span>
        <div className="flex items-center gap-2 text-2xs text-faint">
          {d && <span>截至 {d.as_of}</span>}
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="inline-flex items-center gap-1 rounded-sm border border-line bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
            title="刷新五维周期温度"
          >
            <RefreshCw className={`h-3 w-3 ${query.isFetching ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {query.isLoading && !d ? (
        <div className="p-3 text-xs text-faint">正在聚合市场宽度、期权 PCR、中金所机构、宽基 ETF 与宏观 ERP...</div>
      ) : !d ? (
        <div className="p-3 text-xs text-faint">暂无法获取五维周期共振数据</div>
      ) : (
        <div className="space-y-3 p-3">
          {/* 顶栏温度条与状态结论 */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-line bg-canvas px-3 py-2">
            <div className="flex items-baseline gap-2.5">
              <span className={`num text-2xl font-bold leading-none ${tempColorClass(d.temperature_score)}`}>
                {d.temperature_score.toFixed(1)}
              </span>
              <span className="text-2xs text-faint">/ 100°</span>
              <span className={`text-xs font-semibold ${tempColorClass(d.temperature_score)}`}>
                {d.regime_label}
              </span>
            </div>
            <div
              className="text-xs text-fg"
              title="中线波段配置建议；盘中短线打板/接力请以「盘中机会」总闸门为准"
            >
              <span className="text-faint">中线配置建议：</span>
              <strong className="font-medium text-fg-strong">{d.position_advice}</strong>
            </div>
          </div>

          {/* 0-100 连续温标进度条 */}
          <div className="space-y-1">
            <div className="relative h-2 w-full overflow-hidden rounded-full bg-canvas">
              <div
                className="h-full rounded-full transition-all duration-300"
                style={{
                  width: `${Math.max(4, Math.min(100, d.temperature_score))}%`,
                  background: `linear-gradient(90deg, var(--color-ok), var(--color-accent) 40%, var(--color-warn) 72%, var(--color-danger))`,
                }}
              />
            </div>
            <div className="flex justify-between text-2xs text-faint">
              <span>0 极度冰点(黄金坑)</span>
              <span>25 蓄势</span>
              <span>50 中性震荡</span>
              <span>75 拥挤止盈</span>
              <span>100 过热顶背离</span>
            </div>
          </div>

          {/* 共振告警条 */}
          {d.resonance_alerts.length > 0 && (
            <div className="space-y-1">
              {d.resonance_alerts.map((msg, idx) => (
                <div
                  key={idx}
                  className="flex items-start gap-1.5 rounded-sm border border-warn/40 bg-warn/10 px-2.5 py-1.5 text-2xs text-fg"
                >
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
                  <span>{msg}</span>
                </div>
              ))}
            </div>
          )}

          {/* 五维细分得分矩阵 */}
          <div className={`grid gap-2 ${compact ? "grid-cols-2 lg:grid-cols-5" : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-5"}`}>
            {d.dimensions.map((dim) => (
              <div key={dim.id} className="rounded-sm border border-line bg-canvas p-2">
                <div className="flex items-center justify-between text-2xs">
                  <span className="font-medium text-fg-strong">{dim.name}</span>
                  <span className="num text-faint">{dim.weight_pct}%</span>
                </div>
                <div className="mt-1 flex items-baseline justify-between">
                  <span className={`num text-sm font-semibold ${tempColorClass(dim.temperature)}`}>
                    {dim.temperature.toFixed(0)}°
                  </span>
                  <span className="truncate pl-1 text-2xs text-muted">{dim.signal}</span>
                </div>
                <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-surface">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.max(4, Math.min(100, dim.temperature))}%`,
                      backgroundColor: tempBarColor(dim.temperature),
                    }}
                  />
                </div>
                <div className="mt-1 line-clamp-2 text-2xs leading-snug text-faint" title={dim.detail}>
                  {dim.detail}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
