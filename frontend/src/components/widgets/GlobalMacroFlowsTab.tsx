/**
 * 全球宏观 Phase 2 核心视图（Tab 5：资金流与聪明钱）：
 * 1. Open-RAI 高盛开源复刻版跨资产风险偏好指数（252D 滚动 Z-Score + 180日历史曲线 + 因子明细）；
 * 2. 日元套息交易脆弱度仪表盘（Yen Carry Trade Fragility Gauge 0-100 + CFTC 日元仓位联测）；
 * 3. CFTC COT 11 大期货周度聪明钱持仓雷达（52W 百分位视觉进度条 + 156W Z-Score + 点击钻取 3 年历史曲线）；
 * 4. 全球 13 只核心 ETF 5D/20D/60D 动量排行 + 5 大华尔街跨资产资金流比率。
 */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, AlertTriangle, ArrowUpRight, Flame, Layers, ShieldAlert, TrendingUp } from "lucide-react";
import { Panel } from "../ui/primitives";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { getDynamicChartPalette } from "../../lib/chartTokens";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import type {
  GlobalMacroFlowsPositioningPanel,
  OpenRaiPanel,
} from "../../types/globalMacro";

function fmtSigned(val: number | null | undefined, suffix = "", digits = 2): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${val > 0 ? "+" : ""}${val.toFixed(digits)}${suffix}`;
}

function fmtContracts(val: number | null | undefined): string {
  if (val == null || Number.isNaN(val)) return "—";
  const sign = val > 0 ? "+" : "";
  if (Math.abs(val) >= 1000) {
    return `${sign}${(val / 1000).toFixed(1)}k`;
  }
  return `${sign}${val.toFixed(0)}`;
}

function pctTone(v: number | null | undefined): string {
  if (v == null) return "text-muted";
  if (v >= 0.5) return "text-up";
  if (v <= -0.5) return "text-down";
  return "text-muted";
}

function assetClassLabel(cls: string): string {
  const m: Record<string, string> = {
    equity: "股指",
    rates: "利率",
    fx: "外汇",
    commodity: "商品",
    volatility: "波动率",
  };
  return m[cls] || cls;
}

export function GlobalMacroFlowsTab({
  openRai,
  flows,
}: {
  openRai?: OpenRaiPanel;
  flows?: GlobalMacroFlowsPositioningPanel;
}) {
  const cotList = flows?.cot_positioning ?? [];
  const [selectedCotCode, setSelectedCotCode] = useState<string>("097741");

  const activeCotCode =
    cotList.some((c) => c.market_code === selectedCotCode)
      ? selectedCotCode
      : (cotList[0]?.market_code ?? "");

  const cotHistoryQuery = useQuery({
    queryKey: ["global-macro-cot-history", activeCotCode],
    queryFn: ({ signal }) => api.getGlobalMacroCotHistory(activeCotCode, 156, { signal }),
    enabled: Boolean(activeCotCode && flows?.cot_available),
    staleTime: 300_000,
    retry: 0,
  });

  // ECharts A: Open-RAI 180日历史曲线
  const raiChartRef = useEChart(
    (tokens) => {
      const hist = openRai?.history ?? [];
      if (!openRai?.available || hist.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        grid: { left: 42, right: 20, top: 22, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((p) => p.date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          min: -3,
          max: 3,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: "Open-RAI 风险偏好",
            type: "line",
            showSymbol: false,
            smooth: true,
            lineStyle: { width: 2.2, color: tokens.accent },
            areaStyle: { color: getDynamicChartPalette(tokens).accentArea },
            markLine: {
              silent: true,
              symbol: "none",
              label: { fontSize: 10, color: tokens.muted },
              data: [
                { yAxis: 1.2, name: "过热", lineStyle: { color: tokens.warn, type: "dashed" } },
                { yAxis: 0, name: "中性", lineStyle: { color: tokens.lineStrong, type: "solid" } },
                { yAxis: -1.5, name: "极度恐慌", lineStyle: { color: tokens.up, type: "dashed" } },
              ],
            },
            data: hist.map((p) => p.score),
          },
        ],
      };
    },
    [openRai]
  );

  // ECharts B: CFTC COT 选中合约 3 年 (156W) 净头寸走势钻取图
  const cotDetailChartRef = useEChart(
    (tokens) => {
      const hist = cotHistoryQuery.data?.history ?? [];
      if (hist.length === 0) return null;
      const isTff = hist[0]?.report_type === "tff";
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 58, right: 20, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((h) => h.report_date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: {
            color: tokens.faint,
            fontSize: 10,
            fontFamily: tokens.fontMono,
            formatter: (v: number) => `${(v / 1000).toFixed(0)}k`,
          },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: isTff
          ? [
              {
                name: "对冲基金 (Leveraged Funds)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 2.2, color: tokens.warn },
                data: hist.map((h) => h.lev_funds_net),
              },
              {
                name: "长线机构 (Asset Manager)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 2.0, color: tokens.accent },
                data: hist.map((h) => h.asset_mgr_net),
              },
            ]
          : [
              {
                name: "管理基金 (Managed Money)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 2.2, color: tokens.warn },
                data: hist.map((h) => h.managed_money_net),
              },
              {
                name: "产业商业净头寸 (Prod/Merc)",
                type: "line",
                showSymbol: false,
                lineStyle: { width: 1.8, color: tokens.accent, type: "dashed" },
                data: hist.map((h) => h.asset_mgr_net),
              },
            ],
      };
    },
    [cotHistoryQuery.data]
  );

  const yc = flows?.yen_carry_fragility;
  const ycBarColor =
    (yc?.score ?? 0) >= 75
      ? "bg-danger"
      : (yc?.score ?? 0) >= 55
        ? "bg-warn"
        : (yc?.score ?? 0) >= 35
          ? "bg-accent"
          : "bg-ok";

  return (
    <div className="space-y-4">
      {/* 顶排：Open-RAI 跨资产风险偏好 + 日元套息脆弱度仪表盘 */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Panel
          className="xl:col-span-7"
          title={
            <span className="inline-flex items-center gap-1.5">
              <Activity className="h-3.5 w-3.5 text-accent" />
              Open-RAI 跨资产风险偏好指数（高盛方法论开源复刻 · 252D 滚动 Z-Score）
            </span>
          }
          meta={
            openRai?.available
              ? `${openRai.regime_label} · 截至 ${openRai.as_of || "—"}`
              : "100% 国内/CBOE 免代理直连合成"
          }
        >
          {!openRai?.available ? (
            <div className="p-4 text-center text-xs text-faint">
              暂无 Open-RAI 序列，请点击「国内快刷」或「全量同步」拉取全球核心 ETF 与 CBOE VIX 日线。
            </div>
          ) : (
            <div className="space-y-2.5 p-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <div className="flex items-baseline gap-2.5">
                  <span
                    className={`num text-2xl font-bold ${
                      (openRai.score ?? 0) <= -1.5
                        ? "text-up"
                        : (openRai.score ?? 0) >= 1.2
                          ? "text-warn"
                          : "text-fg-strong"
                    }`}
                  >
                    {fmtSigned(openRai.score, "", 2)}
                  </span>
                  <span className="text-xs text-muted">
                    20日动量 <span className="num text-fg-strong">{fmtSigned(openRai.momentum_20d, "", 2)}</span>
                  </span>
                </div>
                <span className="rounded-[2px] border border-line bg-canvas px-2 py-0.5 text-2xs text-fg">
                  {openRai.regime_label}
                </span>
              </div>
              <div ref={raiChartRef} className="h-[220px] w-full" />
              <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                {openRai.components.map((c) => (
                  <div
                    key={c.key}
                    className="flex items-center justify-between rounded-[3px] border border-line bg-canvas px-2 py-1 text-2xs"
                  >
                    <span className="truncate text-muted" title={c.name}>
                      {c.name.split(" (")[0]}
                    </span>
                    <span
                      className={`num ml-1 font-semibold ${
                        c.zscore >= 0.5 ? "text-up" : c.zscore <= -0.5 ? "text-down" : "text-fg"
                      }`}
                    >
                      {fmtSigned(c.zscore, "σ", 2)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Panel>

        <Panel
          className="xl:col-span-5"
          title={
            <span className="inline-flex items-center gap-1.5">
              <Flame className="h-3.5 w-3.5 text-warn" />
              日元套息交易（Yen Carry Trade）脆弱度仪表盘
            </span>
          }
          meta={yc ? `${yc.label} (${yc.score}/100)` : "等待数据"}
        >
          {!yc ? (
            <div className="p-4 text-center text-xs text-faint">暂无日元套息数据</div>
          ) : (
            <div className="space-y-3 p-3">
              <div className="flex items-end justify-between">
                <div>
                  <div className="text-2xs text-faint">综合套息平仓脆弱度</div>
                  <div className="mt-0.5 flex items-baseline gap-2">
                    <span className="num text-2xl font-bold text-fg-strong">{yc.score.toFixed(1)}</span>
                    <span className="text-xs text-faint">/ 100</span>
                    <span
                      className={`rounded-[2px] px-1.5 py-0.5 text-2xs font-medium ${
                        yc.level === "critical"
                          ? "bg-danger/15 text-danger"
                          : yc.level === "high"
                            ? "bg-warn/15 text-warn"
                            : "bg-accent/15 text-accent"
                      }`}
                    >
                      {yc.label}
                    </span>
                  </div>
                </div>
                <ShieldAlert
                  className={`h-6 w-6 ${
                    yc.level === "critical"
                      ? "text-danger"
                      : yc.level === "high"
                        ? "text-warn"
                        : "text-muted"
                  }`}
                />
              </div>

              <div className="h-2.5 w-full overflow-hidden rounded-full bg-surface">
                <div className={`h-full transition-all ${ycBarColor}`} style={{ width: `${Math.min(100, yc.score)}%` }} />
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-[3px] border border-line bg-canvas p-2">
                  <div className="text-2xs text-faint">美元/日元 USD/JPY</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {yc.usdjpy_price != null ? yc.usdjpy_price.toFixed(2) : "—"}
                    {yc.usdjpy_pct_chg != null && (
                      <span className={`ml-1.5 text-2xs ${pctTone(yc.usdjpy_pct_chg)}`}>
                        ({fmtSigned(yc.usdjpy_pct_chg, "%", 2)})
                      </span>
                    )}
                  </div>
                </div>
                <div className="rounded-[3px] border border-line bg-canvas p-2">
                  <div className="text-2xs text-faint">CFTC 日元杠杆基金 52W 分位</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {yc.jpy_cot_pctile_52w != null ? `${yc.jpy_cot_pctile_52w.toFixed(1)}%` : "—"}
                    <span className="ml-1.5 text-2xs text-muted">{fmtContracts(yc.jpy_lev_net)}</span>
                  </div>
                </div>
                <div className="rounded-[3px] border border-line bg-canvas p-2">
                  <div className="text-2xs text-faint">美日政策利差</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {yc.us_jp_policy_spread_bp != null ? `${yc.us_jp_policy_spread_bp.toFixed(0)}bp` : "—"}
                  </div>
                </div>
                <div className="rounded-[3px] border border-line bg-canvas p-2">
                  <div className="text-2xs text-faint">CBOE VIX 波动率</div>
                  <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                    {yc.vix != null ? yc.vix.toFixed(2) : "—"}
                  </div>
                </div>
              </div>

              <div className="rounded-[3px] border border-line bg-canvas p-2.5 text-xs">
                <div className="font-semibold text-fg-strong">套息压力因子拆解</div>
                <ul className="mt-1 space-y-1 text-2xs text-muted">
                  {yc.factors.map((f, i) => (
                    <li key={i} className="flex items-start gap-1.5">
                      <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-warn" />
                      <span>{f}</span>
                    </li>
                  ))}
                </ul>
                <div className="mt-2 border-t border-line/60 pt-1.5 text-2xs text-fg">{yc.diagnosis}</div>
              </div>
            </div>
          )}
        </Panel>
      </div>

      {/* 中排：CFTC COT 11 大宏观期货聪明钱持仓雷达 + 交互式 3 年钻取图 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Layers className="h-3.5 w-3.5 text-accent" />
            华尔街聪明钱持仓雷达（CFTC COT TFF 金融期货 + Disaggregated 商品期货）
          </span>
        }
        meta={
          flows?.cot_available
            ? `官方 CFTC 周度报告截至 ${flows.cot_as_of} · 点击任意合约行钻取近 3 年 (156W) 持仓曲线`
            : "直连 CFTC 官方年度 ZIP 历史库"
        }
      >
        {!flows?.cot_available ? (
          <div className="p-4 text-center text-xs text-faint">
            暂无 CFTC COT 持仓数据，请点击右上角「全量同步」直连 CFTC 官方历史库拉取 11 大合约近 3 年持仓。
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 p-3 xl:grid-cols-12">
            <div className="overflow-x-auto xl:col-span-7">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-line text-2xs text-faint">
                  <tr>
                    <th className="py-1.5 pr-2">期货合约</th>
                    <th className="py-1.5 pr-2 text-right">对冲/管理基金净仓</th>
                    <th className="py-1.5 pr-2 text-right">周变动</th>
                    <th className="py-1.5 pr-2 text-right">长线/商业净仓</th>
                    <th className="py-1.5 pr-2">52W 拥挤分位</th>
                    <th className="py-1.5 pr-2 text-right">156W Z</th>
                    <th className="py-1.5 text-right">拥挤度警报</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/60">
                  {cotList.map((row) => {
                    const isSelected = row.market_code === activeCotCode;
                    const pct = row.cot_pctile_52w ?? 50;
                    return (
                      <tr
                        key={`${row.report_type}-${row.market_code}`}
                        onClick={() => setSelectedCotCode(row.market_code)}
                        className={`cursor-pointer transition-colors hover:bg-raised/60 ${
                          isSelected ? "bg-accent/10" : ""
                        }`}
                      >
                        <td className="py-1.5 pr-2">
                          <div className="flex items-center gap-1.5">
                            <span className="rounded-[2px] bg-surface px-1 py-0.5 text-[10px] text-faint">
                              {assetClassLabel(row.asset_class)}
                            </span>
                            <span className="font-medium text-fg-strong">{row.market_name}</span>
                          </div>
                        </td>
                        <td
                          className={`num py-1.5 pr-2 text-right font-semibold ${
                            (row.primary_net ?? 0) > 0
                              ? "text-up"
                              : (row.primary_net ?? 0) < 0
                                ? "text-down"
                                : "text-fg"
                          }`}
                        >
                          {fmtContracts(row.primary_net)}
                        </td>
                        <td className={`num py-1.5 pr-2 text-right text-2xs ${pctTone(row.net_chg_1w)}`}>
                          {fmtContracts(row.net_chg_1w)}
                        </td>
                        <td className="num py-1.5 pr-2 text-right text-muted">
                          {fmtContracts(row.asset_mgr_net)}
                        </td>
                        <td className="py-1.5 pr-2">
                          <div className="flex items-center gap-1.5">
                            <div className="h-1.5 w-16 overflow-hidden rounded-full bg-surface">
                              <div
                                className={`h-full ${
                                  pct >= 85 || pct <= 15 ? "bg-warn" : "bg-accent"
                                }`}
                                style={{ width: `${Math.max(4, Math.min(100, pct))}%` }}
                              />
                            </div>
                            <span className="num text-2xs text-fg">
                              {row.cot_pctile_52w != null ? `${row.cot_pctile_52w.toFixed(0)}%` : "—"}
                            </span>
                          </div>
                        </td>
                        <td className="num py-1.5 pr-2 text-right text-2xs text-muted">
                          {fmtSigned(row.cot_zscore_156w, "σ", 1)}
                        </td>
                        <td className="py-1.5 text-right">
                          <span
                            className={`rounded-[2px] px-1.5 py-0.5 text-2xs font-medium ${
                              row.crowding_tag.includes("极端拥挤")
                                ? "bg-warn/20 text-warn"
                                : row.crowding_tag.includes("拥挤")
                                  ? "bg-accent/15 text-accent"
                                  : "bg-surface text-muted"
                            }`}
                          >
                            {row.crowding_tag}
                          </span>
                          {row.divergence_flag && (
                            <span className="ml-1 rounded-[2px] bg-accent/15 px-1 py-0.5 text-[10px] text-accent">
                              分歧
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="rounded-[3px] border border-line bg-canvas p-2.5 xl:col-span-5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-fg-strong">
                  {cotHistoryQuery.data?.market_name || "COT 历史净头寸钻取"}（近 3 年周度）
                </span>
                <span className="num text-2xs text-faint">
                  代码 {activeCotCode} · {cotHistoryQuery.data?.count ?? 0} 周
                </span>
              </div>
              {cotHistoryQuery.isLoading ? (
                <div className="flex h-[265px] items-center justify-center text-xs text-faint">
                  正在加载 156 周 COT 历史序列...
                </div>
              ) : (cotHistoryQuery.data?.history.length ?? 0) > 0 ? (
                <div ref={cotDetailChartRef} className="mt-1 h-[265px] w-full" />
              ) : (
                <div className="flex h-[265px] items-center justify-center text-xs text-faint">
                  暂无历史序列
                </div>
              )}
            </div>
          </div>
        )}
      </Panel>

      {/* 底排：全球 13 只核心 ETF 跨境动量排行 + 5 大华尔街跨资产比率 */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Panel
          className="xl:col-span-7"
          title={
            <span className="inline-flex items-center gap-1.5">
              <TrendingUp className="h-3.5 w-3.5 text-ok" />
              全球 13 只核心 ETF 跨境资金相对强弱排行（按 20D 动量排序）
            </span>
          }
          meta="100% 国内新浪美股日线直连 · SPY / QQQ / IWM / VGK / EWJ / EEM / FXI / KWEB / TLT / HYG / LQD / GLD / UUP"
        >
          <div className="overflow-x-auto p-3">
            {(flows?.global_etf_flows.length ?? 0) === 0 ? (
              <div className="p-4 text-center text-xs text-faint">请点击「国内快刷」拉取全球核心 ETF 序列</div>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="border-b border-line text-2xs text-faint">
                  <tr>
                    <th className="py-1.5 pr-2">ETF 代码</th>
                    <th className="py-1.5 pr-2">资产分类</th>
                    <th className="py-1.5 pr-2 text-right">最新价($)</th>
                    <th className="py-1.5 pr-2 text-right">5D 涨跌</th>
                    <th className="py-1.5 pr-2 text-right">20D 动量</th>
                    <th className="py-1.5 pr-2 text-right">60D 趋势</th>
                    <th className="py-1.5 text-right">资金态</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/60">
                  {flows?.global_etf_flows.map((etf) => (
                    <tr key={etf.symbol} className="hover:bg-raised/40">
                      <td className="py-1.5 pr-2">
                        <span className="num font-semibold text-accent">{etf.symbol}</span>
                        <span className="ml-1.5 text-fg-strong">{etf.name}</span>
                      </td>
                      <td className="py-1.5 pr-2 text-2xs text-faint">{etf.group}</td>
                      <td className="num py-1.5 pr-2 text-right text-fg">{etf.close.toFixed(2)}</td>
                      <td className={`num py-1.5 pr-2 text-right ${pctTone(etf.ret_5d)}`}>
                        {fmtSigned(etf.ret_5d, "%", 1)}
                      </td>
                      <td className={`num py-1.5 pr-2 text-right font-semibold ${pctTone(etf.ret_20d)}`}>
                        {fmtSigned(etf.ret_20d, "%", 1)}
                      </td>
                      <td className={`num py-1.5 pr-2 text-right ${pctTone(etf.ret_60d)}`}>
                        {fmtSigned(etf.ret_60d, "%", 1)}
                      </td>
                      <td className="py-1.5 text-right text-2xs text-muted">{etf.trend_label}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Panel>

        <Panel
          className="xl:col-span-5"
          title={
            <span className="inline-flex items-center gap-1.5">
              <ArrowUpRight className="h-3.5 w-3.5 text-warn" />
              5 大华尔街跨资产资金流比率（EM/DM · 成长/小盘 · 信用/国债）
            </span>
          }
          meta="252 日滚动 Z-Score 识别资金轮动拐点"
        >
          <div className="space-y-2 p-3">
            {(flows?.cross_asset_ratios.length ?? 0) === 0 ? (
              <div className="p-4 text-center text-xs text-faint">暂无跨资产比率数据</div>
            ) : (
              flows?.cross_asset_ratios.map((r) => (
                <div key={r.pair} className="rounded-[3px] border border-line bg-canvas p-2.5">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="num text-xs font-semibold text-accent">{r.pair}</span>
                      <span className="ml-2 text-xs text-fg-strong">{r.label}</span>
                    </div>
                    <span
                      className={`num text-xs font-semibold ${
                        r.zscore_252d >= 1.0 ? "text-up" : r.zscore_252d <= -1.0 ? "text-down" : "text-fg"
                      }`}
                    >
                      Z {fmtSigned(r.zscore_252d, "σ", 2)}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-2xs">
                    <span className="text-muted">{r.signal}</span>
                    <span className="num text-faint">
                      20D <span className={pctTone(r.chg_20d_pct)}>{fmtSigned(r.chg_20d_pct, "%", 1)}</span> · 60D{" "}
                      <span className={pctTone(r.chg_60d_pct)}>{fmtSigned(r.chg_60d_pct, "%", 1)}</span>
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        </Panel>
      </div>
    </div>
  );
}
