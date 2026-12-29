/**
 * 买前 6 项反冲动风控体检卡（PreTradeChecklistCard）：
 * 在用户拟开仓前自动核验：大盘闸门、公告/基本面排雷、盈亏比与上方套牢盘/SuperTrend、
 * 同赛道隐性集中度、两融/机构/期权资金画像以及个人连亏 Tilt 熔断。
 */

import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, RefreshCw, ShieldAlert, ShieldCheck, XCircle } from "lucide-react";
import { api } from "../../lib/api";

interface Props {
  symbol: string;
  entryPrice?: number;
  stopLoss?: number;
  targetPrice?: number;
  plannedAmount?: number;
  enabled?: boolean;
}

export function PreTradeChecklistCard({
  symbol,
  entryPrice,
  stopLoss,
  targetPrice,
  plannedAmount,
  enabled = true,
}: Props) {
  const [nonce, setNonce] = useState(0);

  const query = useQuery({
    queryKey: ["pre-trade-checklist", symbol, entryPrice, stopLoss, targetPrice, plannedAmount, nonce],
    queryFn: ({ signal }) =>
      api.getPreTradeChecklist(
        symbol,
        {
          entry_price: entryPrice,
          stop_loss: stopLoss,
          target_price: targetPrice,
          planned_amount: plannedAmount,
        },
        { signal }
      ),
    enabled: enabled && Boolean(symbol),
    placeholderData: keepPreviousData,
    staleTime: 25_000,
    retry: 0,
  });

  const d = query.data;

  const toneStyle =
    d?.verdict_tone === "ok"
      ? "border-ok/40 bg-ok/10 text-ok"
      : d?.verdict_tone === "danger"
        ? "border-danger/40 bg-danger/10 text-danger"
        : d?.verdict_tone === "warn"
          ? "border-warn/40 bg-warn/10 text-warn"
          : "border-accent/40 bg-accent/10 text-accent";

  return (
    <div className="panel">
      <div className="panel-head">
        <span className="panel-title inline-flex items-center gap-1.5">
          {d?.block_count ? (
            <ShieldAlert className="h-3.5 w-3.5 text-danger" />
          ) : (
            <ShieldCheck className="h-3.5 w-3.5 text-ok" />
          )}
          买入前风险检查（{d ? d.checks.length : 6} 项）
        </span>
        <div className="flex items-center gap-2">
          {d && (
            <span className="num text-2xs font-semibold text-fg-strong">
              综合评分 {d.readiness_score.toFixed(0)} 分
            </span>
          )}
          <button
            type="button"
            onClick={() => setNonce((n) => n + 1)}
            className="inline-flex items-center gap-1 rounded-sm border border-line bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
            title="按当前价位重新体检"
          >
            <RefreshCw className={`h-3 w-3 ${query.isFetching ? "animate-spin" : ""}`} />
            重检
          </button>
        </div>
      </div>

      {query.isLoading && !d ? (
        <div className="p-3 text-xs text-faint">正在执行 6 维买前风控核查...</div>
      ) : !d ? (
        <div className="p-3 text-xs text-faint">暂无法加载买前体检报告</div>
      ) : (
        <div className="space-y-2.5 p-3 text-xs">
          <div className={`flex flex-wrap items-center justify-between gap-2 rounded-sm border px-2.5 py-1.5 ${toneStyle}`}>
            <span className="font-semibold">{d.verdict}</span>
            <span className="num text-2xs">
              通过 {d.pass_count} · 警示 {d.warn_count} · 阻断 {d.block_count}
            </span>
          </div>

          <div className="grid grid-cols-3 gap-1.5 rounded-sm border border-line bg-canvas px-2 py-1.5 text-2xs">
            <div>
              <span className="text-faint">盈亏比：</span>
              <span
                className={`num font-semibold ${
                  d.risk_reward_ratio != null && d.risk_reward_ratio >= 2
                    ? "text-ok"
                    : d.risk_reward_ratio != null && d.risk_reward_ratio < 1.3
                      ? "text-danger"
                      : "text-warn"
                }`}
              >
                {d.risk_reward_ratio != null ? `${d.risk_reward_ratio.toFixed(2)}:1` : "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">上方套牢：</span>
              <span className={`num font-semibold ${d.overhead_supply_pct >= 35 ? "text-danger" : d.overhead_supply_pct >= 20 ? "text-warn" : "text-ok"}`}>
                {d.overhead_supply_pct.toFixed(1)}%
              </span>
            </div>
            <div>
              <span className="text-faint">SuperTrend：</span>
              <span className={`num font-semibold ${d.supertrend_dir === 1 ? "text-up" : d.supertrend_dir === -1 ? "text-down" : "text-muted"}`}>
                {d.supertrend_price != null ? d.supertrend_price.toFixed(2) : "—"}
              </span>
            </div>
          </div>

          <div className="space-y-1.5">
            {d.checks.map((item) => {
              const Icon =
                item.status === "pass"
                  ? CheckCircle2
                  : item.status === "block"
                    ? XCircle
                    : AlertTriangle;
              const iconColor =
                item.status === "pass"
                  ? "text-ok"
                  : item.status === "block"
                    ? "text-danger"
                    : "text-warn";
              return (
                <div
                  key={item.id}
                  className="flex items-start gap-2 rounded-sm border border-line/70 bg-canvas/70 px-2 py-1.5"
                >
                  <Icon className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${iconColor}`} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-fg-strong">{item.title}</span>
                      <span className={`text-2xs font-semibold ${iconColor}`}>
                        {item.status === "pass" ? "通过" : item.status === "block" ? "阻断" : "警示"}
                      </span>
                    </div>
                    <div className="mt-0.5 text-2xs leading-snug text-muted">{item.summary}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
