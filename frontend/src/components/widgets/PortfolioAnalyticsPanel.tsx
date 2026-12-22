/**
 * 模拟买卖流水账本、账户净值曲线 vs 沪深300 与 MAE/MFE 交易行为诊断面板（PortfolioAnalyticsPanel）：
 * 嵌入 DailyReviewPage，实现散户「录流水 → 看净值回撤 → 抓坐过山车/止损被洗盘毒瘤 → 策略归因」闭环。
 */

import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, AlertTriangle, Download, Plus, Trash2, TrendingUp, Upload } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { readFileAsBase64 } from "../../lib/exportDoc";
import { formatPct, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
import type { PortfolioEquityPoint } from "../../types/market";
import { Button, Input, NumberInput, Select } from "../ui/primitives";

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

function EquityVsHs300Chart({ points }: { points: PortfolioEquityPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (points.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          confine: true,
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const pt = points[idx];
            if (!pt) return "";
            return [
              `<div style="font-weight:600;margin-bottom:3px;color:${t.fgStrong}">${pt.trade_date}</div>`,
              `<div style="color:${t.accent}">模拟账户收益：<b>${pt.return_pct >= 0 ? "+" : ""}${pt.return_pct.toFixed(2)}%</b> (¥${pt.equity.toLocaleString("zh-CN")})</div>`,
              pt.benchmark_return_pct != null
                ? `<div style="color:${t.muted}">沪深300基准：<b>${pt.benchmark_return_pct >= 0 ? "+" : ""}${pt.benchmark_return_pct.toFixed(2)}%</b></div>`
                : "",
              `<div style="color:${t.danger}">动态回撤：<b>${pt.drawdown_pct.toFixed(2)}%</b></div>`,
            ]
              .filter(Boolean)
              .join("");
          },
        }),
        legend: {
          top: 0,
          left: "center",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 12,
        },
        grid: { left: 48, right: 44, top: 30, bottom: 24 },
        xAxis: {
          type: "category",
          data: points.map((p) => p.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            name: "收益(%)",
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, formatter: "{value}%" },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "回撤(%)",
            max: 0,
            nameTextStyle: { color: t.faint, fontSize: 10 },
            axisLabel: { color: t.faint, fontSize: 10, formatter: "{value}%" },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "模拟账户收益(%)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { width: 2, color: t.accent },
            areaStyle: { color: dyn.accentArea, opacity: 0.2 },
            data: points.map((p) => p.return_pct),
          },
          {
            name: "沪深300基准(%)",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { width: 1.5, type: "dashed", color: t.muted },
            data: points.map((p) => p.benchmark_return_pct),
          },
          {
            name: "回撤(%)",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 8,
            itemStyle: { color: t.danger, opacity: 0.32 },
            data: points.map((p) => p.drawdown_pct),
          },
        ],
      };
    },
    [points]
  );

  if (points.length === 0) {
    return (
      <div className="flex h-[200px] items-center justify-center rounded-[3px] border border-dashed border-line text-xs text-faint">
        录入至少一笔模拟买卖流水后，将自动绘制账户净值 vs 沪深300 收益回撤曲线
      </div>
    );
  }
  return <div ref={domRef} className="h-[200px] w-full" />;
}

export function PortfolioAnalyticsPanel() {
  const queryClient = useQueryClient();
  const [symbol, setSymbol] = useState("");
  const [side, setSide] = useState<"buy" | "sell" | "t_buy" | "t_sell">("buy");
  const [price, setPrice] = useState("");
  const [shares, setShares] = useState("100");
  const [stopLoss, setStopLoss] = useState("");
  const [tradeDate, setTradeDate] = useState("");
  const [strategyTag, setStrategyTag] = useState("主线低吸");
  const [marketStage, setMarketStage] = useState("发酵期");
  const [thesis, setThesis] = useState("");
  const [showImport, setShowImport] = useState(false);
  const [csvRawText, setCsvRawText] = useState("");
  const [importStrategyTag, setImportStrategyTag] = useState("券商导入");
  const [importSyncPos, setImportSyncPos] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const analyticsQuery = useQuery({
    queryKey: ["portfolio-analytics"],
    queryFn: ({ signal }) => api.getPortfolioAnalytics(180, { signal }),
    staleTime: 30_000,
  });

  const execsQuery = useQuery({
    queryKey: ["portfolio-executions"],
    queryFn: ({ signal }) => api.listTradeExecutions(60, undefined, { signal }),
    staleTime: 30_000,
  });

  const recordMutation = useMutation({
    mutationFn: () =>
      api.recordTradeExecution({
        symbol: symbol.trim(),
        side,
        price: Number(price),
        shares: Math.round(Number(shares)),
        trade_date: tradeDate.trim() || undefined,
        strategy_tag: strategyTag,
        market_stage: marketStage,
        thesis: thesis.trim(),
        stop_loss: Number(stopLoss) > 0 ? Number(stopLoss) : null,
        sync_position: true,
      }),
    onSuccess: () => {
      toast.ok("已记录模拟买卖流水并同步模拟持仓");
      setSymbol("");
      setPrice("");
      setStopLoss("");
      setThesis("");
      void queryClient.invalidateQueries({ queryKey: ["portfolio-analytics"] });
      void queryClient.invalidateQueries({ queryKey: ["portfolio-executions"] });
      void queryClient.invalidateQueries({ queryKey: ["portfolio"] });
    },
    onError: (err: Error) => {
      toast.error(err.message || "录入流水失败");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => api.deleteTradeExecution(id),
    onSuccess: () => {
      toast.ok("已删除该笔流水");
      void queryClient.invalidateQueries({ queryKey: ["portfolio-analytics"] });
      void queryClient.invalidateQueries({ queryKey: ["portfolio-executions"] });
    },
  });

  const importMutation = useMutation({
    mutationFn: (payload: { raw_text?: string; content_base64?: string }) =>
      api.importTradeExecutionsCsv({
        ...payload,
        default_strategy_tag: importStrategyTag,
        sync_position: importSyncPos,
        deduplicate: true,
      }),
    onSuccess: (res) => {
      if (res.imported > 0) {
        toast.ok(
          `成功导入 ${res.imported} 笔成交（跳过重复 ${res.skipped_duplicates}、非交易行 ${res.skipped_non_trade}）`
        );
        setCsvRawText("");
        setShowImport(false);
        void queryClient.invalidateQueries({ queryKey: ["portfolio-analytics"] });
        void queryClient.invalidateQueries({ queryKey: ["portfolio-executions"] });
        void queryClient.invalidateQueries({ queryKey: ["portfolio"] });
      } else if (res.errors.length > 0) {
        toast.error(res.errors[0]);
      } else {
        toast.ok(`无新增记录（共解析 ${res.parsed_total} 条，重复 ${res.skipped_duplicates} 条）`);
      }
    },
    onError: (err: Error) => toast.error(err.message || "导入券商成交明细失败"),
  });

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const b64 = await readFileAsBase64(file);
      importMutation.mutate({ content_base64: b64 });
    } catch (err) {
      toast.error((err as Error).message || "读取文件失败");
    }
  };

  const data = analyticsQuery.data;
  const s = data?.summary;
  const execs = execsQuery.data?.items || [];

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!symbol.trim() || Number(price) <= 0 || Number(shares) <= 0) {
      toast.error("请填写有效的证券代码、成交价与股数");
      return;
    }
    recordMutation.mutate();
  };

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
            className="inline-flex h-7 items-center gap-1 rounded-[3px] border border-line bg-surface px-2.5 text-xs text-fg transition-colors hover:border-accent hover:text-fg-strong"
          >
            <Download className="h-3 w-3" />
            导出 CSV
          </a>
        </div>
      </div>

      <div className="space-y-4 p-3 text-xs">
        {showImport && (
          <div className="space-y-2 rounded-[3px] border border-accent/40 bg-canvas p-2.5">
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
              className="w-full rounded-[3px] border border-line bg-surface p-2 font-mono text-2xs text-fg outline-none focus:border-accent"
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
        <form onSubmit={handleSubmit} className="grid grid-cols-2 gap-2 rounded-[3px] border border-line bg-canvas p-2.5 md:grid-cols-8">
          <Input
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            placeholder="代码 如 600519"
            className="h-7 text-xs"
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
            <div className="rounded-[3px] border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">账户累计收益率</div>
              <div className={`num mt-0.5 text-base font-semibold ${trendClass(s.total_return_pct ?? 0)}`}>
                {formatPct(s.total_return_pct ?? 0)}
              </div>
              <div className="num text-2xs text-faint">
                已实现 {fmtFixed(s.total_realized_pnl_yuan, 0, "¥")}
              </div>
            </div>
            <div className="rounded-[3px] border border-line bg-canvas p-2">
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
            <div className="rounded-[3px] border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">胜率 / 完整平仓</div>
              <div className="num mt-0.5 text-base font-semibold text-fg-strong">
                {fmtFixed(s.win_rate_pct, 1, "", "%")}
              </div>
              <div className="num text-2xs text-faint">
                {s.closed_trades ?? 0} 笔平仓 / {s.execution_count ?? 0} 条流水
              </div>
            </div>
            <div className="rounded-[3px] border border-line bg-canvas p-2">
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
            <div className="rounded-[3px] border border-line bg-canvas p-2">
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
            <div className="rounded-[3px] border border-line bg-canvas p-2">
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
          <div className="space-y-2 rounded-[3px] border border-line bg-canvas p-2.5 lg:col-span-4">
            <div className="inline-flex items-center gap-1 font-medium text-fg-strong">
              <Activity className="h-3.5 w-3.5 text-warn" />
              个人交易行为诊断
            </div>
            <div className="space-y-1.5">
              {(data?.behavior_diagnostics ?? []).map((msg, i) => (
                <div
                  key={i}
                  className="flex items-start gap-1.5 rounded-[3px] border border-line/70 bg-surface px-2 py-1.5 text-2xs leading-relaxed text-fg"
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
          <div className="overflow-x-auto rounded-[3px] border border-line">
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

          <div className="overflow-x-auto rounded-[3px] border border-line">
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
