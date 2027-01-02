/**
 * 全球宏观 Phase 2 专业图表与矩阵子组件集合：
 * 1. FedWatchPathPanel：自研免密美联储隐含利率路径图（今日 vs 7日前 vs 30日前鹰鸽再定价）+ 会议概率表；
 * 2. OecdImfBisPanel：OECD CLI 五大经济体领先指标多线图 + IMF WEO 官方中长期预测 + BIS 达利欧债务雷达；
 * 3. BisCrossBorderLiquidityCard：BIS 离岸非美美元跨境信贷周期 (WS_GLI) 趋势卡片。
 */

import { Activity, Building2, Globe2, Scale, TrendingUp } from "lucide-react";
import { Panel } from "../ui/primitives";
import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import type {
  BisDebtRadarRow,
  FedWatchPanel,
  GlobalMacroLiquidityPanel,
  ImfWeoPanel,
  OecdCliPanel,
} from "../../types/globalMacro";

function fmtNum(val: number | null | undefined, suffix = "", digits = 2): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

function fmtSigned(val: number | null | undefined, suffix = "", digits = 1): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${val > 0 ? "+" : ""}${val.toFixed(digits)}${suffix}`;
}

export function FedWatchPathPanel({ fedwatch }: { fedwatch?: FedWatchPanel }) {
  const chartRef = useEChart(
    (tokens) => {
      const meetings = fedwatch?.meetings ?? [];
      if (!fedwatch?.available || meetings.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 48, right: 20, top: 34, bottom: 28 },
        xAxis: {
          type: "category",
          data: meetings.map((m) => m.meeting_date.slice(2, 7)),
          axisLabel: { color: tokens.fg, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono, formatter: "{value}%" },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: `当前隐含路径 (${fedwatch.snapshot_date?.slice(5) || "今日"})`,
            type: "line",
            symbolSize: 7,
            lineStyle: { width: 2.4, color: tokens.accent },
            itemStyle: { color: tokens.accent },
            data: meetings.map((m) => m.implied_rate),
          },
          {
            name: `7日前 (${fedwatch.date_7d?.slice(5) || "T-7D"})`,
            type: "line",
            connectNulls: true,
            symbolSize: 5,
            lineStyle: { width: 1.6, color: tokens.warn, type: "dashed" },
            itemStyle: { color: tokens.warn },
            data: meetings.map((m) => m.implied_7d),
          },
          {
            name: `30日前 (${fedwatch.date_30d?.slice(5) || "T-30D"})`,
            type: "line",
            connectNulls: true,
            symbolSize: 4,
            lineStyle: { width: 1.4, color: tokens.muted, type: "dotted" },
            itemStyle: { color: tokens.muted },
            data: meetings.map((m) => m.implied_30d),
          },
        ],
      };
    },
    [fedwatch]
  );

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <TrendingUp className="h-3.5 w-3.5 text-accent" />
          自研免密 FedWatch · 美联储隐含利率路径与 7D / 30D 鹰鸽再定价
        </span>
      }
      meta={
        fedwatch?.available
          ? `${fedwatch.repricing_label} · 快照 ${fedwatch.snapshot_date || "—"}`
          : "基于官方美债短端曲线与 EFFR 远期自举"
      }
    >
      {!fedwatch?.available ? (
        <div className="p-4 text-center text-xs text-faint">
          暂无美联储隐含利率路径快照，请点击右上角「全量同步」拉取美国财政部短端国债曲线自动生成。
        </div>
      ) : (
        <div className="space-y-3 p-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">当前基准 (EFFR)</div>
              <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                {fmtNum(fedwatch.current_rate, "%")}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">第 8 次会议终端预期</div>
              <div className="num mt-0.5 text-sm font-semibold text-accent">
                {fmtNum(fedwatch.terminal_rate, "%")}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">未来 12M 累计变动</div>
              <div
                className={`num mt-0.5 text-sm font-semibold ${
                  (fedwatch.cum_12m_change_bp ?? 0) < 0
                    ? "text-up"
                    : (fedwatch.cum_12m_change_bp ?? 0) > 0
                      ? "text-down"
                      : "text-fg-strong"
                }`}
              >
                {fmtSigned(fedwatch.cum_12m_change_bp, "bp", 0)}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">7 日鹰鸽再定价</div>
              <div
                className={`num mt-0.5 text-sm font-semibold ${
                  (fedwatch.repricing_7d_bp ?? 0) > 10
                    ? "text-down"
                    : (fedwatch.repricing_7d_bp ?? 0) < -10
                      ? "text-up"
                      : "text-fg-strong"
                }`}
              >
                {fmtSigned(fedwatch.repricing_7d_bp, "bp", 0)}
              </div>
            </div>
            <div className="rounded-sm border border-line bg-canvas p-2">
              <div className="text-2xs text-faint">30 日鹰鸽再定价</div>
              <div
                className={`num mt-0.5 text-sm font-semibold ${
                  (fedwatch.repricing_30d_bp ?? 0) > 15
                    ? "text-down"
                    : (fedwatch.repricing_30d_bp ?? 0) < -15
                      ? "text-up"
                      : "text-fg-strong"
                }`}
              >
                {fmtSigned(fedwatch.repricing_30d_bp, "bp", 0)}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 @[1200px]/main:grid-cols-12">
            <div className="@[1200px]/main:col-span-6">
              <div ref={chartRef} className="h-[235px] w-full" />
            </div>
            <div className="overflow-x-auto @[1200px]/main:col-span-6">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-line text-2xs text-faint">
                  <tr>
                    <th className="py-1.5 pr-2">FOMC 会议</th>
                    <th className="py-1.5 pr-2 text-right">隐含利率</th>
                    <th className="py-1.5 pr-2 text-right">累计变动</th>
                    <th className="py-1.5 pr-2 text-right">降25bp</th>
                    <th className="py-1.5 pr-2 text-right">维持</th>
                    <th className="py-1.5 pr-2 text-right">加25bp</th>
                    <th className="py-1.5 text-right">7D再定价</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/60">
                  {fedwatch.meetings.map((m) => (
                    <tr key={m.meeting_date} className="hover:bg-raised/40">
                      <td className="num py-1.5 pr-2 font-medium text-fg-strong">{m.meeting_date}</td>
                      <td className="num py-1.5 pr-2 text-right font-semibold text-accent">
                        {fmtNum(m.implied_rate, "%")}
                      </td>
                      <td
                        className={`num py-1.5 pr-2 text-right ${
                          m.cum_change_bp < 0 ? "text-up" : m.cum_change_bp > 0 ? "text-down" : "text-muted"
                        }`}
                      >
                        {fmtSigned(m.cum_change_bp, "bp", 0)}
                      </td>
                      <td className="num py-1.5 pr-2 text-right text-up">{(m.prob_cut_25bp ?? 0).toFixed(0)}%</td>
                      <td className="num py-1.5 pr-2 text-right text-fg">{(m.prob_hold ?? 0).toFixed(0)}%</td>
                      <td className="num py-1.5 pr-2 text-right text-down">{(m.prob_hike_25bp ?? 0).toFixed(0)}%</td>
                      <td className="num py-1.5 text-right text-muted">{fmtSigned(m.repricing_7d_bp, "bp", 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </Panel>
  );
}

export function OecdImfBisPanel({
  oecd,
  imf,
  bisDebt,
}: {
  oecd?: OecdCliPanel;
  imf?: ImfWeoPanel;
  bisDebt?: BisDebtRadarRow[];
}) {
  const cliChartRef = useEChart(
    (tokens) => {
      const hist = oecd?.history ?? [];
      if (!oecd?.available || hist.length === 0) return null;
      const lines = [
        { key: "US", name: "美国 US", color: tokens.accent },
        { key: "CN", name: "中国 CN", color: tokens.danger },
        { key: "DE", name: "德国 DE", color: tokens.warn },
        { key: "JP", name: "日本 JP", color: tokens.ok },
        { key: "GB", name: "英国 GB", color: tokens.muted },
      ];
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 46, right: 20, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((p) => String(p.month ?? "")),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: lines.map((ln, idx) => ({
          name: ln.name,
          type: "line",
          showSymbol: false,
          connectNulls: true,
          smooth: true,
          lineStyle: { width: idx < 2 ? 2.2 : 1.5, color: ln.color },
          itemStyle: { color: ln.color },
          markLine:
            idx === 0
              ? {
                  silent: true,
                  symbol: "none",
                  lineStyle: { color: tokens.lineStrong, type: "dashed" },
                  data: [{ yAxis: 100, name: "100 长期趋势线" }],
                }
              : undefined,
          data: hist.map((p) => (p[ln.key] != null ? Number(p[ln.key]) : null)),
        })),
      };
    },
    [oecd]
  );

  const yrs = imf?.years ?? [2026, 2027, 2028];

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
        <Panel
          className="@[1200px]/main:col-span-7"
          title={
            <span className="inline-flex items-center gap-1.5">
              <Activity className="h-3.5 w-3.5 text-ok" />
              OECD 综合领先指标 CLI（领先实体 GDP 6–9 个月 · 100 荣枯轴）
            </span>
          }
          meta="直连 OECD SDMX 官方接口（内置限频保护）"
        >
          {!oecd?.available ? (
            <div className="p-4 text-center text-xs text-faint">请点击「全量同步」拉取 OECD CLI 领先周期数据</div>
          ) : (
            <div className="space-y-2.5 p-3">
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                {oecd.summary.map((item) => (
                  <div key={item.region} className="rounded-sm border border-line bg-canvas px-2 py-1.5">
                    <div className="flex items-center justify-between text-2xs text-faint">
                      <span>{item.name}</span>
                      <span
                        className={`num ${
                          (item.chg_3m ?? 0) > 0.05
                            ? "text-up"
                            : (item.chg_3m ?? 0) < -0.05
                              ? "text-down"
                              : ""
                        }`}
                      >
                        {fmtSigned(item.chg_3m, "", 2)}
                      </span>
                    </div>
                    <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                      {item.value != null ? item.value.toFixed(2) : "—"}
                    </div>
                    <div
                      className={`text-2xs ${
                        item.stance.includes("扩张") || item.stance.includes("复苏") ? "text-up" : "text-warn"
                      }`}
                    >
                      {item.stance}
                    </div>
                  </div>
                ))}
              </div>
              <div ref={cliChartRef} className="h-[245px] w-full" />
            </div>
          )}
        </Panel>

        <Panel
          className="@[1200px]/main:col-span-5"
          title={
            <span className="inline-flex items-center gap-1.5">
              <Scale className="h-3.5 w-3.5 text-warn" />
              BIS 达利欧私营债务周期雷达（信贷/GDP 缺口 & 偿债率 DSR）
            </span>
          }
          meta="信贷/GDP 缺口 >10% 示警信贷泡沫脆弱度"
        >
          <div className="p-3">
            {!bisDebt || bisDebt.length === 0 ? (
              <div className="p-4 text-center text-xs text-faint">请点击「全量同步」拉取 BIS 私营信贷与偿债率</div>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="border-b border-line text-2xs text-faint">
                  <tr>
                    <th className="py-1.5">经济体</th>
                    <th className="py-1.5 text-right">信贷/GDP缺口</th>
                    <th className="py-1.5 text-right">偿债率 DSR</th>
                    <th className="py-1.5 text-right">债务周期定性</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/60">
                  {bisDebt.map((row) => (
                    <tr key={row.region} className="hover:bg-raised/40">
                      <td className="py-2">
                        <div className="font-medium text-fg-strong">{row.name}</div>
                        <div className="num text-2xs text-faint">{row.as_of || "—"}</div>
                      </td>
                      <td
                        className={`num py-2 text-right font-semibold ${
                          (row.credit_gap_pct ?? 0) >= 10
                            ? "text-danger"
                            : (row.credit_gap_pct ?? 0) <= -5
                              ? "text-ok"
                              : "text-fg"
                        }`}
                      >
                        {fmtSigned(row.credit_gap_pct, "%", 1)}
                      </td>
                      <td className="num py-2 text-right text-fg">{fmtNum(row.dsr_pct, "%", 1)}</td>
                      <td className="py-2 text-right">
                        <span
                          className={`rounded-xs px-1.5 py-0.5 text-2xs ${
                            row.status.includes("警示")
                              ? "bg-danger/15 text-danger"
                              : row.status.includes("去杠杆")
                                ? "bg-ok/15 text-ok"
                                : "bg-surface text-muted"
                          }`}
                        >
                          {row.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Panel>
      </div>

      {/* IMF WEO 官方中长期宏观预测矩阵 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Globe2 className="h-3.5 w-3.5 text-accent" />
            IMF WEO 世界经济展望官方前瞻矩阵（{yrs[0]}–{yrs[2]} 年 GDP / 通胀 / 政府债务）
          </span>
        }
        meta={
          imf?.us_minus_row_gdp_y0 != null
            ? `${yrs[0]} 美国 vs 主要非美增长差：${fmtSigned(imf.us_minus_row_gdp_y0, "pp", 2)}（决定美元微笑右侧/底部动量）`
            : "直连 IMF DataMapper v1 官方 API"
        }
      >
        <div className="overflow-x-auto p-3">
          {!imf?.available ? (
            <div className="p-4 text-center text-xs text-faint">请点击「全量同步」拉取 IMF WEO 前瞻预测</div>
          ) : (
            <table className="w-full text-left text-xs">
              <thead className="border-b border-line text-2xs text-faint">
                <tr>
                  <th className="py-1.5 pr-3">主要经济体</th>
                  <th className="py-1.5 pr-3 text-right">{yrs[0]} GDP%</th>
                  <th className="py-1.5 pr-3 text-right">{yrs[1]} GDP%</th>
                  <th className="py-1.5 pr-3 text-right">{yrs[2]} GDP%</th>
                  <th className="py-1.5 pr-3 text-right">{yrs[0]} CPI%</th>
                  <th className="py-1.5 pr-3 text-right">{yrs[1]} CPI%</th>
                  <th className="py-1.5 pr-3 text-right">{yrs[0]} 政府债/GDP</th>
                  <th className="py-1.5 text-right">{yrs[1]} 政府债/GDP</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line/60">
                {imf.rows.map((r) => (
                  <tr key={r.region} className="hover:bg-raised/40">
                    <td className="py-1.5 pr-3 font-medium text-fg-strong">{r.name}</td>
                    <td className="num py-1.5 pr-3 text-right font-semibold text-fg-strong">
                      {fmtNum(r.gdp_y0, "%", 1)}
                    </td>
                    <td className="num py-1.5 pr-3 text-right text-fg">{fmtNum(r.gdp_y1, "%", 1)}</td>
                    <td className="num py-1.5 pr-3 text-right text-muted">{fmtNum(r.gdp_y2, "%", 1)}</td>
                    <td className="num py-1.5 pr-3 text-right text-warn">{fmtNum(r.cpi_y0, "%", 1)}</td>
                    <td className="num py-1.5 pr-3 text-right text-muted">{fmtNum(r.cpi_y1, "%", 1)}</td>
                    <td
                      className={`num py-1.5 pr-3 text-right ${
                        (r.debt_gdp_y0 ?? 0) >= 110 ? "text-danger" : "text-fg"
                      }`}
                    >
                      {fmtNum(r.debt_gdp_y0, "%", 1)}
                    </td>
                    <td className="num py-1.5 text-right text-muted">{fmtNum(r.debt_gdp_y1, "%", 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </Panel>
    </div>
  );
}

export function BisCrossBorderLiquidityCard({
  bisUsd,
}: {
  bisUsd?: GlobalMacroLiquidityPanel["bis_cross_border_usd"];
}) {
  const chartRef = useEChart(
    (tokens) => {
      const hist = bisUsd?.history ?? [];
      if (!bisUsd?.available || hist.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        grid: { left: 56, right: 20, top: 18, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((h) => h.date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: "非美美元信贷(十亿美元)",
            type: "bar",
            barWidth: 16,
            itemStyle: { color: tokens.accent, borderRadius: [2, 2, 0, 0] },
            data: hist.map((h) => h.value_b),
          },
        ],
      };
    },
    [bisUsd]
  );

  if (!bisUsd?.available) return null;

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <Building2 className="h-3.5 w-3.5 text-accent" />
          BIS 离岸非美美元跨境信贷周期 (WS_GLI · 全球美元金融周期 GFCy)
        </span>
      }
      meta={`最新 ${fmtNum(bisUsd.usd_nonus_credit_b, "B USD", 0)} · 同比 ${fmtSigned(bisUsd.yoy_pct, "%", 2)} · 截至 ${bisUsd.as_of || "—"}`}
    >
      <div className="p-3">
        <div ref={chartRef} className="h-[195px] w-full" />
      </div>
    </Panel>
  );
}
