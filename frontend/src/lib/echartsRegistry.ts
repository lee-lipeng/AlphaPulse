/**
 * ECharts 独立按需注册中心（不引入 lightweight-charts，维持纯净包分割）。
 */

import * as echarts from "echarts/core";
import { BarChart, CandlestickChart, LineChart, RadarChart, ScatterChart } from "echarts/charts";
import {
  DataZoomComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  RadarComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { getChartTokens } from "./chartTokens";

echarts.use([
  BarChart,
  CandlestickChart,
  LineChart,
  RadarChart,
  ScatterChart,
  DataZoomComponent,
  GraphicComponent,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  RadarComponent,
  CanvasRenderer,
]);

export { echarts };

export function buildChartTooltip(extra?: Record<string, unknown>) {
  const t = getChartTokens();
  return {
    trigger: "axis",
    backgroundColor: t.overlay,
    borderColor: t.lineStrong,
    borderWidth: 1,
    textStyle: {
      color: t.fgStrong,
      fontSize: 12,
      fontFamily: t.fontMono,
    },
    ...extra,
  };
}
