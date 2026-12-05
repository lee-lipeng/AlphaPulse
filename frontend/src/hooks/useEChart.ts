/**
 * ECharts 生命周期与主题自适应同步 Hook（v4.0 高性能版）：
 * - 独立维护 ResizeObserver（仅挂载时建立一次，轮询更新数据零重建开销）；
 * - 监听全局 `alphapulse:theme-change` 事件，连主题调色盘悬停预览也能同步零撕裂重绘；
 * - 仅引入 echartsRegistry + chartTokens，绝不牵连 lightweight-charts。
 */

import { useEffect, useRef, useState, type DependencyList, type RefObject } from "react";
import type { EChartsCoreOption } from "echarts/core";
import { getChartTokens, type ChartTokens } from "../lib/chartTokens";
import { echarts } from "../lib/echartsRegistry";
import { useSettings } from "../stores/settings";

export function useEChart(
  buildOption: (tokens: ChartTokens) => EChartsCoreOption | null,
  deps: DependencyList
): RefObject<HTMLDivElement | null> {
  const domRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const themeKey = useSettings((s) => `${s.theme}-${s.quoteColorMode}`);
  const [previewTick, setPreviewTick] = useState(0);

  // 响应 ThemePopover 悬停预览广播，使图表与页面皮肤同步瞬时切换
  useEffect(() => {
    const onThemeChange = () => setPreviewTick((v) => v + 1);
    window.addEventListener("alphapulse:theme-change", onThemeChange);
    return () => window.removeEventListener("alphapulse:theme-change", onThemeChange);
  }, []);

  // 挂载期建立单一 ResizeObserver 与卸载清理，不再随数据轮询反复重建
  useEffect(() => {
    const el = domRef.current;
    if (!el) return;
    let raf = 0;
    const obs = new ResizeObserver(() => {
      window.cancelAnimationFrame(raf);
      raf = window.requestAnimationFrame(() => {
        const inst = chartRef.current;
        if (inst && !inst.isDisposed()) inst.resize();
      });
    });
    obs.observe(el);
    return () => {
      window.cancelAnimationFrame(raf);
      obs.disconnect();
      if (chartRef.current && !chartRef.current.isDisposed()) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const el = domRef.current;
    if (!el) return;

    const option = buildOption(getChartTokens());
    if (!option) {
      if (chartRef.current && !chartRef.current.isDisposed()) {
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
    chart.setOption(option, { notMerge: true, lazyUpdate: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, themeKey, previewTick]);

  return domRef;
}
