/**
 * 右侧专业筹码分布火焰图（CYQ Chip Profile · IND-04）：
 * - 使用 useEChart 动态主题配色，零硬编码暗黑/浅色值；
 * - 横向柱状图呈现 80 档价格筹码密度：现价下方获利盘涂红橙焰色，现价上方套牢盘涂冷青灰蓝；
 * - 叠加平均成本价、90% 成本集中度区间上下轨与当前现价参考虚线。
 */

import { useEChart } from "../../hooks/useEChart";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { formatPrice } from "../../lib/format";
import type { ChipSummary } from "../../types/market";

interface Props {
  chip: ChipSummary | null | undefined;
  precision?: number;
  height?: number;
}

export function ChipProfileChart({ chip, precision = 2, height = 380 }: Props) {
  const binsPrice = chip?.bins_price || [];
  const binsProb = chip?.bins_prob || [];
  const binsProfit = chip?.bins_profit || [];

  const domRef = useEChart(
    (t) => {
      if (!chip || binsPrice.length === 0 || binsProb.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const labels = binsPrice.map((px) => px.toFixed(precision));
      const currPx = chip.current_price ?? chip.avg_cost;

      // 定位最接近的离散类别索引，以在类目 Y 轴上精确绘制横标线
      const nearestIdx = (target: number) => {
        let best = 0;
        let bestDist = Infinity;
        for (let i = 0; i < binsPrice.length; i++) {
          const d = Math.abs(binsPrice[i] - target);
          if (d < bestDist) {
            bestDist = d;
            best = i;
          }
        }
        return best;
      };

      const avgIdx = nearestIdx(chip.avg_cost);
      const currIdx = nearestIdx(currPx);
      const markData: Array<Record<string, unknown>> = [
        {
          yAxis: avgIdx,
          name: "均成本",
          lineStyle: { color: t.accent, width: 1.5, type: "solid" },
          label: {
            show: true,
            position: "insideEndTop",
            formatter: `均 ${formatPrice(chip.avg_cost, precision)}`,
            color: t.accent,
            fontSize: 10,
            fontFamily: t.fontMono,
          },
        },
        {
          yAxis: currIdx,
          name: "现价",
          lineStyle: { color: t.fgStrong, width: 1, type: "dashed" },
          label: {
            show: true,
            position: "insideStartBottom",
            formatter: `现 ${formatPrice(currPx, precision)}`,
            color: t.fgStrong,
            fontSize: 10,
            fontFamily: t.fontMono,
          },
        },
      ];

      if (chip.cost_range_90 && chip.cost_range_90.length === 2) {
        markData.push(
          {
            yAxis: nearestIdx(chip.cost_range_90[0]),
            lineStyle: { color: t.lineStrong, width: 1, type: "dotted" },
            label: { show: false },
          },
          {
            yAxis: nearestIdx(chip.cost_range_90[1]),
            lineStyle: { color: t.lineStrong, width: 1, type: "dotted" },
            label: { show: false },
          }
        );
      }

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "line" },
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number; value: number }>;
            if (!list?.length) return "";
            const idx = list[0].dataIndex;
            const px = binsPrice[idx];
            const prob = binsProb[idx];
            const isProfit = binsProfit[idx];
            return `价位 ${formatPrice(px, precision)}<br/>筹码密度 <b>${prob.toFixed(2)}%</b>（${
              isProfit ? "获利盘" : "上方套牢盘"
            }）`;
          },
        }),
        grid: { left: 46, right: 8, top: 12, bottom: 16 },
        xAxis: {
          type: "value",
          show: false,
        },
        yAxis: {
          type: "category",
          data: labels,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            interval: Math.max(1, Math.floor(labels.length / 7)),
          },
        },
        series: [
          {
            type: "bar",
            barCategoryGap: "12%",
            data: binsProb.map((v, i) => ({
              value: v,
              itemStyle: {
                color: binsProfit[i] ? p.upBarSoft : p.seriesSecondary,
                opacity: binsProfit[i] ? 0.9 : 0.55,
                borderRadius: [0, 2, 2, 0],
              },
            })),
            markLine: {
              silent: true,
              symbol: "none",
              data: markData,
            },
          },
        ],
      };
    },
    [chip, precision]
  );

  if (!chip || binsPrice.length === 0) {
    return (
      <div className="flex h-48 items-center justify-center px-3 text-center text-xs text-faint">
        当前周期暂无筹码分布明细（请切换日K查看）
      </div>
    );
  }

  return (
    <div className="flex flex-col">
      <div ref={domRef} style={{ height }} className="w-full" />
      <div className="grid grid-cols-2 gap-x-2 gap-y-1 border-t border-line bg-canvas/40 px-2.5 py-2 text-2xs">
        <div className="flex items-center justify-between">
          <span className="text-faint">获利盘</span>
          <span className={`num font-semibold ${chip.profit_ratio >= 70 ? "up" : chip.profit_ratio <= 25 ? "down" : "text-fg-strong"}`}>
            {chip.profit_ratio.toFixed(1)}%
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-faint">90%集中</span>
          <span className="num font-medium text-fg">{chip.concentration_90.toFixed(1)}%</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-faint">平均成本</span>
          <span className="num font-medium text-accent">{formatPrice(chip.avg_cost, precision)}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-faint">主筹码峰</span>
          <span className="num font-medium text-fg">{formatPrice(chip.peak_price, precision)}</span>
        </div>
      </div>
    </div>
  );
}
