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
import { getThemeSignature, useSettings } from "../stores/settings";

export function useEChart(
  buildOption: (tokens: ChartTokens) => EChartsCoreOption | null,
  deps: DependencyList,
  group?: string
): RefObject<HTMLDivElement | null> {
  const domRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const observerRef = useRef<ResizeObserver | null>(null);
  const observedElRef = useRef<HTMLDivElement | null>(null);
  const rafRef = useRef<number>(0);
  const themeKey = useSettings(getThemeSignature);
  const [previewTick, setPreviewTick] = useState(0);

  // 响应 ThemePopover 悬停预览广播，使图表与页面皮肤同步瞬时切换
  useEffect(() => {
    const onThemeChange = () => setPreviewTick((v) => v + 1);
    window.addEventListener("alphapulse:theme-change", onThemeChange);
    return () => window.removeEventListener("alphapulse:theme-change", onThemeChange);
  }, []);

  // 无条件卸载清理：无论容器是否延迟挂载或动态重建，卸载时均彻底释放 rAF、ResizeObserver 与实例
  useEffect(() => {
    return () => {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = 0;
      observerRef.current?.disconnect();
      observerRef.current = null;
      observedElRef.current = null;
      if (chartRef.current && !chartRef.current.isDisposed()) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const el = domRef.current;
    if (!el) {
      if (observerRef.current) {
        observerRef.current.disconnect();
        observerRef.current = null;
        observedElRef.current = null;
      }
      if (chartRef.current && !chartRef.current.isDisposed()) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
      return;
    }

    const option = buildOption(getChartTokens());
    if (!option) {
      if (chartRef.current && !chartRef.current.isDisposed()) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
      return;
    }

    let chart = chartRef.current;
    if (chart && !chart.isDisposed() && chart.getDom() !== el) {
      chart.dispose();
      chart = null;
      chartRef.current = null;
    }
    if (!chart || chart.isDisposed()) {
      chart = echarts.init(el);
      chartRef.current = chart;
    }
    if (group) {
      chart.group = group;
      echarts.connect(group);
    }

    if (observedElRef.current !== el) {
      observerRef.current?.disconnect();
      const obs = new ResizeObserver(() => {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = window.requestAnimationFrame(() => {
          const inst = chartRef.current;
          if (inst && !inst.isDisposed()) inst.resize();
        });
      });
      obs.observe(el);
      observerRef.current = obs;
      observedElRef.current = el;
    }

    chart.setOption(option, { notMerge: true, lazyUpdate: true });
    // 首帧渲染后补一次 rAF 自适应 resize，避免切 Tab/Grid 容器刚挂载时图表宽度未撑满
    window.cancelAnimationFrame(rafRef.current);
    rafRef.current = window.requestAnimationFrame(() => {
      const inst = chartRef.current;
      if (inst && !inst.isDisposed()) inst.resize();
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, themeKey, previewTick]);

  return domRef;
}
