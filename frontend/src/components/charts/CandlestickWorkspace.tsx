/**
 * TradingView Lightweight Charts 三窗格专业 K 线 / 分时 VWAP 工作台（v3.0 · IND-01 ~ 05）：
 * 1. 窗格 1（主图 ~56%）：K 线或分时 VWAP + 昨收基准虚线 + MA(5/10/20/30/60/120/250)/BOLL/EXPMA/BBI/SAR +
 *    A股涨停/炸板/跌停 K 线染色开关 + 未回补跳空缺口带 + 神奇九转(TD 1~9) + 5 种持久化画线工具；
 * 2. 窗格 2（独立量能窗格 ~18%）：VOL/AMT 成交量柱 + MAVOL5 / MAVOL10 双均量线 + 倍量柱/百日地量柱标记；
 * 3. 窗格 3（多维指标副图 ~26%，支持一键增开第 4 副图）：MACD / KDJ / RSI / CCI / OBV / WR / DMI + 自动顶底背离标记；
 * 4. 全部窗格时间轴与十字光标全同步，支持拖拽分隔条调节主图高度比例，100% 动态跟随 6 套主题与 3 种涨跌语义色。
 */

import {
  Anchor,
  GitCommitHorizontal,
  Loader2,
  Minus,
  Pencil,
  Ruler,
  SlidersHorizontal,
  Trash2,
  TrendingUp,
} from "lucide-react";
import { formatPct, formatPrice } from "../../lib/format";
import { PERIOD_LABELS, shortPluginSeriesLabel, ALL_MA_KEYS, fmtInd } from "./CandlestickWorkspace.shared";
import { renderDrawingTools } from "./CandlestickWorkspace.DrawingTools";
import { useCandlestickWorkspaceState } from "./CandlestickWorkspace.state";
export type { MainOverlayMode, BuiltinSubIndicatorMode, SubIndicatorMode, DrawingToolMode, TradePriceLevels } from "./CandlestickWorkspace.shared";

export function CandlestickWorkspace(props: Parameters<typeof useCandlestickWorkspaceState>[0]) {
  const state = useCandlestickWorkspaceState(props);
  const { period, overlay, precision, upLimit, downLimit,  unfilledGaps, refreshing, highlightLimitCandles,
    setHighlightLimitCandles, showGaps, setShowGaps, showTdSeq, setShowTdSeq, showLargeOrderOverlay,
    setShowLargeOrderOverlay, largeOrderMinWan, setLargeOrderMinWan, enabledMas, setEnabledMas,
    enabledPluginOverlays, setEnabledPluginOverlays, overlayPlugins, drawTool, setDrawTool,
    setPendingPoint, drawings, setDrawings, setMeasureNote, livePalette, intradayAxisMeta,
    activeBar, activeDiff, activePct, barCls, activeCandleTag, indAt, vwapAt,
  } = state;

  return (
    <div className="panel relative overflow-hidden">
      {refreshing && (
        <div className="overlay-surface pointer-events-none absolute top-2 right-2 z-10 inline-flex items-center gap-1.5 px-2 py-0.5 text-2xs text-accent">
          <Loader2 className="h-3 w-3 animate-spin" />
          同步行情中…
        </div>
      )}

      {/* 窗格 1 顶部读数头：分时模式采用同花顺「时间 + 均价 + 数值 + 涨跌额 + 涨跌幅」规范，K线模式展示完整 OHLC */}
      <div className="panel-head flex-wrap gap-2 py-1.5">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs">
          <span className="panel-title">
            {period === "1m" && vwapAt == null ? "分时走势" : PERIOD_LABELS[period]}
          </span>
          {activeBar && period === "1m" && (
            <>
              <span className="num text-muted">
                时间{" "}
                {activeBar.time.length >= 16
                  ? `${activeBar.time.slice(5, 10)} ${activeBar.time.slice(11, 16)}`
                  : activeBar.time}
              </span>
              {vwapAt != null && (
                <span className="num" style={{ color: livePalette.vwap }}>
                  均价:{fmtInd(vwapAt, precision)}
                </span>
              )}
              <span className="num text-muted">
                数值:<strong className={`ml-0.5 font-semibold ${barCls}`}>{formatPrice(activeBar.close, precision)}</strong>
              </span>
              <span className={`num font-medium ${barCls}`}>
                {activeDiff > 0 ? "+" : ""}
                {activeDiff.toFixed(precision)}
              </span>
              <span className={`num font-semibold ${barCls}`}>{formatPct(activePct)}</span>
              {Boolean(intradayAxisMeta && upLimit && upLimit > 0) &&
                Math.abs(activeBar.close - upLimit!) <= (precision === 3 ? 0.001 : 0.01) && (
                  <span className="tag border-[var(--color-up)] text-2xs up">涨停</span>
                )}
              {Boolean(intradayAxisMeta && downLimit && downLimit > 0) &&
                Math.abs(activeBar.close - downLimit!) <= (precision === 3 ? 0.001 : 0.01) && (
                  <span className="tag border-[var(--color-down)] text-2xs down">跌停</span>
                )}
            </>
          )}
          {activeBar && period !== "1m" && (
            <>
              <span className="num text-muted">{activeBar.time}</span>
              <span className="num text-muted">
                开 <strong className="font-normal text-fg">{formatPrice(activeBar.open, precision)}</strong>
              </span>
              <span className="num text-muted">
                高 <strong className="font-normal up">{formatPrice(activeBar.high, precision)}</strong>
              </span>
              <span className="num text-muted">
                低 <strong className="font-normal down">{formatPrice(activeBar.low, precision)}</strong>
              </span>
              <span className="num text-muted">
                收 <strong className={`font-medium ${barCls}`}>{formatPrice(activeBar.close, precision)}</strong>
              </span>
              <span className={`num ${barCls}`}>
                {activeDiff > 0 ? "+" : ""}
                {activeDiff.toFixed(precision)}
              </span>
              <span className={`num font-medium ${barCls}`}>{formatPct(activePct)}</span>
              {activeCandleTag === "limit_up" && (
                <span className="tag border-accent text-2xs text-accent">涨停板</span>
              )}
              {activeCandleTag === "broken_board" && (
                <span className="tag border-[var(--color-warn)] text-2xs text-warn">炸板长上影</span>
              )}
              {activeCandleTag === "limit_down" && (
                <span className="tag border-[var(--color-down)] text-2xs down">跌停板</span>
              )}
            </>
          )}
        </div>

        {/* 均线/布林/EXPMA/BBI/SAR 或分时昨收/涨跌停实时参考 */}
        <div className="num flex flex-wrap items-center gap-2.5 text-2xs">
          {period === "1m" && intradayAxisMeta && (
            <>
              <span className="text-muted">
                昨收:{formatPrice(intradayAxisMeta.refPrev, precision)}
              </span>
              {upLimit != null && upLimit > 0 ? (
                <span className="up">涨停:{formatPrice(upLimit, precision)}</span>
              ) : null}
              {downLimit != null && downLimit > 0 ? (
                <span className="down">跌停:{formatPrice(downLimit, precision)}</span>
              ) : null}
            </>
          )}
          {period !== "1m" && overlay === "ma" && (
            <>
              {ALL_MA_KEYS.filter((k) => enabledMas[k]).map((k) => (
                <span
                  key={k}
                  style={{
                    color: livePalette[k] || livePalette.seriesSecondary,
                  }}
                >
                  {k.toUpperCase()}:{fmtInd(indAt(k), precision)}
                </span>
              ))}
            </>
          )}
          {period !== "1m" && overlay === "boll" && (
            <>
              <span style={{ color: livePalette.bollUpper }}>UP:{fmtInd(indAt("boll_upper"), precision)}</span>
              <span style={{ color: livePalette.bollMid }}>MID:{fmtInd(indAt("boll_mid"), precision)}</span>
              <span style={{ color: livePalette.bollLower }}>LOW:{fmtInd(indAt("boll_lower"), precision)}</span>
            </>
          )}
          {period !== "1m" && overlay === "expma" && (
            <>
              <span style={{ color: livePalette.ma5 }}>EXP12:{fmtInd(indAt("expma12"), precision)}</span>
              <span style={{ color: livePalette.ma20 }}>EXP50:{fmtInd(indAt("expma50"), precision)}</span>
            </>
          )}
          {period !== "1m" && overlay === "bbi" && (
            <span className="text-accent">BBI:{fmtInd(indAt("bbi"), precision)}</span>
          )}
          {period !== "1m" && overlay === "sar" && (
            <span className="text-accent">SAR:{fmtInd(indAt("sar"), precision)}</span>
          )}
          {period !== "1m" && overlay === "supertrend" && (
            <span className={indAt("supertrend_dir") === 1 ? "up" : "down"}>
              ST(10,3):{fmtInd(indAt("supertrend"), precision)}{" "}
              {indAt("supertrend_dir") === 1 ? "(多头)" : indAt("supertrend_dir") === -1 ? "(空头)" : ""}
            </span>
          )}
          {period !== "1m" &&
            overlayPlugins
              .filter((p) => enabledPluginOverlays[p.plugin_id])
              .flatMap((p) =>
                p.series_keys.map((sKey) => (
                  <span key={sKey} className="text-accent">
                    {shortPluginSeriesLabel(p.plugin_id, sKey)}:{fmtInd(indAt(sKey), precision)}
                  </span>
                ))
              )}
        </div>
      </div>

      {/* A 股增强开关 + 均线勾选 + IND-05 轻量画线工具栏 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/45 px-3 py-1 text-2xs">
        <div className="flex flex-wrap items-center gap-1.5">
          {period !== "1m" && overlay === "ma" && (
            <div className="flex flex-wrap items-center gap-1 pr-1.5 border-r border-line">
              {ALL_MA_KEYS.map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setEnabledMas((prev) => ({ ...prev, [k]: !prev[k] }))}
                  className={`rounded-sm px-1.5 py-0.5 transition-colors ${
                    enabledMas[k]
                      ? "bg-raised font-medium text-fg-strong"
                      : "text-faint hover:text-muted"
                  }`}
                >
                  {k.replace("ma", "")}
                </button>
              ))}
            </div>
          )}
          {period !== "1m" && overlayPlugins.length > 0 && (
            <div className="flex flex-wrap items-center gap-1 border-r border-line pr-1.5">
              {overlayPlugins.map((plg) => {
                const active = Boolean(enabledPluginOverlays[plg.plugin_id]);
                return (
                  <button
                    key={plg.plugin_id}
                    type="button"
                    onClick={() =>
                      setEnabledPluginOverlays((prev) => ({
                        ...prev,
                        [plg.plugin_id]: !prev[plg.plugin_id],
                      }))
                    }
                    className={`rounded-sm border px-1.5 py-0.5 transition-colors ${
                      active
                        ? "border-accent bg-accent-deep font-medium text-accent"
                        : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
                    }`}
                    title={`叠加技术指标插件：${plg.name}`}
                  >
                    +{plg.name}
                  </button>
                );
              })}
            </div>
          )}
          {period !== "1m" && (
            <>
              <button
                type="button"
                onClick={() => setHighlightLimitCandles((v) => !v)}
                className={`rounded-sm border px-1.5 py-0.5 transition-colors ${
                  highlightLimitCandles
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="高亮历史涨停板(金红)、炸板长上影(紫)与跌停板(青)"
              >
                涨跌停染色
              </button>
              <button
                type="button"
                onClick={() => setShowGaps((v) => !v)}
                className={`rounded-sm border px-1.5 py-0.5 transition-colors ${
                  showGaps
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="标出近120日未回补跳空缺口支撑/压力带"
              >
                未补缺口({unfilledGaps.length})
              </button>
              <button
                type="button"
                onClick={() => setShowTdSeq((v) => !v)}
                className={`rounded-sm border px-1.5 py-0.5 transition-colors ${
                  showTdSeq
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="神奇九转 TD Sequential 1~9 衰竭拐点序列"
              >
                神奇九转
              </button>
            </>
          )}
        </div>

        {/* 1m 分时专属：主力大单净流曲线与买卖气球开关 */}
        <div className="flex flex-wrap items-center gap-1">
          {period === "1m" && (
            <>
              <button
                type="button"
                onClick={() => setShowLargeOrderOverlay((v) => !v)}
                className={`rounded-sm border px-1.5 py-0.5 transition-colors ${
                  showLargeOrderOverlay
                    ? "border-accent bg-accent-deep text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
                title="在分时图叠加主力大单累计净流虚线与主动大单买卖气球圆点"
              >
                大单流/气球
              </button>
              {showLargeOrderOverlay && (
                <button
                  type="button"
                  onClick={() => setLargeOrderMinWan((v) => (v === 50 ? 100 : 50))}
                  className="num rounded-sm border border-line bg-panel px-1.5 py-0.5 text-muted hover:border-accent hover:text-accent"
                  title="切换分时大单买卖气球显示门槛（50万 / 100万）"
                >
                  ≥{largeOrderMinWan}万
                </button>
              )}
            </>
          )}
        </div>

        {/* IND-05 5 大画线工具 */}
        <div className="flex flex-wrap items-center gap-1">
          <span className="mr-0.5 inline-flex items-center gap-0.5 text-faint">
            <Pencil className="h-3 w-3" />
            画线:
          </span>
          {(
            [
              ["hline", "水平线", Minus],
              ["avwap", "锚定VWAP", Anchor],
              ["ray", "趋势线", TrendingUp],
              ["channel", "通道", SlidersHorizontal],
              ["fib", "黄金分割", GitCommitHorizontal],
              ["measure", "测尺", Ruler],
            ] as const
          ).map(([id, label, Icon]) => {
            const active = drawTool === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  setDrawTool(active ? "none" : id);
                  setPendingPoint(null);
                  setMeasureNote(active ? "" : `画线模式「${label}」：请在K线图点击锚点`);
                }}
                className={`inline-flex items-center gap-0.5 rounded-sm border px-1.5 py-0.5 transition-colors ${
                  active
                    ? "border-accent bg-accent-deep font-medium text-accent"
                    : "border-line bg-panel text-muted hover:border-line-strong hover:text-fg"
                }`}
              >
                <Icon className="h-2.5 w-2.5" />
                {label}
              </button>
            );
          })}
          {drawings.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setDrawings([]);
                setPendingPoint(null);
                setMeasureNote("");
              }}
              className="inline-flex items-center gap-0.5 rounded-sm border border-line px-1.5 py-0.5 text-faint hover:border-[var(--color-danger)] hover:text-danger"
              title="清空当前标的保存的全部画线"
            >
              <Trash2 className="h-2.5 w-2.5" />
              清({drawings.length})
            </button>
          )}
        </div>
      </div>{renderDrawingTools(state)}</div>
  );
}
