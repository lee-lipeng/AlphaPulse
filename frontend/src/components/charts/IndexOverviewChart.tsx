/**
 * 核心宽基涨跌幅柱状图（基于 useEChart 与统一图表主题，零硬编码色值）。
 */

import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import type { QuoteSnapshot } from "../../types/market";

interface Props {
  indices: QuoteSnapshot[];
}

const SHORT_INDEX_NAME: Record<string, string> = {
  "000001.SH": "上证",
  "399001.SZ": "深成",
  "399006.SZ": "创业",
  "000300.SH": "沪300",
  "000905.SH": "中500",
  "000852.SH": "1000",
  "399303.SZ": "2000",
  "000688.SH": "科创",
  "899050.BJ": "北证",
  "000922.SH": "红利",
};

export function IndexOverviewChart({ indices }: Props) {
  const domRef = useEChart(
    (t) => {
      if (indices.length === 0) return null;
      const p = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          axisPointer: { type: "shadow", shadowStyle: { color: p.hoverShadow } },
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number; value: number }>;
            if (!list?.length) return "";
            const pt = list[0];
            const fullName = indices[pt.dataIndex]?.name || "";
            const sign = pt.value > 0 ? "+" : "";
            return `${fullName}  ${sign}${pt.value.toFixed(2)}%`;
          },
        }),
        grid: { left: 42, right: 10, top: 14, bottom: 38 },
        xAxis: {
          type: "category",
          data: indices.map((i) => SHORT_INDEX_NAME[i.symbol] || i.name.replace("指数", "")),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.muted, fontSize: 10, interval: 0, rotate: 30, margin: 8 },
        },
        yAxis: {
          type: "value",
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            formatter: "{value}%",
          },
          splitLine: { lineStyle: { color: p.gridLine } },
        },
        series: [
          {
            type: "bar",
            barMaxWidth: 16,
            data: indices.map((item) => ({
              value: Number(item.pct_chg.toFixed(2)),
              itemStyle: {
                color: item.pct_chg >= 0 ? t.up : t.down,
                borderRadius: item.pct_chg >= 0 ? [2, 2, 0, 0] : [0, 0, 2, 2],
              },
            })),
          },
        ],
      };
    },
    [indices]
  );

  return <div ref={domRef} className="h-[228px] w-full" />;
}
