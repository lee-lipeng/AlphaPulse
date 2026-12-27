/**
 * 个股技术分析、多周期共振、五档盘口、巨潮公告排雷与以损定仓工作台（TechnicalPage · v2.0）：
 * - 接入全局单连接 WebSocket 实时行情（useQuote + TickCell 跳动闪烁）并动态更新窗口标题；
 * - 切换标的时隔离交易表单及请求，只有同一标的和复权口径可暂留上一帧 K 线；
 * - 顶部三栏精简合并为双行紧凑工具头，K 线主图首屏上移约 80px；
 * - 风险徽章与盈亏比全面切换为系统语义色（ok / warn / danger），消除与行情涨跌色混淆；
 * - 预警价与以损定仓接入表单级输入校验与全局 Toast 反馈。
 */

import { useParams } from "react-router-dom";
import { Calculator, ExternalLink, Sparkles } from "lucide-react";
import { StockDiagnosisDrawer } from "../components/ai/StockDiagnosisDrawer";
import { ThemeLeaderModal } from "../components/modals/ThemeLeaderModal";
import { RedlineSandboxModal } from "../components/widgets/RedlineSandboxModal";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { HistoryRhymesCard } from "../components/widgets/HistoryRhymesCard";
import { Button, NumberInput, Segmented } from "../components/ui/primitives";
import { sanitizeExternalUrl } from "../lib/env";
import { useChartControls } from "./TechnicalPage.shared";
import { renderOrderBook } from "./TechnicalPage.OrderBook";
import { renderPriceCharts } from "./TechnicalPage.PriceCharts";
import { renderToolbar } from "./TechnicalPage.Toolbar";
import { useTechnicalWorkspaceState } from "./TechnicalPage.state";

export function TechnicalPage() {
  const { symbol = "600519.SH" } = useParams();
  const normalized = symbol.trim().toUpperCase();
  const controls = useChartControls();
  return <TechnicalWorkspace key={normalized} symbol={normalized} controls={controls} />;
}

function TechnicalWorkspace(props: Parameters<typeof useTechnicalWorkspaceState>[0]) {
  const state = useTechnicalWorkspaceState(props);
  const { symbol, inspectorOpen, setInspectorOpen, inspectorTab, setInspectorTab, redlineOpen, setRedlineOpen,
    themeModalConcept, setThemeModalConcept, adoptingPlan, capitalEditedRef, sizerEditedRef,
    sizerCapital, setSizerCapital, sizerRiskPct, setSizerRiskPct, sizerEntry, setSizerEntry,
    sizerStop, setSizerStop, sizerTarget, setSizerTarget, sizerError, sizerBusy, sizerResult,
    resetSizerResult, klineQuery, data, isCurrentData, currentSymbol, handleRunSizer, handleAddSizerToPortfolio,
    handleAdoptTradePlan, risk, priceDigits, riskSemanticColor,
  } = state;

  return (
    <div className="space-y-3">{renderToolbar(state)}<div className="grid grid-cols-1 gap-4 @[860px]/main:grid-cols-12">
        <div
          className={`min-w-0 space-y-4 ${
            inspectorOpen
              ? "@[860px]/main:col-span-8 @[1600px]/main:col-span-9"
              : "@[860px]/main:col-span-12"
          }`}
        >{renderPriceCharts(state)}{renderOrderBook(state)}{data && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title">最新公告与风险提示</span>
                  <span className="panel-meta" style={{ color: riskSemanticColor }}>
                    {risk?.label || "常态"}
                  </span>
                </div>
                <div className="space-y-2 p-3 text-xs">
                  {risk?.abnormal_monitor && (
                    <div
                      className={`rounded-sm border px-2.5 py-1.5 text-xs ${
                        risk.abnormal_monitor.is_severe
                          ? "border-danger/60 bg-danger/10 text-danger"
                          : "border-warn/60 bg-warn/10 text-warn"
                      }`}
                    >
                      <strong>交易所官方{risk.abnormal_monitor.monitor_label}监控</strong> · 监控区间{" "}
                      <span className="num">
                        {risk.abnormal_monitor.start_date} ~ {risk.abnormal_monitor.end_date}
                      </span>
                    </div>
                  )}
                  {risk && (risk.red_flags.length > 0 || risk.yellow_flags.length > 0) && (
                    <div className="space-y-1 rounded-sm border border-line bg-canvas p-2">
                      {risk.red_flags.map((f, i) => (
                        <div key={`rf-${i}`} className="text-danger">
                          · {f}
                        </div>
                      ))}
                      {risk.yellow_flags.map((f, i) => (
                        <div key={`yf-${i}`} className="text-warn">
                          · {f}
                        </div>
                      ))}
                    </div>
                  )}
                  {risk?.announcements && risk.announcements.length > 0 ? (
                    <div className="max-h-48 space-y-1.5 overflow-y-auto">
                      {risk.announcements.slice(0, 6).map((ann) => (
                        <div
                          key={ann.ann_id}
                          className="flex items-start justify-between gap-2 border-b border-line pb-1.5 last:border-b-0"
                        >
                          <div className="min-w-0">
                            <span
                              className={`mr-1.5 text-2xs ${
                                ann.risk_level === "red"
                                  ? "text-danger"
                                  : ann.risk_level === "yellow"
                                    ? "text-warn"
                                    : "text-muted"
                              }`}
                            >
                              [{ann.category}]
                            </span>
                            {(() => {
                              const safeUrl = sanitizeExternalUrl(ann.url);
                              return safeUrl ? (
                                <a
                                  href={safeUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-fg hover:text-accent"
                                >
                                  <span className="line-clamp-1">{ann.title}</span>
                                  <ExternalLink className="h-3 w-3 shrink-0" />
                                </a>
                              ) : (
                                <span className="text-fg">{ann.title}</span>
                              );
                            })()}
                          </div>
                          <span className="num shrink-0 text-2xs text-faint">
                            {ann.publish_date}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="py-4 text-faint">
                      {risk?.summary || "指数/ETF 或近期无巨潮风险公告记录"}
                    </div>
                  )}
                </div>
              </div>

              <div className="panel">
                <div className="panel-head">
                  <span className="panel-title inline-flex items-center gap-1.5">
                    <Calculator className="h-3.5 w-3.5 text-accent" />
                    仓位计算器（以损定仓）
                  </span>
                  <span className="panel-meta">含印花税/佣金摩擦</span>
                </div>
                <form onSubmit={(e) => void handleRunSizer(e)} className="space-y-2.5 p-3 text-xs">
                  <div className="grid grid-cols-2 gap-2">
                    <label className="space-y-0.5">
                      <span className="text-faint">总本金 (元)</span>
                      <NumberInput
                        controlSize="sm"
                        step={10000}
                        min={1000}
                        value={sizerCapital}
                        onChange={(v) => {
                          capitalEditedRef.current = true;
                          resetSizerResult();
                          setSizerCapital(v);
                        }}
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-faint">单笔容忍亏损 (%)</span>
                      <NumberInput
                        controlSize="sm"
                        step={0.25}
                        min={0.1}
                        max={20}
                        value={sizerRiskPct}
                        onChange={(v) => {
                          resetSizerResult();
                          setSizerRiskPct(v);
                        }}
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-faint">计划买入价</span>
                      <NumberInput
                        controlSize="sm"
                        step={priceDigits === 3 ? 0.005 : 0.1}
                        precision={priceDigits}
                        value={sizerEntry}
                        onChange={(v) => {
                          sizerEditedRef.current = true;
                          resetSizerResult();
                          setSizerEntry(v);
                        }}
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-faint">硬止损价</span>
                      <NumberInput
                        controlSize="sm"
                        step={priceDigits === 3 ? 0.005 : 0.1}
                        precision={priceDigits}
                        value={sizerStop}
                        onChange={(v) => {
                          sizerEditedRef.current = true;
                          resetSizerResult();
                          setSizerStop(v);
                        }}
                      />
                    </label>
                  </div>
                  <div className="flex items-end gap-2">
                    <label className="flex-1 space-y-0.5">
                      <span className="text-faint">预期目标价 (测算赔率)</span>
                      <NumberInput
                        controlSize="sm"
                        step={priceDigits === 3 ? 0.005 : 0.1}
                        precision={priceDigits}
                        value={sizerTarget}
                        onChange={(v) => {
                          sizerEditedRef.current = true;
                          resetSizerResult();
                          setSizerTarget(v);
                        }}
                      />
                    </label>
                    <Button type="submit" size="sm" variant="primary" loading={sizerBusy} disabled={klineQuery.isPlaceholderData}>
                      测算头寸
                    </Button>
                  </div>

                  {sizerError && (
                    <div role="alert" className="field-error">
                      {sizerError}
                    </div>
                  )}

                  {sizerResult && (
                    <div className="space-y-1.5 rounded-sm border border-line bg-canvas p-2.5">
                      <div className="flex items-center justify-between">
                        <span className="text-muted">建议买入股数</span>
                        <span className="num text-md font-semibold text-accent">
                          {sizerResult.suggested_shares} 股 ({sizerResult.suggested_lots} 手 ·{" "}
                          {sizerResult.position_weight_pct}%)
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-xs">
                        <span className="text-muted">
                          最大亏损 {sizerResult.actual_max_loss_yuan} 元 ({sizerResult.actual_risk_pct}%)
                        </span>
                        {sizerResult.risk_reward_ratio != null && (
                          <span
                            className={`num font-medium ${
                              sizerResult.risk_reward_ratio >= 2.0 ? "text-ok" : "text-warn"
                            }`}
                          >
                            净盈亏比 {sizerResult.risk_reward_ratio}:1
                          </span>
                        )}
                      </div>
                      {sizerResult.warnings.map((w, i) => (
                        <div key={i} className="text-xs text-warn">
                          · {w}
                        </div>
                      ))}
                      {sizerResult.suggested_shares > 0 && (
                        <div className="mt-1 grid grid-cols-2 gap-1.5">
                          <Button
                            size="sm"
                            onClick={() => void handleAddSizerToPortfolio()}
                            disabled={klineQuery.isPlaceholderData}
                            className="justify-center"
                          >
                            记入模拟持仓
                          </Button>
                          <Button
                            size="sm"
                            variant="primary"
                            loading={adoptingPlan}
                            disabled={klineQuery.isPlaceholderData}
                            onClick={() =>
                              void handleAdoptTradePlan({
                                entry: sizerResult.entry_price,
                                stop: sizerResult.stop_loss_price,
                                target: sizerResult.target_price,
                                shares: sizerResult.suggested_shares,
                                addToPortfolio: true,
                                thesis: `以损定仓方案 (${sizerResult.suggested_shares}股 · 风险${sizerResult.actual_risk_pct}%)`,
                              })
                            }
                            className="justify-center"
                            title="一键写入自选预警 + 模拟持仓 + 复盘交易日志"
                          >
                            {!adoptingPlan && <Sparkles className="h-3 w-3" />}
                            一键保存交易计划
                          </Button>
                        </div>
                      )}
                    </div>
                  )}
                </form>
              </div>
            </div>
          )}
        </div>

        {/* 右侧可折叠双模决策研判栏：历史相似 K 线量化扇形 + AI 深度诊股 */}
        {inspectorOpen && (
          <div className="flex min-h-[480px] min-w-0 flex-col gap-2.5 @[860px]/main:sticky @[860px]/main:top-0 @[860px]/main:col-span-4 @[860px]/main:h-[calc(100vh-7.5rem)] @[1600px]/main:col-span-3">
            <div className="panel flex items-center justify-between gap-2 px-3 py-2">
              <Segmented<"rhymes" | "ai">
                size="sm"
                ariaLabel="右侧研判面板切换"
                value={inspectorTab}
                onChange={setInspectorTab}
                options={[
                  { value: "rhymes", label: "相似走势" },
                  { value: "ai", label: "AI 诊股" },
                ]}
              />
              <button
                type="button"
                onClick={() => setInspectorOpen(false)}
                className="text-2xs text-faint transition-colors hover:text-fg-strong"
                title="收起研判侧栏"
              >
                收起
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {inspectorTab === "rhymes" ? (
                isCurrentData ? (
                  <ErrorBoundary resetKey={`rhymes-${currentSymbol}`}>
                    <HistoryRhymesCard symbol={currentSymbol} />
                  </ErrorBoundary>
                ) : (
                  <div className="p-4 text-center text-xs text-faint">待主图加载后匹配历史相似走势…</div>
                )
              ) : (
                <div className="h-full">
                  <StockDiagnosisDrawer symbol={currentSymbol} name={data?.name || symbol} />
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* v4.0 同题材四维身位比价浮层（点击任意概念胶囊打开） */}
      <ThemeLeaderModal
        open={Boolean(themeModalConcept)}
        concept={themeModalConcept}
        focusSymbol={currentSymbol}
        onClose={() => setThemeModalConcept("")}
      />
      <RedlineSandboxModal
        symbol={redlineOpen ? currentSymbol : null}
        onClose={() => setRedlineOpen(false)}
      />
    </div>
  );
}
