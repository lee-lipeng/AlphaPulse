/**
 * ECharts 生命周期与主题自适应同步 Hook（v3.0）：
 * - 自动订阅全局主题皮肤与涨跌语义色切换，切换任意深浅主题时毫秒级同步重绘；
 * - 统一管理 init / setOption / ResizeObserver / dispose，消除多页面模板重复。
 */

import { useEffect, useRef, type DependencyList, type RefObject } from "react";
import { echarts, getChartTokens, type ChartTokens } from "../lib/chartTheme";
import { useSettings } from "../stores/settings";
import type { EChartsCoreOption } from "echarts/core";

export function useEChart(
  buildOption: (tokens: ChartTokens) => EChartsCoreOption | null,
  deps: DependencyList
): RefObject<HTMLDivElement | null> {
  const domRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const themeKey = useSettings((s) => `${s.theme}-${s.quoteColorMode}`);

  useEffect(() => {
    const el = domRef.current;
    if (!el) return;

    const option = buildOption(getChartTokens());
    if (!option) {
      if (chartRef.current) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
      return;
    }

    let chart = chartRef.current;
    if (!chart || chart.isDisposed()) {
      chart = echarts.init(el);
      chartRef.current = chart;
    }
    chart.setOption(option, true);

    let raf = 0;
    const obs = new ResizeObserver(() => {
      window.cancelAnimationFrame(raf);
      raf = window.requestAnimationFrame(() => {
        if (chart && !chart.isDisposed()) chart.resize();
      });
    });
    obs.observe(el);

    return () => {
      window.cancelAnimationFrame(raf);
      obs.disconnect();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, themeKey]);

  useEffect(() => {
    return () => {
      if (chartRef.current && !chartRef.current.isDisposed()) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
    };
  }, []);

  return domRef;
}
