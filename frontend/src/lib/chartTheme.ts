/**
 * 图表视觉主题兼容导出层：
 * - 非 K 线页面可直接导入 chartTokens / echartsRegistry，避免误将 lightweight-charts 打入无关 chunk。
 */

export {
  CHART_PALETTE,
  getChartTokens,
  getDynamicChartPalette,
  type ChartTokens,
  type DynamicChartPalette,
} from "./chartTokens";
export { buildChartTooltip, echarts } from "./echartsRegistry";
