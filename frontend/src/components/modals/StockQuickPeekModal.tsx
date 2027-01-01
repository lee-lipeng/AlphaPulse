/**
 * 全局空格键 / 悬停速览浮窗（StockQuickPeekModal · UX-02）：
 * - 在任意榜单按 Space 或点击 Eye 图标秒开：1m 分时均价缩略图 + 近 60 日 K 线缩略图 + 核心概念 + 买卖一档 + 一键加自选/进入完整K线；
 * - 支持 ↑ / ↓ 在当前榜单无缝上下切票看图，按 Esc 或 Space 关闭，零打断盯盘节奏。
 */

import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Compass, Copy, ExternalLink, Loader2, Radar, ShieldAlert, Sparkles, Star, X } from "lucide-react";
import { api } from "../../lib/api";
import { refreshWatchlistAfterWrite } from "../../lib/queryClient";
import { boardLabel, formatAmount, formatPct, formatQuoteAmount, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { useCopilotContext } from "../../stores/copilotContext";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { isTopOverlay, useOverlayDismiss } from "../../stores/overlayStack";
import { useQuickPeek } from "../../stores/quickPeek";
import { toast } from "../../stores/toast";
import { Button } from "../ui/Button";
import { Kbd } from "../ui/Tooltip";
import { QuickAlertPopover } from "../widgets/QuickAlertPopover";
import { RedlineSandboxModal } from "../widgets/RedlineSandboxModal";
import { MiniIntradayChart, MiniDailyCandleChart } from "./StockQuickPeekModal.Charts";

export function StockQuickPeekModal() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const { open, symbol, name, list, closePeek, step } = useQuickPeek();
  const [addingWatch, setAddingWatch] = useState(false);
  const [sandboxSym, setSandboxSym] = useState<string | null>(null);

  const watchQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    enabled: open,
    staleTime: 30_000,
  });

  const existingWatchItem = useMemo(
    () =>
      (watchQuery.data?.items || []).find(
        (w) => w.symbol.toUpperCase() === symbol.toUpperCase()
      ) ?? null,
    [watchQuery.data?.items, symbol]
  );

  const dayQuery = useQuery({
    queryKey: ["quick-peek-day", symbol],
    queryFn: ({ signal }) => api.getKline(symbol, "qfq", 90, false, "day", { signal }),
    enabled: open && Boolean(symbol),
    staleTime: 30_000,
  });

  const minQuery = useQuery({
    queryKey: ["quick-peek-1m", symbol],
    queryFn: ({ signal }) => api.getKline(symbol, "qfq", 240, false, "1m", { signal }),
    enabled: open && Boolean(symbol),
    staleTime: 15_000,
  });

  useOverlayDismiss("stock-quick-peek", open, closePeek);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      // 若 CommandPalette 等上层浮层已压在栈顶，则让渡键盘事件避免冲突
      if (!isTopOverlay("stock-quick-peek")) return;
      if (e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        closePeek();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        e.stopPropagation();
        step(1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        e.stopPropagation();
        step(-1);
      } else if (e.key === "Enter") {
        e.preventDefault();
        e.stopPropagation();
        closePeek();
        navigate(`/technical/${encodeURIComponent(symbol)}`);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [open, symbol, closePeek, step, navigate]);

  const idxInList = useMemo(
    () => list.findIndex((x) => x.symbol.toUpperCase() === symbol.toUpperCase()),
    [list, symbol]
  );

  if (!open || !symbol) return null;

  const dayData = dayQuery.data;
  const minData = minQuery.data;
  const q = dayData?.quote || minData?.quote;
  const rawNameCandidates = [dayData?.name, minData?.name, q?.name, name, existingWatchItem?.name];
  const resolvedName =
    rawNameCandidates.find(
      (cand) => Boolean(cand && cand.trim() && cand.trim().toUpperCase() !== symbol.toUpperCase())
    ) || "";
  const displayName = resolvedName || symbol;
  const digits = priceDigitsOf(symbol, dayData?.board);
  const pctCls = trendClass(q?.pct_chg);
  const concepts = dayData?.concepts || [];
  const bid1 = q?.bids?.[0];
  const ask1 = q?.asks?.[0];

  const handleToggleWatchlist = async () => {
    setAddingWatch(true);
    try {
      if (existingWatchItem) {
        await api.deleteWatchlist(existingWatchItem.id);
        await refreshWatchlistAfterWrite(queryClient);
        toast.ok(`已将 ${displayName} (${symbol}) 移出自选`);
      } else {
        await api.addWatchlist({
          symbol,
          name: displayName,
          group_name: "自选股",
        });
        await refreshWatchlistAfterWrite(queryClient);
        toast.ok(`已将 ${displayName} (${symbol}) 加入自选`);
      }
    } catch (err) {
      toast.error((err as Error).message || "更新自选失败");
    } finally {
      setAddingWatch(false);
    }
  };

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-center justify-center bg-canvas/70 p-4 backdrop-blur-[2px]"
      onClick={closePeek}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`${displayName} 速览浮窗`}
        onClick={(e) => e.stopPropagation()}
        className="overlay-surface w-full max-w-[820px] overflow-hidden"
      >
        {/* 顶部证券头 + 切票操作 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-panel px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-md font-semibold text-fg-strong">{displayName}</span>
            {displayName.toUpperCase() !== symbol.toUpperCase() && (
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard
                    ?.writeText(symbol)
                    .then(() => toast.ok(`已复制代码 ${symbol}`, { durationMs: 1600 }))
                    .catch(() => toast.error("复制失败"));
                }}
                className="num inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-xs text-muted transition-colors hover:bg-hover hover:text-accent"
                title="点击复制证券代码"
              >
                <span>{symbol}</span>
                <Copy className="h-2.5 w-2.5 opacity-70" />
              </button>
            )}
            {dayData?.board && <span className="tag">{boardLabel(dayData.board)}</span>}
            {q && (
              <>
                <span className={`num text-lg font-semibold ${pctCls}`}>
                  {formatPrice(q.price, digits)}
                </span>
                <span className={`num text-sm font-medium ${pctCls}`}>
                  {formatPct(q.pct_chg)}
                </span>
                <span className="num text-xs text-muted">{formatQuoteAmount(q)}</span>
                {q.turnover_rate != null && q.turnover_rate > 0 && (
                  <span className="num text-xs text-muted">换 {q.turnover_rate.toFixed(2)}%</span>
                )}
              </>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            {list.length > 1 && (
              <div className="mr-1 inline-flex items-center gap-1 text-2xs text-faint">
                <button
                  type="button"
                  onClick={() => step(-1)}
                  className="btn btn-sm px-1.5"
                  title="上一只 (↑)"
                >
                  <ArrowUp className="h-3 w-3" />
                </button>
                <span className="num">
                  {idxInList >= 0 ? idxInList + 1 : 1}/{list.length}
                </span>
                <button
                  type="button"
                  onClick={() => step(1)}
                  className="btn btn-sm px-1.5"
                  title="下一只 (↓)"
                >
                  <ArrowDown className="h-3 w-3" />
                </button>
              </div>
            )}
            <button
              type="button"
              onClick={closePeek}
              className="rounded p-1 text-muted hover:bg-raised hover:text-fg-strong"
              aria-label="关闭速览"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* 概念标签 + 买卖一档微观条 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/50 px-4 py-1.5 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {dayData?.industry && <span className="tag">{dayData.industry}</span>}
            {concepts.map((c) => (
              <span key={c} className="tag border-accent/50 text-accent">
                {c}
              </span>
            ))}
            {dayData?.chip_summary && (
              <span className="num text-2xs text-muted">
                获利盘{" "}
                <strong className="text-fg-strong">
                  {dayData.chip_summary.profit_ratio.toFixed(1)}%
                </strong>{" "}
                · 均成本 {formatPrice(dayData.chip_summary.avg_cost, digits)}
              </span>
            )}
          </div>

          <div className="num flex flex-wrap items-center gap-3 text-2xs">
            {q?.volume_ratio != null && (
              <span className="text-muted">
                量比 <strong className="text-fg-strong">{q.volume_ratio.toFixed(2)}</strong>
              </span>
            )}
            {q?.turnover_rate != null && (
              <span className="text-muted">
                换手 <strong className="text-fg-strong">{q.turnover_rate.toFixed(2)}%</strong>
              </span>
            )}
            {bid1 && dayData?.up_limit && q && q.price >= dayData.up_limit - 0.005 && (
              <span className="text-up">
                封单 <strong>{formatAmount(bid1.price * bid1.volume_lots * 100)}</strong>
              </span>
            )}
            {bid1 && (
              <span className="text-muted">
                买一 <strong className="up">{formatPrice(bid1.price, digits)}</strong> ({bid1.volume_lots}手)
              </span>
            )}
            {ask1 && (
              <span className="text-muted">
                卖一 <strong className="down">{formatPrice(ask1.price, digits)}</strong> ({ask1.volume_lots}手)
              </span>
            )}
          </div>
        </div>

        {/* 五档微观盘口横向紧凑条 */}
        {q && ((q.bids && q.bids.length > 0) || (q.asks && q.asks.length > 0)) && (
          <div className="num grid grid-cols-2 gap-px border-b border-line bg-line text-2xs">
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 bg-panel px-4 py-1">
              <span className="font-semibold text-up">买五</span>
              {(q.bids || []).slice(0, 5).map((lv, idx) => (
                <span key={`b-${idx}`} className="text-muted">
                  B{idx + 1} <strong className="up">{formatPrice(lv.price, digits)}</strong>/{lv.volume_lots}
                </span>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 bg-panel px-4 py-1">
              <span className="font-semibold text-down">卖五</span>
              {(q.asks || []).slice(0, 5).map((lv, idx) => (
                <span key={`a-${idx}`} className="text-muted">
                  S{idx + 1} <strong className="down">{formatPrice(lv.price, digits)}</strong>/{lv.volume_lots}
                </span>
              ))}
            </div>
          </div>
        )}

        {/* 双图并排：左 1m 分时均价 / 右近 60 日 K 线 */}
        <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-2">
          <div className="bg-panel p-2.5">
            <div className="mb-1 flex items-center justify-between px-1 text-2xs">
              <span className="font-medium text-fg-strong">当日分时 + VWAP 均价线</span>
              {minQuery.isFetching && <Loader2 className="h-3 w-3 animate-spin text-accent" />}
            </div>
            {minData && minData.bars.length > 0 ? (
              <MiniIntradayChart
                bars={minData.bars}
                vwap={minData.indicators.vwap}
                prevClose={
                  q?.prev_close ||
                  minData.quote?.prev_close ||
                  minData.prev_close ||
                  dayData?.prev_close ||
                  undefined
                }
                upLimit={dayData?.up_limit || minData.up_limit}
                downLimit={dayData?.down_limit || minData.down_limit}
                precision={digits}
              />
            ) : (
              <div className="flex h-[180px] items-center justify-center text-xs text-faint">
                {minQuery.isLoading ? "加载分时…" : "暂无分时数据"}
              </div>
            )}
          </div>

          <div className="bg-panel p-2.5">
            <div className="mb-1 flex items-center justify-between px-1 text-2xs">
              <span className="font-medium text-fg-strong">近 60 日 K 线（MA5 / MA20）</span>
              {dayQuery.isFetching && <Loader2 className="h-3 w-3 animate-spin text-accent" />}
            </div>
            {dayData && dayData.bars.length > 0 ? (
              <MiniDailyCandleChart
                bars={dayData.bars}
                ma5={dayData.indicators.ma5}
                ma20={dayData.indicators.ma20}
                precision={digits}
              />
            ) : (
              <div className="flex h-[180px] items-center justify-center text-xs text-faint">
                {dayQuery.isLoading ? "加载日 K…" : "暂无日 K 数据"}
              </div>
            )}
          </div>
        </div>

        {/* 底部操作与快捷键提示 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-panel px-4 py-2">
          <div className="flex items-center gap-2 text-2xs text-faint">
            <span>
              <Kbd>↑</Kbd> <Kbd>↓</Kbd> 切票
            </span>
            <span>
              <Kbd>Enter</Kbd> 进入完整K线
            </span>
            <span>
              <Kbd>Space</Kbd> / <Kbd>Esc</Kbd> 关闭
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <QuickAlertPopover
              symbol={symbol}
              name={q?.name || name}
              price={q?.price}
              theme={dayData?.industry}
              compact={false}
            />
            <Button
              size="sm"
              onClick={() => {
                closePeek();
                openLinkage({ symbol, concept: concepts[0] || dayData?.industry || "" });
              }}
            >
              <Radar className="h-3 w-3 text-accent" />
              联动分时
            </Button>
            <Button size="sm" onClick={() => setSandboxSym(symbol)}>
              <ShieldAlert className="h-3 w-3 text-warn" />
              压异动
            </Button>
            <Button
              size="sm"
              loading={addingWatch}
              onClick={() => void handleToggleWatchlist()}
              title={existingWatchItem ? `当前分组：${existingWatchItem.group_name}（点击移出自选）` : "加入「自选股」分组"}
            >
              <Star
                className={`h-3 w-3 ${existingWatchItem ? "fill-accent text-accent" : "text-accent"}`}
              />
              {existingWatchItem ? "已自选" : "+自选"}
            </Button>
            <Button
              size="sm"
              onClick={() => {
                closePeek();
                navigate(`/trend?symbol=${encodeURIComponent(symbol)}`);
              }}
            >
              <Compass className="h-3 w-3 text-accent" />
              左右侧
            </Button>
            <Button
              size="sm"
              onClick={() => {
                closePeek();
                useCopilotContext
                  .getState()
                  .requestAsk(
                    `请结合当前最新行情、分时承接与日K筹码，深度诊断 ${displayName} (${symbol}) 的短线走势与买卖策略。`
                  );
              }}
              title="直接唤醒右侧 AI 副驾驶诊断该标的"
            >
              <Sparkles className="h-3 w-3 text-accent" />
              AI 诊股
            </Button>
            <Button
              size="sm"
              variant="primary"
              onClick={() => {
                closePeek();
                navigate(`/technical/${encodeURIComponent(symbol)}`);
              }}
            >
              <ExternalLink className="h-3 w-3" />
              完整 K 线分析
            </Button>
          </div>
        </div>
      </div>
      <RedlineSandboxModal symbol={sandboxSym} onClose={() => setSandboxSym(null)} />
    </div>
  );
}
