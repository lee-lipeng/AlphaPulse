/**
 * 市场总览 · 自选股控制条（分组标签 + 行内秒筛 + 列表/画廊视图切换）与画廊卡片视图：
 * - 列表视图默认开启，确保高密度行情扫描与测试选择器稳定；
 * - 画廊卡片视图采用 Fey Atelier 玻璃微卡排布，完整支持 Space 极速预览、右键快捷菜单与一键复制代码。
 */

import { useState, type ChangeEvent, type RefObject } from "react";
import { Bell, BookmarkPlus, Check, Copy, LayoutGrid, LayoutList, Plus, Search, Trash2, Upload, X, Zap } from "lucide-react";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { DEFAULT_WATCHLIST_GROUP, QuickAlertPopover } from "../components/widgets/QuickAlertPopover";
import {
  Button,
  ConfirmPopover,
  Input,
  Kbd,
  QuickSymActions,
  SplitPrice,
  StockAvatar,
  TickCell,
} from "../components/ui/primitives";
import {
  formatQuoteAmount,
  formatPct,
  priceDigitsOf,
  trendClass,
} from "../lib/format";
import { useQuickPeek } from "../stores/quickPeek";
import { toast } from "../stores/toast";
import type { BatchIntraday1mItem, DynamicWatchlistGroup, DynamicWatchlistItem, WatchlistEntry } from "../types/market";

export function WatchlistFilterBar({
  totalCount,
  watchGroups,
  dynamicGroups = [],
  watchGroupFilter,
  setWatchGroupFilter,
  watchSearch,
  setWatchSearch,
  watchViewMode,
  setWatchViewMode,
  onCreateGroup,
  onDeleteGroup,
}: {
  totalCount: number;
  watchGroups: Array<[string, number]>;
  dynamicGroups?: DynamicWatchlistGroup[];
  watchGroupFilter: string;
  setWatchGroupFilter: (grp: string) => void;
  watchSearch: string;
  setWatchSearch: (v: string) => void;
  watchViewMode: "table" | "gallery";
  setWatchViewMode: (m: "table" | "gallery") => void;
  onCreateGroup?: (name: string) => Promise<void>;
  onDeleteGroup?: (name: string) => Promise<void>;
}) {
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [newGroupName, setNewGroupName] = useState("");
  const [submittingGroup, setSubmittingGroup] = useState(false);

  const showAllTab = watchGroups.length > 1 || dynamicGroups.length > 0;

  const submitCreateGroup = async () => {
    const trimmed = newGroupName.trim();
    if (!trimmed || !onCreateGroup || submittingGroup) return;
    setSubmittingGroup(true);
    try {
      await onCreateGroup(trimmed);
      setNewGroupName("");
      setCreatingGroup(false);
    } catch {
      // 错误提示已在父级 toast 展示，保留输入框方便修正重提交
    } finally {
      setSubmittingGroup(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface/40 px-3 py-1.5 text-2xs">
      <div className="flex flex-wrap items-center gap-1">
        {showAllTab && (
          <button
            type="button"
            onClick={() => setWatchGroupFilter("ALL")}
            className={`rounded-xs border px-2 py-0.5 transition-colors ${
              watchGroupFilter === "ALL"
                ? "border-accent bg-accent-deep font-medium text-accent-strong"
                : "border-transparent text-muted hover:text-fg"
            }`}
          >
            全部 ({totalCount})
          </button>
        )}
        {watchGroups.map(([grp, cnt]) => {
          const isDefault = grp === DEFAULT_WATCHLIST_GROUP;
          const isActive = showAllTab
            ? watchGroupFilter === grp
            : watchGroupFilter === "ALL" || watchGroupFilter === grp;
          const canDelete = !isDefault && Boolean(onDeleteGroup);
          return (
            <div
              key={grp}
              className={`inline-flex items-center rounded-xs border transition-colors ${
                isActive
                  ? "border-accent bg-accent-deep font-medium text-accent-strong"
                  : "border-transparent text-muted hover:text-fg"
              }`}
            >
              <button
                type="button"
                onClick={() => setWatchGroupFilter(grp)}
                className={`py-0.5 ${canDelete ? "pl-2 pr-1" : "px-2"}`}
              >
                {grp} ({cnt})
              </button>
              {canDelete && onDeleteGroup && (
                <ConfirmPopover
                  align="left"
                  title={`删除自选分组「${grp}」？`}
                  description={
                    cnt > 0
                      ? `删除后，该分组内的 ${cnt} 只标的将自动归入「${DEFAULT_WATCHLIST_GROUP}」，不会丢失自选记录。`
                      : `确认删除空分组「${grp}」？`
                  }
                  confirmLabel="确认删除"
                  onConfirm={() => onDeleteGroup(grp)}
                >
                  {(triggerProps) => (
                    <button
                      type="button"
                      {...triggerProps}
                      aria-label={`删除分组 ${grp}`}
                      title={`删除分组「${grp}」`}
                      className="mr-0.5 inline-flex h-4 w-4 items-center justify-center rounded-xs text-faint transition-colors hover:bg-danger/15 hover:text-danger"
                    >
                      <X className="h-2.5 w-2.5" />
                    </button>
                  )}
                </ConfirmPopover>
              )}
            </div>
          );
        })}

        {onCreateGroup &&
          (creatingGroup ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void submitCreateGroup();
              }}
              className="inline-flex items-center gap-1"
            >
              <input
                type="text"
                autoFocus
                maxLength={24}
                value={newGroupName}
                disabled={submittingGroup}
                onChange={(e) => setNewGroupName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    e.preventDefault();
                    setCreatingGroup(false);
                    setNewGroupName("");
                  }
                }}
                placeholder="输入分组名…"
                aria-label="新自选分组名称"
                className="h-5 w-24 rounded-xs border border-accent bg-canvas px-1.5 text-2xs text-fg outline-none placeholder:text-faint"
              />
              <button
                type="submit"
                disabled={submittingGroup || !newGroupName.trim()}
                aria-label="确认创建分组"
                className="inline-flex h-5 items-center rounded-xs border border-accent/60 bg-accent-soft px-1.5 text-2xs font-medium text-accent-strong transition-colors hover:bg-accent-deep disabled:opacity-50"
              >
                <Check className="h-2.5 w-2.5" />
              </button>
              <button
                type="button"
                disabled={submittingGroup}
                onClick={() => {
                  setCreatingGroup(false);
                  setNewGroupName("");
                }}
                aria-label="取消新建分组"
                className="inline-flex h-5 w-5 items-center justify-center rounded-xs border border-line text-faint hover:text-fg-strong"
              >
                <X className="h-2.5 w-2.5" />
              </button>
            </form>
          ) : (
            <button
              type="button"
              onClick={() => setCreatingGroup(true)}
              className="inline-flex items-center gap-0.5 rounded-xs border border-dashed border-line-strong px-1.5 py-0.5 text-muted transition-colors hover:border-accent hover:text-accent"
              title="新建自定义自选分组"
            >
              <Plus className="h-2.5 w-2.5" />
              <span>新建分组</span>
            </button>
          ))}

        {dynamicGroups.length > 0 && (
          <>
            <span className="mx-1 h-3.5 w-px bg-line-strong" aria-hidden="true" />
            {dynamicGroups.map((dg) => {
              const active = watchGroupFilter === dg.group_id;
              return (
                <button
                  key={dg.group_id}
                  type="button"
                  onClick={() => setWatchGroupFilter(dg.group_id)}
                  title={`动态策略分组 · 绑定策略「${dg.strategy_name}」(${dg.universe_scope_label}) · 上次刷新：${dg.last_refreshed_at || "待刷新"}`}
                  className={`inline-flex items-center gap-1 rounded-xs border px-2 py-0.5 transition-colors ${
                    active
                      ? "border-info bg-info/20 font-semibold text-fg-strong"
                      : "border-info/35 bg-info/8 text-info hover:border-info/70 hover:bg-info/15"
                  }`}
                >
                  <Zap className="h-2.5 w-2.5 shrink-0 text-info" />
                  <span className="rounded-xs bg-info/20 px-1 text-[10px] font-medium text-info">
                    动态
                  </span>
                  <span className="max-w-[120px] truncate">{dg.name}</span>
                  <span className="num">({dg.last_refreshed_at ? dg.last_matched_count : "待刷新"})</span>
                </button>
              );
            })}
          </>
        )}
      </div>

      <div className="flex items-center gap-1.5">
        <div className="relative flex items-center">
          <Search className="pointer-events-none absolute left-2 h-3 w-3 text-faint" />
          <input
            type="text"
            value={watchSearch}
            onChange={(e) => setWatchSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                if (watchSearch) setWatchSearch("");
                e.currentTarget.blur();
              }
            }}
            placeholder="筛选自选…"
            aria-label="筛选自选标的"
            className="h-6 w-28 rounded-full border border-line bg-canvas/80 pl-6 pr-5 text-2xs text-fg outline-none transition-colors placeholder:text-faint focus:w-36 focus:border-accent"
          />
          {watchSearch && (
            <button
              type="button"
              onClick={() => setWatchSearch("")}
              aria-label="清空自选筛选"
              className="absolute right-1.5 text-faint hover:text-fg-strong"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        <div
          className="inline-flex items-center rounded-full border border-line bg-canvas/70 p-0.5"
          role="group"
          aria-label="自选视图切换"
        >
          <button
            type="button"
            aria-label="列表视图"
            aria-pressed={watchViewMode === "table"}
            title="切换为高密度列表视图"
            onClick={() => setWatchViewMode("table")}
            className={`rounded-full p-1 transition-colors ${
              watchViewMode === "table"
                ? "bg-accent-soft text-accent-strong"
                : "text-muted hover:text-fg-strong"
            }`}
          >
            <LayoutList className="h-3 w-3" />
          </button>
          <button
            type="button"
            aria-label="画廊卡片视图"
            aria-pressed={watchViewMode === "gallery"}
            title="切换为 Fey 画廊卡片视图"
            onClick={() => setWatchViewMode("gallery")}
            className={`rounded-full p-1 transition-colors ${
              watchViewMode === "gallery"
                ? "bg-accent-soft text-accent-strong"
                : "text-muted hover:text-fg-strong"
            }`}
          >
            <LayoutGrid className="h-3 w-3" />
          </button>
        </div>
      </div>
    </div>
  );
}

export function WatchlistImportPanel({
  watchFileRef,
  importingWatch,
  watchImportText,
  setWatchImportText,
  onFileChange,
  onImportText,
}: {
  watchFileRef: RefObject<HTMLInputElement | null>;
  importingWatch: boolean;
  watchImportText: string;
  setWatchImportText: (v: string) => void;
  onFileChange: (e: ChangeEvent<HTMLInputElement>) => Promise<void>;
  onImportText: () => Promise<void>;
}) {
  return (
    <div className="space-y-2 border-b border-line bg-canvas px-3 py-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-fg-strong">
          批量导入自选（支持通达信 .ebk / 同花顺文本 / CSV / 自由粘贴 6 位代码）
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            ref={watchFileRef}
            type="file"
            accept=".ebk,.txt,.csv,.tsv"
            className="hidden"
            onChange={(e) => void onFileChange(e)}
          />
          <Button
            size="sm"
            variant="primary"
            loading={importingWatch}
            onClick={() => watchFileRef.current?.click()}
          >
            <Upload className="h-3 w-3" />
            选择 .ebk / .txt
          </Button>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          controlSize="sm"
          mono
          value={watchImportText}
          onChange={(e) => setWatchImportText(e.target.value)}
          placeholder="或直接粘贴多个代码，如 600519 300750 1688981 0000001..."
          className="min-w-[220px] flex-1"
        />
        <Button
          size="sm"
          variant="primary"
          disabled={!watchImportText.trim()}
          loading={importingWatch}
          onClick={() => void onImportText()}
        >
          解析并导入
        </Button>
      </div>
    </div>
  );
}

export function WatchlistGalleryGrid({
  rows,
  sparkMap = {},
  sparkLoading = false,
  onOpenStock,
  onDeleteWatchlist,
  onPinDynamicStock,
  pinningSym,
}: {
  rows: Array<WatchlistEntry | DynamicWatchlistItem>;
  sparkMap?: Record<string, BatchIntraday1mItem>;
  sparkLoading?: boolean;
  onOpenStock: (symbol: string) => void;
  onDeleteWatchlist: (row: WatchlistEntry) => void;
  onPinDynamicStock?: (row: DynamicWatchlistItem) => void;
  pinningSym?: string | null;
}) {
  const openPeek = useQuickPeek((s) => s.openPeek);

  if (rows.length === 0) {
    return (
      <div className="py-10 text-center text-xs text-faint">
        当前条件下暂无自选标的，可在右上角添加或按 <Kbd>Ctrl+K</Kbd> 检索全市场标的。
      </div>
    );
  }

  const peekList = rows.map((r) => ({ symbol: r.symbol, name: r.name }));

  return (
    <div
      data-peek-group="watchlist-gallery"
      className="grid grid-cols-1 gap-2.5 p-3 @[520px]:grid-cols-2 @[820px]:grid-cols-3 @[1140px]:grid-cols-4"
    >
      {rows.map((row) => {
        const q = row.quote;
        const digits = priceDigitsOf(row.symbol);
        const cls = trendClass(q?.pct_chg);
        const hasAlert = row.alert_above != null || row.alert_below != null;
        const spark = sparkMap[row.symbol] ?? sparkMap[row.symbol.toUpperCase()];
        return (
          <div
            key={row.id}
            tabIndex={0}
            data-peek-symbol={row.symbol}
            data-peek-name={row.name}
            onClick={() => onOpenStock(row.symbol)}
            onKeyDown={(e) => {
              if (e.target !== e.currentTarget) return;
              if (e.key === "Enter") {
                e.preventDefault();
                onOpenStock(row.symbol);
              } else if (e.key === " ") {
                e.preventDefault();
                openPeek(row.symbol, row.name, peekList);
              }
            }}
            className="group relative flex cursor-pointer flex-col justify-between rounded-[var(--radius-sm)] border border-line bg-canvas/55 p-3 transition-all hover:border-line-hover hover:bg-hover/60 focus-visible:border-accent focus-visible:outline-none"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <StockAvatar symbol={row.symbol} name={row.name} size="sm" />
                <div className="min-w-0">
                  <div className="flex items-center gap-1">
                    <span className="truncate text-xs font-semibold text-fg-strong">
                      {row.name}
                    </span>
                    {hasAlert && (
                      <Bell
                        className="h-3 w-3 shrink-0 text-accent"
                        aria-label="已设盘中预警"
                      />
                    )}
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        navigator.clipboard
                          ?.writeText(row.symbol)
                          .then(() => toast.ok(`已复制代码 ${row.symbol}`, { durationMs: 1500 }))
                          .catch(() => toast.error("复制失败"));
                      }}
                      className="num inline-flex items-center gap-0.5 text-2xs text-faint hover:text-accent"
                      title="点击复制代码"
                    >
                      <span>{row.symbol}</span>
                      <Copy className="h-2.5 w-2.5 opacity-0 transition-opacity group-hover:opacity-80" />
                    </button>
                    <span className="rounded-full bg-surface px-1.5 text-2xs text-muted">
                      {row.group_name || DEFAULT_WATCHLIST_GROUP}
                    </span>
                  </div>
                </div>
              </div>

              <span
                className={`num shrink-0 rounded-full px-2 py-0.5 text-2xs font-semibold ${
                  (q?.pct_chg ?? 0) > 0
                    ? "bg-[var(--color-up-soft)] up"
                    : (q?.pct_chg ?? 0) < 0
                      ? "bg-[var(--color-down-soft)] down"
                      : "bg-surface text-muted"
                }`}
              >
                {formatPct(q?.pct_chg)}
              </span>
            </div>

            <div className="mt-2">
              <IntradaySparkline
                points={spark?.points}
                events={spark?.events}
                pctChg={q?.pct_chg}
                height={42}
                showVolume
                interactive
                loading={sparkLoading && !spark}
              />
            </div>

            <div className="mt-2 flex items-end justify-between gap-2">
              <div>
                <TickCell value={q?.price} className={`block leading-none ${cls}`}>
                  <SplitPrice value={q?.price} digits={digits} className="text-lg font-medium" />
                </TickCell>
                <div className="num mt-1 flex items-center gap-2 text-2xs text-faint">
                  <span>{formatQuoteAmount(q)}</span>
                  {q?.turnover_rate != null && q.turnover_rate > 0 && (
                    <span>换 {q.turnover_rate.toFixed(1)}%</span>
                  )}
                </div>
              </div>

              <div
                className="inline-flex items-center gap-1"
                onClick={(e) => e.stopPropagation()}
              >
                {"is_dynamic" in row && row.is_dynamic ? (
                  <>
                    {row.score != null && (
                      <span className="num rounded-xs border border-info/35 bg-info/10 px-1.5 py-0.5 text-2xs font-medium text-info">
                        {row.score.toFixed(0)}分
                      </span>
                    )}
                    <QuickSymActions symbol={row.symbol} alwaysVisible hideAlert compactIconsOnly />
                    {row.in_static_watchlist ? (
                      <span
                        className="inline-flex items-center gap-0.5 px-1 text-2xs text-ok"
                        title="已在静态自选中"
                      >
                        <Check className="h-3 w-3" />
                      </span>
                    ) : (
                      onPinDynamicStock && (
                        <button
                          type="button"
                          disabled={pinningSym === row.symbol}
                          onClick={() => onPinDynamicStock(row)}
                          aria-label={`固定 ${row.name} 到静态自选`}
                          className="p-1 text-faint hover:text-ok"
                          title="固定加入静态自选「策略精选」"
                        >
                          <BookmarkPlus className="h-3.5 w-3.5" />
                        </button>
                      )
                    )}
                  </>
                ) : (
                  <>
                    <QuickAlertPopover
                      symbol={row.symbol}
                      name={row.name}
                      price={q?.price}
                      watchlistId={row.id}
                      initialGroup={row.group_name}
                      initialNote={row.note}
                      initialAbove={row.alert_above}
                      initialBelow={row.alert_below}
                      compact
                    />
                    <QuickSymActions symbol={row.symbol} alwaysVisible hideAlert compactIconsOnly />
                    <button
                      type="button"
                      onClick={() => onDeleteWatchlist(row)}
                      aria-label={`将 ${row.name} 移出自选`}
                      className="p-1 text-faint opacity-70 transition-opacity hover:text-danger group-hover:opacity-100"
                      title="移出自选（5秒内可撤销）"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </>
                )}
              </div>
            </div>

            {row.note && (
              <div
                className="mt-2 truncate border-t border-line/60 pt-1.5 text-2xs text-faint"
                title={row.note}
              >
                {"is_dynamic" in row && row.is_dynamic
                  ? row.note
                      .replace(/\s*\(1=是,\s*0=否\)=1(?:\.0+)?/g, "")
                      .replace(/\s*\(1=是,\s*0=否\)=0(?:\.0+)?/g, "(否)")
                      .replace(/\s*\(1=是,\s*0=否\)/g, "")
                  : row.note}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
