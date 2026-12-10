/**
 * Lightweight Charts 独立主题配置中心（不引入 echarts，十字线标签动态跟随主题色）。
 */

import {
  ColorType,
  CrosshairMode,
  LineStyle,
  type ChartOptions,
  type DeepPartial,
} from "lightweight-charts";
import { getChartTokens, getDynamicChartPalette } from "./chartTokens";

export function buildLwChartOptions(
  width: number,
  height: number,
  isIntraday: boolean,
  opts?: {
    showTimeScale?: boolean;
    showVertCrosshair?: boolean;
    hideHorzGrid?: boolean;
    hideVertGrid?: boolean;
    hideRightAxisTicks?: boolean;
    lockViewport?: boolean;
  }
): DeepPartial<ChartOptions> {
  const t = getChartTokens();
  const p = getDynamicChartPalette(t);
  const showTimeScale = opts?.showTimeScale ?? true;
  const showVertCrosshair = opts?.showVertCrosshair ?? false;
  const labelBg = t.isLight ? t.fgStrong : t.lineStrong;
  return {
    layout: {
      background: { type: ColorType.Solid, color: t.panel },
      textColor: t.muted,
      fontSize: 11,
      fontFamily: t.fontMono,
      attributionLogo: false,
    },
    localization: {
      locale: "zh-CN",
      dateFormat: "yyyy-MM-dd",
      timeFormatter: (time: unknown) => {
        if (typeof time === "number") {
          const d = new Date(time * 1000);
          const pad = (n: number) => String(n).padStart(2, "0");
          const y = d.getUTCFullYear();
          const m = pad(d.getUTCMonth() + 1);
          const day = pad(d.getUTCDate());
          const hh = pad(d.getUTCHours());
          const mm = pad(d.getUTCMinutes());
          return `${y}-${m}-${day} ${hh}:${mm}`;
        }
        if (typeof time === "object" && time !== null && "year" in time) {
          const bd = time as { year: number; month: number; day: number };
          return `${bd.year}-${String(bd.month).padStart(2, "0")}-${String(bd.day).padStart(2, "0")}`;
        }
        return String(time);
      },
    },
    grid: {
      vertLines: opts?.hideVertGrid ? { visible: false } : { color: p.gridLine },
      horzLines: opts?.hideHorzGrid ? { visible: false } : { color: p.gridLine },
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: {
        color: p.crosshair,
        style: LineStyle.Solid,
        width: 1,
        visible: showVertCrosshair,
        labelVisible: showTimeScale,
        labelBackgroundColor: labelBg,
      },
      horzLine: {
        color: p.crosshair,
        style: LineStyle.Solid,
        width: 1,
        labelBackgroundColor: labelBg,
      },
    },
    rightPriceScale: {
      borderColor: t.line,
      minimumWidth: 74,
      ...(opts?.hideRightAxisTicks ? { textColor: "transparent" } : {}),
    },
    ...(opts?.lockViewport
      ? {
          handleScroll: false,
          handleScale: false,
        }
      : {}),
    timeScale: {
      visible: showTimeScale,
      borderColor: t.line,
      timeVisible: isIntraday,
      secondsVisible: false,
      fixLeftEdge: isIntraday,
      fixRightEdge: isIntraday,
      lockVisibleTimeRangeOnResize: isIntraday,
    },
    width,
    height,
  };
}
