import { AlertTriangle, BarChart3, Bot, Search } from "lucide-react";
import { Button, DataState, SecuritySearchInput } from "../components/ui/primitives";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { QUICK_PICKS, LeftRightRadarChart } from "./TrendSidesPage.state";
import type { useTrendSidesPageState } from "./TrendSidesPage.state";

export function renderSideComparison(state: NonNullable<ReturnType<typeof useTrendSidesPageState>>) {
  const {
    navigate, symbolInput, setSymbolInput, lrPanelRef, lrQuery, selectTargetSymbol, lrData,
    riskColor,
  } = state;
  return (
    <section ref={lrPanelRef} className="panel">
      <div className="panel-head flex-wrap gap-2 py-2">
        <div>
          <span className="panel-title">左侧交易 vs 右侧交易双视角分析引擎</span>
          <span className="ml-2 text-xs text-faint">
            支持 URL ?symbol= 深链直达，支持代码 / 名称 / 拼音检索任意 A 股或 ETF 立即评测
          </span>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            selectTargetSymbol(symbolInput);
          }}
          className="flex flex-wrap items-center gap-2"
        >
          <div className="flex flex-wrap items-center gap-1">
            {QUICK_PICKS.map((q) => (
              <Button
                key={q.symbol}
                size="sm"
                variant={lrData?.symbol === q.symbol ? "primary" : "default"}
                onClick={() => selectTargetSymbol(q.symbol)}
              >
                {q.label}
              </Button>
            ))}
          </div>
          <div className="flex items-center gap-1.5">
            <SecuritySearchInput
              controlSize="sm"
              dropdownAlign="right"
              value={symbolInput}
              onChange={(nextSym) => setSymbolInput(nextSym)}
              onSelect={(item) => selectTargetSymbol(item.symbol)}
              placeholder="代码 / 名称 / 拼音"
              ariaLabel="左右侧评测证券代码"
              className="w-48"
            />
            <Button type="submit" size="sm" variant="primary" loading={lrQuery.isFetching}>
              {!lrQuery.isFetching && <Search className="h-3 w-3" />}
              评测
            </Button>
          </div>
        </form>
      </div>

      <DataState
        loading={lrQuery.isLoading && !lrData}
        error={lrQuery.error}
        onRetry={() => void lrQuery.refetch()}
        skeleton={<div className="p-6 text-center text-sm text-faint">正在计算六维评分…</div>}
      >
        {lrData && (
          <div className="space-y-4 p-4">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-line bg-canvas px-4 py-3">
              <div className="flex flex-wrap items-baseline gap-3">
                <button
                  type="button"
                  onClick={() => navigate(`/technical/${encodeURIComponent(lrData.symbol)}`)}
                  className="text-lg font-semibold text-fg-strong hover:underline"
                >
                  {lrData.name}
                </button>
                <span className="num text-sm text-faint">{lrData.symbol}</span>
                <span className="tag">{lrData.theme}</span>
                <span className={`num text-lg font-semibold ${trendClass(lrData.pct_chg)}`}>
                  {formatPrice(lrData.price, priceDigitsOf(lrData.symbol))} (
                  {formatPct(lrData.pct_chg)})
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-sm">
                {lrData.risk_radar && (
                  <span
                    className="tag"
                    style={{ color: riskColor, borderColor: riskColor }}
                    title={lrData.risk_radar.summary}
                  >
                    {lrData.risk_radar.label}
                  </span>
                )}
                {lrData.position_sizing && lrData.position_sizing.suggested_shares > 0 && (
                  <span
                    className="num tag text-muted"
                    title="按 50 万参考本金、单笔 1.5% 最大风控预算测算建议开仓头寸"
                  >
                    以损定仓参考：{lrData.position_sizing.suggested_shares}股 (
                    {lrData.position_sizing.position_weight_pct}%)
                  </span>
                )}
                <span className="text-muted">综合定性：</span>
                <span className="tag border-accent font-semibold text-accent">
                  {lrData.verdict}
                </span>
                <Button
                  size="sm"
                  onClick={() => navigate(`/technical/${encodeURIComponent(lrData.symbol)}`)}
                >
                  <BarChart3 className="h-3 w-3 text-accent" />
                  日K与筹码
                </Button>
                <Button
                  size="sm"
                  onClick={() => navigate(`/agents?symbol=${encodeURIComponent(lrData.symbol)}`)}
                >
                  <Bot className="h-3 w-3 text-accent" />
                  发起多空辩论
                </Button>
              </div>
            </div>

            <p className="text-base text-muted">{lrData.verdict_detail}</p>

            {/* 防接飞刀硬熔断告警横幅（使用系统危险色而非上涨红） */}
            {lrData.left_side.knife_risk_triggered && (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-sm border border-danger/50 bg-canvas px-3.5 py-2.5 text-sm text-fg-strong"
              >
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
                <div>
                  <div className="font-semibold text-danger">防接飞刀熔断机制已触发</div>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 text-fg">
                    {lrData.left_side.knife_warnings.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
              <div className="rounded-sm border border-line bg-canvas p-3.5 xl:col-span-4">
                <div className="flex items-center justify-between border-b border-line pb-2">
                  <div>
                    <div className="text-base font-semibold text-fg-strong">
                      左侧交易视角（安全边际）
                    </div>
                    <div className="text-xs text-faint">{lrData.left_side.safety_level}</div>
                  </div>
                  <div className="num text-lg font-semibold text-accent">
                    {lrData.left_side.score.toFixed(1)}
                  </div>
                </div>
                <div className="mt-3 space-y-2">
                  {lrData.left_side.factors.map((f) => (
                    <div key={f.name} className="flex items-center justify-between text-sm">
                      <div>
                        <span className="text-fg">{f.name}</span>
                        <div className="num text-xs text-faint">{f.value}</div>
                      </div>
                      <div className="text-right">
                        <span className="num font-medium text-fg-strong">{f.score}分</span>
                        <div className="text-2xs text-muted">{f.status}</div>
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-3 border-t border-line pt-2.5 text-xs leading-relaxed text-muted">
                  <span className="font-medium text-fg-strong">左侧执行计划：</span>
                  {lrData.left_side.action_plan.replace(
                    /(\d+(?:\.\d+)?)\s*~\s*\1(?=\s|元|支撑|区间|一带|$)/g,
                    "$1"
                  )}
                </div>
              </div>

              <div className="flex flex-col justify-between rounded-sm border border-line bg-canvas p-3.5 xl:col-span-4">
                <div className="text-center text-sm font-medium text-fg-strong">
                  左右侧六维结构雷达图
                </div>
                <LeftRightRadarChart radar={lrData.radar} />
                <div className="grid grid-cols-3 gap-2 border-t border-line pt-2.5 text-center text-xs">
                  <div>
                    <div className="text-faint">60日回撤</div>
                    <div className="num mt-0.5 font-medium down">
                      {lrData.metrics.drawdown_60d.toFixed(1)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-faint">20日超额(vs300)</div>
                    <div
                      className={`num mt-0.5 font-medium ${trendClass(
                        lrData.metrics.rel_strength_20d
                      )}`}
                    >
                      {formatPct(lrData.metrics.rel_strength_20d)}
                    </div>
                  </div>
                  <div>
                    <div className="text-faint">RSI / BIAS20</div>
                    <div className="num mt-0.5 font-medium text-fg">
                      {lrData.metrics.rsi14} / {lrData.metrics.bias20}%
                    </div>
                  </div>
                </div>
              </div>

              <div className="rounded-sm border border-line bg-canvas p-3.5 xl:col-span-4">
                <div className="flex items-center justify-between border-b border-line pb-2">
                  <div>
                    <div className="text-base font-semibold text-fg-strong">
                      右侧交易视角（趋势动量）
                    </div>
                    <div className="text-xs text-faint">{lrData.right_side.trend_stage}</div>
                  </div>
                  <div className="num text-lg font-semibold up">
                    {lrData.right_side.score.toFixed(1)}
                  </div>
                </div>
                <div className="mt-3 space-y-2">
                  {lrData.right_side.factors.map((f) => (
                    <div key={f.name} className="flex items-center justify-between text-sm">
                      <div>
                        <span className="text-fg">{f.name}</span>
                        <div className="num text-xs text-faint">{f.value}</div>
                      </div>
                      <div className="text-right">
                        <span className="num font-medium text-fg-strong">{f.score}分</span>
                        <div className="text-2xs text-muted">{f.status}</div>
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-3 grid grid-cols-3 gap-2 rounded-xs border border-line bg-panel px-2.5 py-2 text-center text-xs">
                  <div>
                    <div className="text-faint">ATR止损位</div>
                    <div className="num mt-0.5 font-medium text-warn">
                      {formatPrice(lrData.right_side.stop_loss_price, priceDigitsOf(lrData.symbol))}
                    </div>
                  </div>
                  <div>
                    <div className="text-faint">右侧目标参考</div>
                    <div className="num mt-0.5 font-medium up">
                      {formatPrice(lrData.right_side.target_price, priceDigitsOf(lrData.symbol))}
                    </div>
                  </div>
                  <div>
                    <div className="text-faint">测算盈亏比</div>
                    <div className="num mt-0.5 font-semibold text-accent">
                      {lrData.right_side.risk_reward_ratio}:1
                    </div>
                  </div>
                </div>
                <div className="mt-2.5 text-xs leading-relaxed text-muted">
                  <span className="font-medium text-fg-strong">右侧执行计划：</span>
                  {lrData.right_side.action_plan}
                </div>
              </div>
            </div>
          </div>
        )}
      </DataState>
    </section>
  );
}
