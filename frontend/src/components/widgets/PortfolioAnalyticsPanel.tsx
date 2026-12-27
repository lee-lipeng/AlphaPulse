/**
 * 模拟买卖流水账本、账户净值曲线 vs 沪深300 与 MAE/MFE 交易行为诊断面板（PortfolioAnalyticsPanel）：
 * 嵌入 DailyReviewPage，实现散户「录流水 → 看净值回撤 → 抓坐过山车/止损被洗盘毒瘤 → 策略归因」闭环。
 */

import { Activity, AlertTriangle, Download, Plus, Trash2, TrendingUp, Upload } from "lucide-react";
import { downloadApiFile, api } from "../../lib/api";
import { formatPct, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
import { Button, Input, NumberInput, SecuritySearchInput, Select } from "../ui/primitives";
import { usePortfolioAnalyticsState } from "./usePortfolioAnalyticsState";
import { EquityVsHs300Chart } from "./PortfolioAnalyticsPanel.EquityChart";

const STRATEGY_TAGS = ["主线低吸", "右侧突破", "弱转强打板", "VCP收缩", "左侧黄金坑", "持仓做T", "常规交易"];
const MARKET_STAGES = ["冰点期", "修复期", "发酵期", "高潮期", "分歧期", "退潮期"];

function fmtFixed(
  v: number | null | undefined,
  digits = 2,
  prefix = "",
  suffix = ""
): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `${prefix}${v.toFixed(digits)}${suffix}`;
}

export function PortfolioAnalyticsPanel() {
  const {
    symbol, setSymbol, side, setSide, price, setPrice, shares, setShares, stopLoss,
    setStopLoss, tradeDate, setTradeDate, strategyTag, setStrategyTag, marketStage,
    setMarketStage, thesis, setThesis, showImport, setShowImport, csvRawText, setCsvRawText,
    importStrategyTag, setImportStrategyTag, importSyncPos, setImportSyncPos, fileInputRef,
    recordMutation, deleteMutation, importMutation, handleImportFile, data, s, execs,
    handleSubmit,
  } = usePortfolioAnalyticsState();

  return (
    <div className="panel">
      <div className="panel-head flex-wrap gap-2">
        <span className="panel-title inline-flex items-center gap-1.5">
          <TrendingUp className="h-3.5 w-3.5 text-accent" />
          模拟买卖流水 · 净值曲线 vs 沪深300 · R倍数与 Playbook 行为诊断
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant={showImport ? "primary" : "default"}
            onClick={() => setShowImport((v) => !v)}
          >
            <Upload className="h-3 w-3" />
            导入券商 CSV
          </Button>
          <a
            href={api.getTradeExecutionsExportUrl()}
            download="alphapulse_executions.csv"
            onClick={(event) => {
              event.preventDefault();
              const { href, download } = event.currentTarget;
              void downloadApiFile(href, download).catch((error) => toast.error(error.message));
            }}
            className="inline-flex h-7 items-center gap-1 rounded-sm border border-line bg-surface px-2.5 text-xs text-fg transition-colors hover:border-accent hover:text-fg-strong"
          >
            <Download className="h-3 w-3" />
            导出 CSV
          </a>
        </div>
      </div>

      <div className="space-y-4 p-3 text-xs">
        {showImport && (
          <div className="space-y-2 rounded-sm border border-accent/40 bg-canvas p-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-medium text-fg-strong">
                券商成交明细一键导入（自动识别同花顺 / 东方财富 / 华泰 / 雪球 UTF-8 与 GBK 编码，自动幂等去重）
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  controlSize="sm"
                  value={importStrategyTag}
                  onChange={(e) => setImportStrategyTag(e.target.value)}
                >
                  <option value="券商导入">默认标签：券商导入</option>
                  {STRATEGY_TAGS.map((t) => (
                    <option key={t} value={t}>
                      默认标签：{t}
                    </option>
                  ))}
                </Select>
                <label className="inline-flex cursor-pointer items-center gap-1 text-2xs text-muted">
                  <input
                    type="checkbox"
                    checked={importSyncPos}
                    onChange={(e) => setImportSyncPos(e.target.checked)}
                  />
                  同步至当前模拟持仓
                </label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,.tsv,.txt"
                  className="hidden"
                  onChange={(e) => void handleImportFile(e)}
                />
                <Button
                  size="sm"
                  variant="primary"
                  loading={importMutation.isPending}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload className="h-3 w-3" />
                  选择本地 CSV/TSV 文件
                </Button>
              </div>
            </div>
            <textarea
              value={csvRawText}
              onChange={(e) => setCsvRawText(e.target.value)}
              rows={3}
              placeholder="也可直接从券商交割单/Excel 复制粘贴文本（包含：成交日期、证券代码、买卖标志、成交均价、成交数量，逗号或 Tab 分隔）"
              className="w-full rounded-sm border border-line bg-surface p-2 font-mono text-2xs text-fg outline-none focus:border-accent"
            />
            {csvRawText.trim() && (
              <div className="flex justify-end">
                <Button
                  size="sm"
                  variant="primary"
                  loading={importMutation.isPending}
                  onClick={() => importMutation.mutate({ raw_text: csvRawText })}
                >
                  解析并导入粘贴内容
                </Button>
              </div>
            )}
          </div>
        )}
        {/* 快速录单表单 */}
        <form onSubmit={handleSubmit} className="grid grid-cols-2 gap-2 rounded-sm border border-line bg-canvas p-2.5 md:grid-cols-8">
          <SecuritySearchInput
            value={symbol}
            onChange={(nextSym) => setSymbol(nextSym)}
            controlSize="sm"
            placeholder="代码 / 名称 / 拼音"
            ariaLabel="模拟买卖流水证券搜索"
            inputClassName="h-7 text-xs"
          />
          <Select
            controlSize="sm"
            value={side}
            onChange={(e) => setSide(e.target.value as "buy" | "sell" | "t_buy" | "t_sell")}
          >
            <option value="buy">买入开仓</option>
            <option value="sell">卖出平仓</option>
            <option value="t_buy">做T低买</option>
            <option value="t_sell">做T高卖</option>
          </Select>
          <NumberInput
            value={price}
            onChange={setPrice}
            placeholder="成交价"
            controlSize="sm"
          />
          <NumberInput
            value={shares}
            onChange={setShares}
            placeholder="股数"
            controlSize="sm"
          />
          <Input
            value={tradeDate}
            onChange={(e) => setTradeDate(e.target.value)}
            placeholder="日期 YYYY-MM-DD"
            className="h-7 text-xs"
          />
          <Select
            controlSize="sm"
            value={strategyTag}
            onChange={(e) => setStrategyTag(e.target.value)}
          >
            {STRATEGY_TAGS.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
          <Select
            controlSize="sm"
            value={marketStage}
            onChange={(e) => setMarketStage(e.target.value)}
          >
            {MARKET_STAGES.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
          <Button type="submit" size="sm" variant="primary" loading={recordMutation.isPending}>
            <Plus className="h-3.5 w-3.5" />
            记一笔
          </Button>
          <div className="col-span-2 grid grid-cols-1 gap-2 md:col-span-8 md:grid-cols-12">
            <div className="md:col-span-3">
              <NumberInput
                value={stopLoss}
                onChange={setStopLoss}
                placeholder="初始止损价（选填，用于计算 R 倍数）"
                controlSize="sm"
              />
            </div>
            <div className="md:col-span-9">
              <Input
                value={thesis}
                onChange={(e) => setThesis(e.target.value)}
                placeholder="交易逻辑 / 止损纪律备忘（可选）"
                className="h-7 text-xs"
              />
            </div>
          </div>
        </form>

        {/* KPI 指标条 */}
        {s && (
          <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">账户累计收益率</div>
              <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.total_return_pct ?? 0)}`}>
                {formatPct(s.total_return_pct ?? 0)}
              </div>
              <div className="num text-2xs text-faint">
                已实现 {fmtFixed(s.total_realized_pnl_yuan, 0, "¥")}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">最大回撤 / 夏普</div>
              <div
                className={`num mt-0.5 text-base font-semibold ${
                  s.max_drawdown_pct != null && s.max_drawdown_pct !== 0 ? "text-down" : "text-muted"
                }`}
              >
                {fmtFixed(s.max_drawdown_pct, 2, "", "%")}
              </div>
              <div className="num text-2xs text-muted">
                Sharpe {fmtFixed(s.sharpe_ratio, 2)}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">胜率 / 完整平仓</div>
              <div className="num mt-0.5 text-base font-semibold text-fg-strong">
                {fmtFixed(s.win_rate_pct, 1, "", "%")}
              </div>
              <div className="num text-2xs text-faint">
                {s.closed_trades ?? 0} 笔平仓 / {s.execution_count ?? 0} 条流水
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">盈亏比 / 盈利因子 (PF)</div>
              <div className="num mt-0.5 text-base font-semibold text-accent">
                {s.profit_loss_ratio != null && Number.isFinite(s.profit_loss_ratio)
                  ? `${s.profit_loss_ratio.toFixed(2)}:1`
                  : "—"}
                {s.profit_factor != null && (
                  <span className="ml-1.5 text-xs font-normal text-muted">
                    PF {s.profit_factor.toFixed(2)}
                  </span>
                )}
              </div>
              <div className="num text-2xs text-muted">
                均盈 {fmtFixed(s.avg_win_pct, 1, "+", "%")} / 均亏{" "}
                {fmtFixed(s.avg_loss_pct, 1, "-", "%")}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">单笔期望 / 平均 R 倍数</div>
              <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.expectancy_pct ?? 0)}`}>
                {fmtFixed(s.expectancy_pct, 2, (s.expectancy_pct ?? 0) >= 0 ? "+" : "", "%")}
                {s.avg_r_multiple != null && (
                  <span className="ml-1.5 text-xs text-accent">
                    ({s.avg_r_multiple >= 0 ? "+" : ""}
                    {s.avg_r_multiple.toFixed(2)}R)
                  </span>
                )}
              </div>
              <div className="text-2xs text-faint">
                {(s.r_sample_count ?? 0) > 0
                  ? `含止损样本 ${s.r_sample_count} 笔 · MAE ${fmtFixed(s.avg_mae_pct, 1, "", "%")}`
                  : `MAE ${fmtFixed(s.avg_mae_pct, 1, "", "%")} · 填止损解锁 R 倍数`}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">平均最大浮盈 (MFE)</div>
              <div
                className={`num mt-0.5 text-base font-semibold ${
                  s.avg_mfe_pct != null && s.avg_mfe_pct !== 0 ? trendClass(s.avg_mfe_pct) : "text-muted"
                }`}
              >
                {fmtFixed(s.avg_mfe_pct, 2, "+", "%")}
              </div>
              <div className="text-2xs text-faint">衡量止盈留存效率</div>
            </div>
          </div>
        )}

        {/* 净值曲线 + 行为毒瘤诊断 */}
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
          <div className="lg:col-span-8">
            <EquityVsHs300Chart points={data?.equity_curve ?? []} />
          </div>
          <div className="space-y-2 rounded-sm border border-line bg-canvas p-2.5 lg:col-span-4">
            <div className="inline-flex items-center gap-1 font-medium text-fg-strong">
              <Activity className="h-3.5 w-3.5 text-warn" />
              个人交易行为诊断
            </div>
            <div className="space-y-1.5">
              {(data?.behavior_diagnostics ?? []).map((msg, i) => (
                <div
                  key={i}
                  className="flex items-start gap-1.5 rounded-sm border border-line/70 bg-surface px-2 py-1.5 text-2xs leading-relaxed text-fg"
                >
                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-warn" />
                  <span>{msg}</span>
                </div>
              ))}
            </div>
            {(data?.strategy_attribution?.length ?? 0) > 0 && (
              <div className="pt-1">
                <div className="mb-1 text-2xs font-medium text-muted">Playbook 策略模式战绩归因</div>
                <table className="dt w-full text-2xs">
                  <thead>
                    <tr>
                      <th>Playbook</th>
                      <th className="text-right">笔数</th>
                      <th className="text-right">胜率</th>
                      <th className="text-right">PF / 均R</th>
                      <th className="text-right">累计盈亏</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data!.strategy_attribution.map((r) => (
                      <tr key={r.label}>
                        <td>{r.label}</td>
                        <td className="num text-right">{r.trades}</td>
                        <td className="num text-right">{fmtFixed(r.win_rate_pct, 0, "", "%")}</td>
                        <td className="num text-right text-muted">
                          {r.profit_factor != null ? r.profit_factor.toFixed(1) : "—"}
                          {r.avg_r_multiple != null
                            ? ` / ${r.avg_r_multiple >= 0 ? "+" : ""}${r.avg_r_multiple.toFixed(1)}R`
                            : ""}
                        </td>
                        <td className={`num text-right ${trendClass(r.total_pnl_yuan ?? 0)}`}>
                          {fmtFixed(
                            r.total_pnl_yuan,
                            0,
                            (r.total_pnl_yuan ?? 0) >= 0 ? "+" : ""
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* P2：个人交易 × 市场环境交叉归因（情绪 / 宽度 / 全球 VIX） */}
            {data?.environment_attribution &&
              (data.environment_attribution.sentiment_regime.length > 0 ||
                data.environment_attribution.breadth_regime.length > 0 ||
                data.environment_attribution.global_vix_regime.length > 0) && (
                <div className="pt-1">
                  <div className="mb-1 text-2xs font-medium text-muted">
                    市场环境交叉归因（情绪 / 宽度 / 全球 VIX）
                  </div>
                  <table className="dt w-full text-2xs">
                    <thead>
                      <tr>
                        <th>环境分区</th>
                        <th className="text-right">笔数</th>
                        <th className="text-right">胜率</th>
                        <th className="text-right">均收益</th>
                        <th className="text-right">累计盈亏</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[
                        ...data.environment_attribution.sentiment_regime.map((r) => ({ ...r, _dim: "sent" })),
                        ...data.environment_attribution.breadth_regime.map((r) => ({ ...r, _dim: "breadth" })),
                        ...data.environment_attribution.global_vix_regime.map((r) => ({ ...r, _dim: "vix" })),
                      ].map((r) => (
                        <tr key={`env-${r._dim}-${r.label}`}>
                          <td>{r.label}</td>
                          <td className="num text-right">{r.trades}</td>
                          <td
                            className={`num text-right ${
                              r.win_rate_pct >= 60
                                ? "text-up"
                                : r.win_rate_pct <= 40
                                  ? "text-down"
                                  : ""
                            }`}
                          >
                            {fmtFixed(r.win_rate_pct, 0, "", "%")}
                          </td>
                          <td className={`num text-right ${trendClass(r.avg_pnl_pct ?? 0)}`}>
                            {fmtFixed(
                              r.avg_pnl_pct,
                              1,
                              (r.avg_pnl_pct ?? 0) >= 0 ? "+" : "",
                              "%"
                            )}
                          </td>
                          <td className={`num text-right ${trendClass(r.total_pnl_yuan ?? 0)}`}>
                            {fmtFixed(
                              r.total_pnl_yuan,
                              0,
                              (r.total_pnl_yuan ?? 0) >= 0 ? "+" : ""
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
          </div>
        </div>

        {/* 逐笔平仓 MAE/MFE 与最新买卖流水 */}
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div className="overflow-x-auto rounded-sm border border-line">
            <div className="border-b border-line bg-canvas px-2.5 py-1.5 text-2xs font-medium text-fg-strong">
              已平仓 MAE / MFE & 平仓后5日反弹检测（最近 15 笔）
            </div>
            <table className="dt w-full text-2xs">
              <thead>
                <tr>
                  <th>标的</th>
                  <th>区间</th>
                  <th className="text-right">收益 / R</th>
                  <th className="text-right">MAE(最亏)</th>
                  <th className="text-right">MFE(最盈)</th>
                  <th className="text-right">平后5日</th>
                </tr>
              </thead>
              <tbody>
                {(data?.closed_trade_diagnostics ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-4 text-center text-faint">
                      暂无已配对平仓记录
                    </td>
                  </tr>
                ) : (
                  (data?.closed_trade_diagnostics ?? []).slice(0, 15).map((t, idx) => (
                    <tr key={`${t.symbol}-${t.close_date || idx}-${idx}`}>
                      <td>
                        <span className="font-medium text-fg-strong">{t.name}</span>
                        <span className="ml-1 text-faint">{t.strategy_tag}</span>
                      </td>
                      <td className="num text-faint">
                        {(t.open_date || "").slice(5)}→{(t.close_date || "").slice(5)}
                      </td>
                      <td className={`num text-right font-semibold ${trendClass(t.pnl_pct ?? 0)}`}>
                        {formatPct(t.pnl_pct ?? 0)}
                        {t.r_multiple != null && (
                          <span className="ml-1 text-2xs font-normal text-accent">
                            ({t.r_multiple >= 0 ? "+" : ""}
                            {t.r_multiple.toFixed(1)}R)
                          </span>
                        )}
                      </td>
                      <td className="num text-right text-warn">{fmtFixed(t.mae_pct, 1, "", "%")}</td>
                      <td className="num text-right text-ok">{fmtFixed(t.mfe_pct, 1, "+", "%")}</td>
                      <td className="num text-right text-muted">
                        {t.post5_rebound_pct != null && Number.isFinite(t.post5_rebound_pct)
                          ? `${t.post5_rebound_pct >= 0 ? "+" : ""}${t.post5_rebound_pct.toFixed(1)}%`
                          : "—"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <div className="overflow-x-auto rounded-sm border border-line">
            <div className="border-b border-line bg-canvas px-2.5 py-1.5 text-2xs font-medium text-fg-strong">
              近期模拟买卖流水（{execs.length} 条）
            </div>
            <table className="dt w-full text-2xs">
              <thead>
                <tr>
                  <th>日期</th>
                  <th>标的</th>
                  <th>方向</th>
                  <th className="text-right">价格×股数</th>
                  <th className="text-right">实现盈亏</th>
                  <th className="text-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {execs.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-4 text-center text-faint">
                      暂未录入模拟流水
                    </td>
                  </tr>
                ) : (
                  execs.slice(0, 15).map((ex) => (
                    <tr key={ex.id}>
                      <td className="num text-faint">{ex.trade_date}</td>
                      <td>
                        <span className="font-medium text-fg-strong">{ex.name}</span>
                        <span className="ml-1 text-faint">{ex.symbol}</span>
                      </td>
                      <td>
                        <span
                          className={`rounded px-1 py-0.5 ${
                            ex.side === "buy" || ex.side === "t_buy"
                              ? "bg-up/15 text-up"
                              : "bg-down/15 text-down"
                          }`}
                        >
                          {ex.side === "buy"
                            ? "买入"
                            : ex.side === "sell"
                              ? "卖出"
                              : ex.side === "t_buy"
                                ? "做T买"
                                : "做T卖"}
                        </span>
                      </td>
                      <td className="num text-right">
                        {ex.price.toFixed(2)} × {ex.shares}
                      </td>
                      <td
                        className={`num text-right ${
                          ex.realized_pnl_yuan != null ? trendClass(ex.realized_pnl_yuan) : "text-faint"
                        }`}
                      >
                        {ex.realized_pnl_yuan != null
                          ? `${ex.realized_pnl_yuan >= 0 ? "+" : ""}${ex.realized_pnl_yuan.toFixed(0)}元`
                          : "—"}
                      </td>
                      <td className="text-right">
                        <button
                          type="button"
                          onClick={() => deleteMutation.mutate(ex.id)}
                          className="text-faint hover:text-danger"
                          title="删除流水"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
