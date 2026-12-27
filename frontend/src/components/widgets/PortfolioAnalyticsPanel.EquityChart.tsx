import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import type { PortfolioEquityPoint } from "../../types/market";

export function EquityVsHs300Chart({ points }: { points: PortfolioEquityPoint[] }) {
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
      <div className="flex h-[200px] items-center justify-center rounded-sm border border-dashed border-line text-xs text-faint">
        录入至少一笔模拟买卖流水后，将自动绘制账户净值 vs 沪深300 收益回撤曲线
      </div>
    );
  }
  return <div ref={domRef} className="h-[200px] w-full" />;
}
