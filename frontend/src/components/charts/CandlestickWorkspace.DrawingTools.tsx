import { formatAmount, formatPrice } from "../../lib/format";
import { type BuiltinSubIndicatorMode, SUB_TITLES } from "./CandlestickWorkspace.shared";
import type { useCandlestickWorkspaceState } from "./CandlestickWorkspace.state";

export function renderDrawingTools(state: NonNullable<ReturnType<typeof useCandlestickWorkspaceState>>) {
  const { period, subChart, subChart2, precision,  divergences, tradeLevels, onQuickLevelFromPrice,
    stackWrapRef, guideLineRef, mainRef, mainChartApiRef, primarySeriesRef, dragCleanupRef,
    volRef, subRef, sub2Ref, isPointerInsideStackRef, syncByClientXRef, clearAllCrosshairsRef,
    rightAxisW, setHoverIdx, volMetric, setVolMetric, hoverDragTarget, setHoverDragTarget,
    dragPreview, setDragPreview, dragPreviewRef, pluginById, drawTool, drawings, setDrawings,
    measureNote, setMeasureNote, livePalette, intradayAxisMeta, startResizeMain, activeBar,
    barCls, hoveredEvent, activeVolFlag, indAt, renderSubReadout,
  } = state;
  return (<>

      {(measureNote || hoveredEvent) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas px-3 py-1 text-xs">
          <span className="truncate text-accent">
            {measureNote ||
              (hoveredEvent
                ? `[${hoveredEvent.importance}级·${hoveredEvent.source}] ${hoveredEvent.title}`
                : "")}
          </span>
          {hoveredEvent && !measureNote && (
            <span className="num shrink-0 text-faint">{hoveredEvent.time}</span>
          )}
        </div>
      )}

      {/* 图上已画水平线（hline）常驻快捷联动条：支持微调价位、一键设上破/下穿预警、同步入场/止损/目标位至以损定仓与单条删除 */}
      {onQuickLevelFromPrice &&
        drawings.some((d) => d.kind === "hline") && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-canvas/70 px-3 py-1.5 text-2xs">
            <span className="shrink-0 font-medium text-muted">画线价位联动:</span>
            {drawings
              .filter((d) => d.kind === "hline")
              .slice(-4)
              .map((line) => {
                const px = line.p1.price;
                const nudge = (factor: number) => {
                  const nextPx = Number(Math.max(0.01, px * factor).toFixed(precision));
                  setDrawings((prev) =>
                    prev.map((item) =>
                      item.id === line.id
                        ? { ...item, p1: { ...item.p1, price: nextPx } }
                        : item
                    )
                  );
                };
                return (
                  <div
                    key={line.id}
                    className="inline-flex flex-wrap items-center gap-1 rounded-xs border border-line-strong bg-panel px-1.5 py-0.5"
                  >
                    <span className="num font-semibold text-accent">
                      ¥{formatPrice(px, precision)}
                    </span>
                    <button
                      type="button"
                      onClick={() => nudge(0.995)}
                      className="rounded px-1 text-2xs text-faint hover:bg-raised hover:text-fg"
                      title="将该画线下调 0.5%"
                    >
                      -0.5%
                    </button>
                    <button
                      type="button"
                      onClick={() => nudge(1.005)}
                      className="rounded px-1 text-2xs text-faint hover:bg-raised hover:text-fg"
                      title="将该画线上调 0.5%"
                    >
                      +0.5%
                    </button>
                    <span className="h-2.5 w-px bg-line" />
                    <button
                      type="button"
                      onClick={() => onQuickLevelFromPrice("alert_above", px)}
                      className="rounded px-1 text-fg hover:bg-raised hover:text-warn"
                      title="将此画线价位设为盘中上破预警"
                    >
                      上破
                    </button>
                    <button
                      type="button"
                      onClick={() => onQuickLevelFromPrice("alert_below", px)}
                      className="rounded px-1 text-fg hover:bg-raised hover:text-warn"
                      title="将此画线价位设为盘中下穿预警"
                    >
                      下穿
                    </button>
                    <button
                      type="button"
                      onClick={() => onQuickLevelFromPrice("entry", px)}
                      className="rounded px-1 text-accent hover:bg-raised"
                      title="填入下方「以损定仓」入场价并即时重算"
                    >
                      入场
                    </button>
                    <button
                      type="button"
                      onClick={() => onQuickLevelFromPrice("stop_loss", px)}
                      className="rounded px-1 text-down hover:bg-raised"
                      title="同步止损价（持仓同步改止损 + 重算以损定仓）"
                    >
                      止损
                    </button>
                    <button
                      type="button"
                      onClick={() => onQuickLevelFromPrice("target_price", px)}
                      className="rounded px-1 text-up hover:bg-raised"
                      title="同步目标价（持仓同步改止盈 + 重算盈亏比）"
                    >
                      止盈
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setDrawings((prev) => prev.filter((item) => item.id !== line.id))
                      }
                      className="ml-0.5 rounded px-1 text-faint hover:text-danger"
                      title="删除此条画线"
                      aria-label={`删除 ${formatPrice(px, precision)} 画线`}
                    >
                      ×
                    </button>
                  </div>
                );
              })}
          </div>
        )}

      {/* 多窗格贯通式十字线包裹容器（一条实线游标从主图顶沿无断层直贯全部副图，分时/日K/周K/月K/分钟K全周期通用） */}
      <div
        ref={stackWrapRef}
        onMouseEnter={() => {
          isPointerInsideStackRef.current = true;
        }}
        onMouseMove={(e) => {
          isPointerInsideStackRef.current = true;
          const target = e.target as HTMLElement | null;
          // 当鼠标经过窗格间标题栏或分隔条（非 canvas）时，平滑接管垂直贯通线与全副图数值同步
          if (!target || target.tagName !== "CANVAS") {
            syncByClientXRef.current?.(e.clientX);
          }
        }}
        onMouseLeave={() => {
          isPointerInsideStackRef.current = false;
          if (clearAllCrosshairsRef.current) {
            clearAllCrosshairsRef.current();
          } else {
            if (guideLineRef.current) guideLineRef.current.style.opacity = "0";
            setHoverIdx(null);
          }
        }}
        className="relative w-full min-w-0 overflow-hidden select-none"
      >
        <div
          ref={guideLineRef}
          aria-hidden="true"
          style={{
            borderLeftColor: livePalette.crosshair,
            opacity: 0,
            bottom: 24,
          }}
          className="pointer-events-none absolute top-0 left-0 z-[7] w-0 border-l border-solid"
        />

        {/* 窗格 1：主图画布 + 同花顺分时内嵌对称网格与「左价右幅」五档刻度 + 水平线/止损/止盈直接鼠标拖拽 */}
        <div
          className="relative w-full min-w-0 overflow-hidden"
          onMouseMove={(e) => {
            if (drawTool !== "none" || dragPreviewRef.current) return;
            const el = mainRef.current;
            const series = primarySeriesRef.current;
            if (!el || !series) return;
            const rect = el.getBoundingClientRect();
            const y = e.clientY - rect.top;
            const candidates: Array<{
              kind: "hline" | "stop_loss" | "target_price";
              drawingId?: string;
              label: string;
              price: number;
            }> = [];
            for (const d of drawings) {
              if (d.kind === "hline") {
                candidates.push({
                  kind: "hline",
                  drawingId: d.id,
                  label: "水平线",
                  price: d.p1.price,
                });
              }
            }
            if (onQuickLevelFromPrice && tradeLevels?.stopLoss && tradeLevels.stopLoss > 0) {
              candidates.push({
                kind: "stop_loss",
                label: "止损线",
                price: tradeLevels.stopLoss,
              });
            }
            if (onQuickLevelFromPrice && tradeLevels?.targetPrice && tradeLevels.targetPrice > 0) {
              candidates.push({
                kind: "target_price",
                label: "止盈线",
                price: tradeLevels.targetPrice,
              });
            }
            let hit: (typeof candidates)[number] | null = null;
            let bestDist = 7;
            for (const c of candidates) {
              const cy = series.priceToCoordinate(c.price);
              if (cy != null && Math.abs(cy - y) < bestDist) {
                bestDist = Math.abs(cy - y);
                hit = c;
              }
            }
            setHoverDragTarget((prev) => {
              if (!hit && !prev) return null;
              if (
                hit &&
                prev &&
                hit.kind === prev.kind &&
                hit.drawingId === prev.drawingId &&
                hit.price === prev.price
              ) {
                return prev;
              }
              return hit;
            });
          }}
          onMouseDown={(e) => {
            if (e.button !== 0 || drawTool !== "none" || !hoverDragTarget) return;
            const el = mainRef.current;
            const series = primarySeriesRef.current;
            const chartApi = mainChartApiRef.current;
            if (!el || !series || !chartApi) return;
            e.preventDefault();
            e.stopPropagation();

            const target = hoverDragTarget;
            const rect = el.getBoundingClientRect();
            const initY = Math.max(4, Math.min(rect.height - 4, e.clientY - rect.top));
            setDragPreview({
              kind: target.kind,
              drawingId: target.drawingId,
              label: target.label,
              price: target.price,
              y: initY,
            });
            chartApi.applyOptions({ handleScroll: false, handleScale: false });
            document.body.style.userSelect = "none";
            document.body.style.cursor = "ns-resize";

            const onWinMove = (ev: MouseEvent) => {
              const r = el.getBoundingClientRect();
              const clampedY = Math.max(4, Math.min(r.height - 4, ev.clientY - r.top));
              const nextPx = series.coordinateToPrice(clampedY);
              if (nextPx == null || !Number.isFinite(nextPx) || nextPx <= 0) return;
              const rounded = Number(nextPx.toFixed(precision));
              setDragPreview({
                kind: target.kind,
                drawingId: target.drawingId,
                label: target.label,
                price: rounded,
                y: clampedY,
              });
            };

            const onWinUp = () => {
              dragCleanupRef.current?.();
              const finalState = dragPreviewRef.current;
              setDragPreview(null);
              if (!finalState) return;
              if (finalState.kind === "hline" && finalState.drawingId) {
                setDrawings((prev) =>
                  prev.map((item) =>
                    item.id === finalState.drawingId
                      ? { ...item, p1: { ...item.p1, price: finalState.price } }
                      : item
                  )
                );
                setMeasureNote(
                  `已将水平线拖拽至 ¥${formatPrice(finalState.price, precision)}，上方条可一键设预警或同步仓位`
                );
              } else if (
                (finalState.kind === "stop_loss" || finalState.kind === "target_price") &&
                onQuickLevelFromPrice
              ) {
                onQuickLevelFromPrice(finalState.kind, finalState.price);
              }
            };

            dragCleanupRef.current?.();
            dragCleanupRef.current = () => {
              window.removeEventListener("mousemove", onWinMove);
              window.removeEventListener("mouseup", onWinUp);
              document.body.style.userSelect = "";
              document.body.style.cursor = "";
              try {
                const isMin = period === "1m";
                chartApi.applyOptions({ handleScroll: !isMin, handleScale: !isMin });
              } catch {
                // ignore if chart already disposed
              }
              dragCleanupRef.current = null;
            };

            window.addEventListener("mousemove", onWinMove);
            window.addEventListener("mouseup", onWinUp);
          }}
        >
          <div
            ref={mainRef}
            className={`w-full min-w-0 overflow-hidden ${
              drawTool !== "none"
                ? "cursor-crosshair"
                : hoverDragTarget || dragPreview
                  ? "cursor-ns-resize"
                  : ""
            }`}
          />
          {dragPreview && (
            <div
              aria-hidden="true"
              style={{ top: `${dragPreview.y}px` }}
              className="pointer-events-none absolute inset-x-0 z-[12] border-t-2 border-dashed border-accent"
            >
              <span className="num absolute -top-5 left-2 rounded-xs border border-accent bg-panel/95 px-1.5 py-0.5 text-2xs font-semibold text-accent shadow-sm">
                拖拽{dragPreview.label} → ¥{formatPrice(dragPreview.price, precision)}（松手确认）
              </span>
            </div>
          )}
          {period === "1m" && intradayAxisMeta && (
            <div
              aria-hidden="true"
              style={{ right: rightAxisW }}
              className="num pointer-events-none absolute inset-y-0 left-0 z-[4] text-[11px]"
            >
              {/* 竖向交易时段网格线（10:30=25% · 11:30/13:00午休分界=50% · 14:00=75%） */}
              <div
                style={{ left: "25%", borderLeftColor: livePalette.gridLine }}
                className="absolute inset-y-0 border-l"
              />
              <div
                style={{ left: "50%", borderLeftColor: "var(--color-line)" }}
                className="absolute inset-y-0 border-l border-dashed"
              />
              <div
                style={{ left: "75%", borderLeftColor: livePalette.gridLine }}
                className="absolute inset-y-0 border-l"
              />

              {/* 上四分位与下四分位对称细网格线 + 精确昨收基准虚线 */}
              <div
                style={{
                  top: `${intradayAxisMeta.upperQuarterPct}%`,
                  borderTopColor: livePalette.gridLine,
                }}
                className="absolute inset-x-0 border-t"
              />
              <div
                style={{
                  top: `${intradayAxisMeta.prevLinePct}%`,
                  borderTopColor: "var(--color-line-strong)",
                }}
                className="absolute inset-x-0 border-t border-dashed"
              />
              <div
                style={{
                  top: `${intradayAxisMeta.lowerQuarterPct}%`,
                  borderTopColor: livePalette.gridLine,
                }}
                className="absolute inset-x-0 border-t"
              />

              {/* 顶沿：涨停/日内对称上轨（左价 · 右涨幅，置于顶沿涨停线正下方避免穿字） */}
              <div className="absolute inset-x-1.5 top-[6px] flex items-center justify-between leading-none">
                <span className="rounded-xs bg-panel/80 px-1 py-0.5 font-medium up">
                  {formatPrice(intradayAxisMeta.topLabelPrice, precision)}
                </span>
                <span className="rounded-xs bg-panel/80 px-1 py-0.5 font-medium up">
                  +{intradayAxisMeta.topPct.toFixed(2)}%
                </span>
              </div>

              {/* 上半区中位（+1/2 幅度） */}
              <div
                style={{
                  top: `${intradayAxisMeta.upperQuarterPct}%`,
                }}
                className="absolute inset-x-1.5 -translate-y-1/2 flex items-center justify-between text-2xs leading-none opacity-80"
              >
                <span className="rounded-xs bg-panel/75 px-1 up">
                  {formatPrice(intradayAxisMeta.upperQuarterPrice, precision)}
                </span>
                <span className="rounded-xs bg-panel/75 px-1 up">
                  {intradayAxisMeta.upperQuarterPctChg >= 0 ? "+" : ""}
                  {intradayAxisMeta.upperQuarterPctChg.toFixed(2)}%
                </span>
              </div>

              {/* 昨收中轴（左昨收价 · 右 0.00%） */}
              <div
                style={{ top: `${intradayAxisMeta.prevLinePct}%` }}
                className="absolute inset-x-1.5 -translate-y-1/2 flex items-center justify-between leading-none"
              >
                <span className="rounded-xs bg-panel/85 px-1 text-muted">
                  {formatPrice(intradayAxisMeta.refPrev, precision)}
                </span>
                <span className="rounded-xs bg-panel/85 px-1 text-muted">0.00%</span>
              </div>

              {/* 下半区中位（-1/2 幅度） */}
              <div
                style={{
                  top: `${intradayAxisMeta.lowerQuarterPct}%`,
                }}
                className="absolute inset-x-1.5 -translate-y-1/2 flex items-center justify-between text-2xs leading-none opacity-80"
              >
                <span className="rounded-xs bg-panel/75 px-1 down">
                  {formatPrice(intradayAxisMeta.lowerQuarterPrice, precision)}
                </span>
                <span className="rounded-xs bg-panel/75 px-1 down">
                  {intradayAxisMeta.lowerQuarterPctChg > 0 ? "+" : ""}
                  {intradayAxisMeta.lowerQuarterPctChg.toFixed(2)}%
                </span>
              </div>

              {/* 底沿：跌停/日内对称下轨（左价 · 右跌幅，置于底沿跌停线正上方避免穿字） */}
              <div className="absolute inset-x-1.5 bottom-[6px] flex items-center justify-between leading-none">
                <span className="rounded-xs bg-panel/80 px-1 py-0.5 font-medium down">
                  {formatPrice(intradayAxisMeta.bottomLabelPrice, precision)}
                </span>
                <span className="rounded-xs bg-panel/80 px-1 py-0.5 font-medium down">
                  {intradayAxisMeta.bottomPct > 0 ? "+" : ""}
                  {intradayAxisMeta.bottomPct.toFixed(2)}%
                </span>
              </div>
            </div>
          )}
        </div>

        {/* 分时专属同花顺式开休市关键时间刻度带（严格按 0%/25%/50%/75%/100% 像素对齐 241 槽位） */}
        {period === "1m" && (
          <div className="border-t border-line bg-panel py-0.5 text-2xs text-faint">
            <div
              style={{ marginRight: rightAxisW }}
              className="num relative h-4 select-none"
            >
              <span className="absolute left-1 top-1/2 -translate-y-1/2">09:30</span>
              <span className="absolute left-1/4 top-1/2 -translate-x-1/2 -translate-y-1/2">
                10:30
              </span>
              <span className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2">
                11:30/13:00
              </span>
              <span className="absolute left-3/4 top-1/2 -translate-x-1/2 -translate-y-1/2">
                14:00
              </span>
              <span className="absolute right-1 top-1/2 -translate-y-1/2">15:00</span>
            </div>
          </div>
        )}

        {/* 可拖拽主/量能窗格分隔条 */}
        <div
          role="separator"
          aria-orientation="horizontal"
          title="按住上下拖拽调节主图高度"
          onMouseDown={startResizeMain}
          className="h-1 cursor-row-resize border-y border-line bg-canvas/70 transition-colors hover:bg-accent/40"
        />

        {/* 窗格 2：独立量能窗格头 + 画布（分时量 / VOL 成交量 + MAVOL5/10 + 倍量/地量） */}
        <div className="panel-head py-1">
          <div className="flex items-center gap-2">
            <span className="panel-meta">{period === "1m" ? "分时量" : "量能"}</span>
            <button
              type="button"
              onClick={() => setVolMetric((v) => (v === "volume" ? "amount" : "volume"))}
              className="rounded-sm border border-line bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
            >
              {volMetric === "volume" ? "VOL 成交量" : "AMT 成交额"}
            </button>
            {period !== "1m" && activeVolFlag === "double_vol" && (
              <span className="tag border-accent text-2xs text-accent">倍量阳柱</span>
            )}
            {period !== "1m" && activeVolFlag === "ground_vol" && (
              <span className="tag border-line-strong text-2xs text-muted">百日地量</span>
            )}
          </div>
          <div className="num flex flex-wrap items-center gap-3 text-2xs">
            {activeBar && period === "1m" && (
              <>
                <span className={barCls}>现手:{(activeBar.volume / 100).toFixed(0)}手</span>
                <span className="text-fg">额:{formatAmount(activeBar.amount)}</span>
              </>
            )}
            {activeBar && period !== "1m" && (
              <span className="text-fg">
                {volMetric === "amount"
                  ? `额:${formatAmount(activeBar.amount)}`
                  : `量:${(activeBar.volume / 100).toFixed(0)}手`}
              </span>
            )}
            {volMetric === "volume" && period !== "1m" && (
              <>
                <span style={{ color: livePalette.ma5 }}>
                  MAV5:{indAt("mavol5") != null ? `${(indAt("mavol5")! / 100).toFixed(0)}手` : "—"}
                </span>
                <span style={{ color: livePalette.ma10 }}>
                  MAV10:{indAt("mavol10") != null ? `${(indAt("mavol10")! / 100).toFixed(0)}手` : "—"}
                </span>
              </>
            )}
          </div>
        </div>
        <div ref={volRef} className="w-full" />

        {/* 窗格 3：主副图指标 */}
        <div className="panel-head border-t border-line py-1">
          <div className="flex items-center gap-2">
            <span className="panel-meta">
              {subChart.startsWith("plugin:")
                ? `插件 · ${pluginById.get(subChart.slice("plugin:".length))?.name || subChart}`
                : SUB_TITLES[subChart as BuiltinSubIndicatorMode]}
            </span>
            {divergences
              .filter((d) => d.indicator === subChart)
              .slice(-1)
              .map((d) => (
                <span
                  key={`${d.indicator}-${d.end_time}`}
                  className={`tag text-2xs ${
                    d.kind === "bottom"
                      ? "border-[var(--color-up)] up"
                      : "border-[var(--color-warn)] text-warn"
                  }`}
                >
                  {d.label} ({d.end_time.slice(5)})
                </span>
              ))}
          </div>
          <div className="num flex items-center gap-3 text-2xs">{renderSubReadout(subChart)}</div>
        </div>
        <div ref={subRef} className="w-full" />

        {/* 窗格 4（可选第二副图） */}
        {subChart2 !== "none" && (
          <>
            <div className="panel-head border-t border-line py-1">
              <span className="panel-meta">
                副图2 ·{" "}
                {subChart2.startsWith("plugin:")
                  ? `插件 · ${pluginById.get(subChart2.slice("plugin:".length))?.name || subChart2}`
                  : SUB_TITLES[subChart2 as BuiltinSubIndicatorMode]}
              </span>
              <div className="num flex items-center gap-3 text-2xs">
                {renderSubReadout(subChart2)}
              </div>
            </div>
            <div ref={sub2Ref} className="w-full" />
          </>
        )}
      </div>
    </>);
}
