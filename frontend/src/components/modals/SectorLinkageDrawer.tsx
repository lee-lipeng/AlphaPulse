/**
 * 全局「板块联动分时对比舱」侧滑/大浮层（SectorLinkageDrawer）：
 * - 在任意页面点击「联动分时 / 防诱多对比」按钮即可呼出，无需打断当前看盘上下文；
 * - 内置 ESC 关闭、焦点陷阱与实时轮询。
 */

import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Flame, RefreshCw, X } from "lucide-react";
import { api } from "../../lib/api";
import { useRefreshPolicy } from "../../hooks/useRefreshPolicy";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { DataState, SkeletonMetrics } from "../ui/primitives";
import { SectorLinkageCockpit } from "../widgets/SectorLinkageCockpit";

export function SectorLinkageDrawer() {
  const { open, concept, symbol, tradeDate, closeLinkage } = useLinkageDrawer();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const [activeConcept, setActiveConcept] = useState(concept);
  const [activeSymbol, setActiveSymbol] = useState(symbol);

  useEffect(() => {
    if (open) {
      setActiveConcept(concept);
      setActiveSymbol(symbol);
    }
  }, [open, concept, symbol]);

  useOverlayDismiss("sector-linkage-drawer", open, closeLinkage);
  useFocusTrap(dialogRef, open);

  const refreshPolicy = useRefreshPolicy("anomaly");
  const query = useQuery({
    queryKey: ["sector-linkage-compare", activeConcept, activeSymbol, tradeDate || ""],
    queryFn: ({ signal }) =>
      api.getSectorLinkageCompare(
        {
          concept: activeConcept,
          symbol: activeSymbol,
          tradeDate,
          includeBars: true,
        },
        { signal }
      ),
    enabled: open,
    staleTime: 10_000,
    refetchInterval: open && !tradeDate ? refreshPolicy.intervalMs : false,
  });

  if (!open) return null;

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex justify-end bg-black/65 backdrop-blur-[1px]"
      onClick={closeLinkage}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="板块联动分时对比与防诱多诊断舱"
        className="overlay-surface flex h-full w-full max-w-[1160px] flex-col overflow-hidden border-l border-line"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-line bg-surface/70 px-4 py-3">
          <div className="flex min-w-0 items-center gap-2">
            <Flame className="h-4 w-4 shrink-0 text-accent" />
            <h2 className="truncate text-md font-semibold text-fg-strong">
              板块联动分时对比与防诱多诊断 · {query.data?.concept || activeConcept || activeSymbol || "自动匹配主线"}
            </h2>
            {query.data?.as_of && (
              <span className="num text-2xs text-faint">刷新于 {query.data.as_of.slice(11, 19)}</span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
              className="btn btn-sm inline-flex items-center gap-1"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${query.isFetching ? "animate-spin" : ""}`} />
              刷新分时
            </button>
            <button
              type="button"
              onClick={closeLinkage}
              aria-label="关闭板块联动对比舱"
              className="rounded p-1 text-faint hover:bg-raised hover:text-fg-strong"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-4">
          <DataState
            loading={query.isLoading && !query.data}
            error={!query.data ? query.error : null}
            onRetry={() => void query.refetch()}
            skeleton={<SkeletonMetrics cols={5} />}
          >
            {query.data && (
              <SectorLinkageCockpit
                data={query.data}
                compact
                onSelectConcept={(c) => setActiveConcept(c)}
                onSelectFocusSymbol={(sym) => setActiveSymbol(sym)}
                onAfterNavigate={closeLinkage}
              />
            )}
          </DataState>
        </div>
      </div>
    </div>
  );
}
