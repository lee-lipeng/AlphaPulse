import { Bell, BookmarkPlus, Check, Copy, Download, ExternalLink, RefreshCw, Trash2, Upload, Zap } from "lucide-react";
import { IndexOverviewChart } from "../components/charts/IndexOverviewChart";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { WatchlistAddForm } from "../components/widgets/WatchlistAddForm";
import { DEFAULT_WATCHLIST_GROUP, QuickAlertPopover } from "../components/widgets/QuickAlertPopover";
import { WatchlistFilterBar, WatchlistGalleryGrid, WatchlistImportPanel } from "./OverviewPage.WatchGallery";
import {
  BreadthSpectrum,
  Button,
  ConfirmPopover,
  DataState,
  Kbd,
  MicroBar,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
  SkeletonTable,
  SmoothSparkline,
  SortableTh,
  SplitPrice,
  StockAvatar,
  TickCell,
  Tooltip,
  interactiveRowProps,
} from "../components/ui/primitives";
import { downloadApiFile, api } from "../lib/api";
import {
  formatAmount,
  formatQuoteAmount,
  formatMarketCapYi,
  formatPct,
  formatPrice,
  formatSigned,
  priceDigitsOf,
  trendClass,
} from "../lib/format";
import { toast } from "../stores/toast";
import type { useOverviewPageState } from "./OverviewPage.state";

/** 精简动态策略命中理由文案（去除布尔因子冗余的 `(1=是, 0=否)` 与 `(== 1)` 说明）。 */
function formatCompactReason(note: string, isDyn: boolean): string {
  if (!isDyn || !note) return note;
  return note
    .replace(/\s*\(1=是,\s*0=否\)=1(?:\.0+)?/g, "")
    .replace(/\s*\(1=是,\s*0=否\)=0(?:\.0+)?/g, "(否)")
    .replace(/\s*\(1=是,\s*0=否\)/g, "")
    .replace(/\s*\(==\s*1(?:\.0+)?\)/g, "")
    .replace(/\s*==\s*1(?:\.0+)?(?=\s|·|$)/g, "")
    .trim();
}

export function renderMarketPulse(state: NonNullable<ReturnType<typeof useOverviewPageState>>) {
  const { navigate, distTab, setDistTab, lowerDeckTab, setLowerDeckTab, watchGroupFilter, setWatchGroupFilter,
    watchSearch, setWatchSearch, watchViewMode, setWatchViewMode,
    showWatchImport, setShowWatchImport, watchImportText, setWatchImportText, importingWatch,
    watchFileRef, excludeStBreadth, setExcludeStBreadth, indicesQuery, watchlistQuery,
    dynamicGroupItemsQuery, dynamicGroups, activeDynamicGroup, activeDynamicGroupLive,
    refreshingDynId, pinningSym, breadthQuery, watchlist, breadthDist, portfolio, liveIndices,
    liveWatchlist, watchGroups, sortedRows, sortKey, sortDir, toggleSort, watchSparkMap, watchSparkLoading, maxAmount, maxBucketCount,
    handleRefreshDynamicGroup, handleChangeDynamicScope, handleDeleteDynamicGroup,
    handlePinDynamicStock, handleCreateWatchlistGroup, handleDeleteWatchlistGroup,
    handleBatchImportWatchlist, handleWatchFileChange, handleDeleteWatchlist,
  } = state;
  const activeWatchQuery = activeDynamicGroup ? dynamicGroupItemsQuery : watchlistQuery;
  return (<>

      {/* 10 大核心宽基指数 Fey 微光矩阵 */}
      <DataState
        loading={indicesQuery.isLoading && liveIndices.length === 0}
        error={liveIndices.length === 0 ? indicesQuery.error : null}
        onRetry={() => void indicesQuery.refetch()}
        skeleton={<SkeletonMetrics cols={5} />}
      >
        <section className="panel overflow-hidden">
          <div
            data-peek-group="core-indices"
            className="grid grid-cols-2 gap-px bg-line @[580px]/main:grid-cols-6 @[960px]/main:grid-cols-5"
          >
            {liveIndices.map((idx, index) => {
              const cls = trendClass(idx.pct_chg);
              // 中等宽度下，末行只剩一张时把最后四张排成两行。
              const pair = liveIndices.length % 3 === 1 && index >= liveIndices.length - 4;
              return (
                <button
                  key={idx.symbol}
                  type="button"
                  data-peek-symbol={idx.symbol}
                  data-peek-name={idx.name}
                  onClick={() => navigate(`/technical/${encodeURIComponent(idx.symbol)}`)}
                  className={`flex flex-col justify-between bg-panel/85 px-3.5 py-2.5 text-left transition-colors hover:bg-hover/70 @[960px]/main:col-span-1 ${
                    pair ? "@[580px]/main:col-span-3" : "@[580px]/main:col-span-2"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-xs font-medium text-fg-strong">
                      {idx.name}
                    </span>
                    <span className={`num text-xs font-semibold ${cls}`}>
                      {formatPct(idx.pct_chg)}
                    </span>
                  </div>
                  <div className="mt-1.5 flex items-end justify-between gap-2">
                    <div>
                      <TickCell
                        value={idx.price}
                        className="block leading-none text-fg-strong"
                      >
                        <SplitPrice value={idx.price} className="text-md font-medium" />
                      </TickCell>
                      <div className="num mt-1 text-2xs text-faint">
                        额 {formatAmount(idx.amount)}
                      </div>
                    </div>
                    <SmoothSparkline
                      points={idx.sparkline}
                      prevClose={idx.prev_close}
                      isUp={idx.pct_chg >= 0}
                      width={68}
                      height={22}
                    />
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      </DataState>

      {/* 工作台视图分页条：减少首屏长滚动，同时保留一键全展开 */}
      <div className="flex min-h-[32px] flex-wrap items-center justify-between gap-2">
        <Segmented<"watch" | "portfolio" | "all">
          wrap
          ariaLabel="首页内容切换"
          value={lowerDeckTab}
          onChange={setLowerDeckTab}
          options={[
            { value: "watch", label: `自选股与涨跌分布 (${watchlist.length})` },
            {
              value: "portfolio",
              label: portfolio
                ? `模拟持仓 (${portfolio.positions.length} · ${formatSigned(portfolio.total_unrealized_pnl)})`
                : "模拟持仓",
            },
            { value: "all", label: "全部显示" },
          ]}
        />
        {portfolio && lowerDeckTab === "watch" && portfolio.positions.length > 0 && (
          <button
            type="button"
            onClick={() => setLowerDeckTab("portfolio")}
            className="inline-flex items-center gap-2 rounded-sm border border-line bg-panel px-2.5 py-1 text-xs text-muted transition-colors hover:border-line-hover hover:text-fg-strong"
          >
            <span>持仓暴露</span>
            <strong
              className={`num ${
                portfolio.total_exposure_pct > portfolio.regime_cap_pct + 5
                  ? "text-danger"
                  : "text-fg-strong"
              }`}
            >
              {portfolio.total_exposure_pct.toFixed(1)}%
            </strong>
            <span className="text-line-strong">·</span>
            <span className={`num font-medium ${trendClass(portfolio.total_unrealized_pnl)}`}>
              浮盈 {formatSigned(portfolio.total_unrealized_pnl)}
            </span>
          </button>
        )}
      </div>

      {/* 自选表格 + 全市场 5300+ 流光分布与黄白线剪刀差（全面迁移 @container/main 防止右侧坞挤压） */}
      {lowerDeckTab !== "portfolio" && (
      <div className="grid grid-cols-1 gap-4 @[1020px]/main:grid-cols-12">
        <section className="@container panel @[1020px]/main:col-span-8">
          <div className="panel-head flex-wrap gap-2 py-1.5">
            <span className="panel-title">自选观察</span>
            <div className="flex flex-wrap items-center gap-1.5">
              <WatchlistAddForm
                groupName={
                  watchGroupFilter === "ALL" || activeDynamicGroup
                    ? DEFAULT_WATCHLIST_GROUP
                    : watchGroupFilter
                }
              />
              <Button
                size="sm"
                variant={showWatchImport ? "primary" : "default"}
                onClick={() => setShowWatchImport((v) => !v)}
                title="批量导入通达信 .ebk / 同花顺文本 / 自由粘贴代码"
              >
                <Upload className="h-3 w-3" />
                导入
              </Button>
              <a
                href={api.getWatchlistExportUrl("ebk")}
                download="alphapulse_watchlist.ebk"
                onClick={(event) => {
                  event.preventDefault();
                  const { href, download } = event.currentTarget;
                  void downloadApiFile(href, download).catch((error) => toast.error(error.message));
                }}
                className="inline-flex h-7 items-center gap-1 rounded-sm border border-line bg-surface px-2 text-xs text-fg transition-colors hover:border-accent hover:text-fg-strong"
                title="导出当前自选为通达信 .ebk 板块文件"
              >
                <Download className="h-3 w-3" />
                .ebk
              </a>
              <a
                href={api.getWatchlistExportUrl("csv")}
                download="alphapulse_watchlist.csv"
                onClick={(event) => {
                  event.preventDefault();
                  const { href, download } = event.currentTarget;
                  void downloadApiFile(href, download).catch((error) => toast.error(error.message));
                }}
                className="inline-flex h-7 items-center gap-1 rounded-sm border border-line bg-surface px-2 text-xs text-muted transition-colors hover:border-accent hover:text-fg-strong"
                title="导出当前自选为带预警价的 CSV 表格"
              >
                .csv
              </a>
            </div>
          </div>

          {/* 自选分组 Tab（支持新建/删除自定义分组）+ 动态策略分组 + 行内筛选 + 列表/画廊视图切换 */}
          <WatchlistFilterBar
            totalCount={liveWatchlist.length}
            watchGroups={watchGroups}
            dynamicGroups={dynamicGroups}
            watchGroupFilter={watchGroupFilter}
            setWatchGroupFilter={setWatchGroupFilter}
            watchSearch={watchSearch}
            setWatchSearch={setWatchSearch}
            watchViewMode={watchViewMode}
            setWatchViewMode={setWatchViewMode}
            onCreateGroup={handleCreateWatchlistGroup}
            onDeleteGroup={handleDeleteWatchlistGroup}
          />

          {/* 动态策略自选分组单行紧凑控制条（约 32px 高，不额外占用纵向空间） */}
          {activeDynamicGroupLive && (
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 border-b border-info/25 bg-info/6 px-3 py-1 text-2xs">
              <div className="flex min-w-0 items-center gap-1.5">
                <Zap className="h-3 w-3 shrink-0 text-info" />
                <span
                  className="max-w-[200px] truncate font-medium text-fg-strong"
                  title={activeDynamicGroupLive.strategy_name}
                >
                  {activeDynamicGroupLive.strategy_name}
                </span>
                <span
                  className={`shrink-0 rounded-xs border px-1 py-0.2 text-[10px] ${
                    activeDynamicGroupLive.library_type === "custom"
                      ? "border-ok/40 bg-ok/12 text-ok"
                      : "border-line-strong bg-canvas text-faint"
                  }`}
                >
                  {activeDynamicGroupLive.library_type === "custom" ? "自定义" : "模块"}
                </span>
                <span className="num whitespace-nowrap text-muted">
                  {activeDynamicGroupLive.last_refreshed_at ? (
                    <>命中 <strong className="text-fg-strong">{activeDynamicGroupLive.last_matched_count}</strong>/
                      {activeDynamicGroupLive.last_scanned_count} · {activeDynamicGroupLive.last_refreshed_at.slice(11, 19)}</>
                  ) : "待刷新"}
                </span>
                {!activeDynamicGroupLive.strategy_exists && (
                  <span className="shrink-0 rounded-xs border border-danger/45 bg-danger/10 px-1 py-0.2 text-[10px] text-danger">
                    策略已删
                  </span>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                <div
                  role="group"
                  aria-label="动态分组扫描股票池"
                  className="inline-flex h-6 items-center rounded-full border border-line bg-canvas/75 p-0.5"
                >
                  {(
                    [
                      { value: "core", label: "核心龙头" },
                      { value: "watchlist", label: "自选池" },
                      { value: "lake", label: "全数据湖" },
                    ] as const
                  ).map((opt) => {
                    const active = activeDynamicGroupLive.universe_scope === opt.value;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        disabled={refreshingDynId === activeDynamicGroupLive.group_id}
                        aria-pressed={active}
                        onClick={() => {
                          if (!active) {
                            void handleChangeDynamicScope(
                              activeDynamicGroupLive.group_id,
                              opt.value
                            );
                          }
                        }}
                        className={`h-5 rounded-full px-2 text-2xs transition-colors disabled:opacity-50 ${
                          active
                            ? "bg-info/20 font-medium text-fg-strong"
                            : "text-muted hover:text-fg-strong"
                        }`}
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>
                <button
                  type="button"
                  disabled={
                    !activeDynamicGroupLive.strategy_exists ||
                    refreshingDynId === activeDynamicGroupLive.group_id ||
                    dynamicGroupItemsQuery.isFetching
                  }
                  onClick={() => void handleRefreshDynamicGroup(activeDynamicGroupLive.group_id)}
                  className="inline-flex h-6 items-center gap-1 rounded-full border border-info/40 bg-info/14 px-2.5 text-2xs font-medium text-info transition-colors hover:bg-info/22 disabled:opacity-50"
                  title="立即重跑绑定策略刷新满足条件的个股"
                >
                  <RefreshCw
                    className={`h-3 w-3 ${
                      refreshingDynId === activeDynamicGroupLive.group_id ||
                      dynamicGroupItemsQuery.isFetching
                        ? "animate-spin"
                        : ""
                    }`}
                  />
                  刷新
                </button>
                {activeDynamicGroupLive.strategy_exists && (
                  <button
                    type="button"
                    onClick={() =>
                      navigate(
                        `/screener?strategy_id=${encodeURIComponent(activeDynamicGroupLive.strategy_id)}&tab=dsl`
                      )
                    }
                    className="inline-flex h-6 items-center gap-1 rounded-full border border-line bg-canvas/75 px-2.5 text-2xs text-muted transition-colors hover:border-accent hover:text-fg-strong"
                    title="前往条件选股页查看或编辑该策略规则"
                  >
                    <ExternalLink className="h-3 w-3" />
                    策略
                  </button>
                )}
                <ConfirmPopover
                  title={`移除动态分组「${activeDynamicGroupLive.name}」？`}
                  description="仅解除自选动态分组订阅，不会删除策略库中的原策略。"
                  onConfirm={() =>
                    handleDeleteDynamicGroup(
                      activeDynamicGroupLive.group_id,
                      activeDynamicGroupLive.name
                    )
                  }
                >
                  {(triggerProps) => (
                    <button
                      type="button"
                      {...triggerProps}
                      aria-label="移除此动态策略分组"
                      className="inline-flex h-6 w-6 items-center justify-center rounded-full border border-transparent text-faint transition-colors hover:border-danger/35 hover:bg-danger/10 hover:text-danger"
                      title="移除此动态策略分组"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  )}
                </ConfirmPopover>
              </div>
            </div>
          )}

          {showWatchImport && (
            <WatchlistImportPanel
              watchFileRef={watchFileRef}
              importingWatch={importingWatch}
              watchImportText={watchImportText}
              setWatchImportText={setWatchImportText}
              onFileChange={handleWatchFileChange}
              onImportText={() => handleBatchImportWatchlist({ raw_text: watchImportText })}
            />
          )}

          <DataState
            loading={activeWatchQuery.isLoading && sortedRows.length === 0}
            error={activeWatchQuery.data ? null : activeWatchQuery.error}
            onRetry={() => void activeWatchQuery.refetch()}
            skeleton={<SkeletonTable rows={6} cols={7} />}
          >
          {watchViewMode === "gallery" ? (
            <WatchlistGalleryGrid
              rows={sortedRows}
              sparkMap={watchSparkMap}
              sparkLoading={watchSparkLoading}
              onOpenStock={(sym) => navigate(`/technical/${encodeURIComponent(sym)}`)}
              onDeleteWatchlist={handleDeleteWatchlist}
              onPinDynamicStock={(row) => void handlePinDynamicStock(row)}
              pinningSym={pinningSym}
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="dt @max-[880px]:[&_th]:px-1.5 @max-[880px]:[&_td]:px-1.5">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th className="w-[88px] text-center @[720px]:w-[120px] @[780px]:w-[136px]">分时走势</th>
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="涨跌幅"
                      field="pct_chg"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                    />
                    <SortableTh
                      label="换手率"
                      field="turnover"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                      className="hidden @[880px]:table-cell"
                    />
                    <SortableTh
                      label="总市值(亿)"
                      field="total_mv"
                      activeKey={sortKey}
                      direction={sortDir}
                      onToggle={toggleSort}
                      className="hidden @[1000px]:table-cell"
                    />
                    <th className="w-24 border-l border-line text-right">
                      快捷操作
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {sortedRows.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-10 text-center text-faint">
                        {activeDynamicGroupLive && !activeDynamicGroupLive.last_refreshed_at
                          ? "当前条件尚无扫描结果，可在任务中心查看进度或点击「立即刷新」重试。"
                          : activeDynamicGroupLive
                          ? `当前策略「${activeDynamicGroupLive.strategy_name}」在「${activeDynamicGroupLive.universe_scope_label}」中暂无满足条件的标的，可切换股票池或点击上方「立即刷新」。`
                          : (
                            <>
                              当前分组暂无自选标的，可在右上角输入代码添加或按 <Kbd>Ctrl+K</Kbd> 检索全市场标的。
                            </>
                          )}
                      </td>
                    </tr>
                  ) : (
                    sortedRows.map((row) => {
                      const q = row.quote;
                      const digits = priceDigitsOf(row.symbol);
                      const cls = trendClass(q?.pct_chg);
                      const hasAlert = row.alert_above != null || row.alert_below != null;
                      const isDynRow = "is_dynamic" in row && row.is_dynamic;
                      const spark =
                        watchSparkMap[row.symbol] ?? watchSparkMap[row.symbol.toUpperCase()];
                      return (
                        <tr
                          key={isDynRow ? `dyn-${row.symbol}` : row.id}
                          {...interactiveRowProps(
                            () => navigate(`/technical/${encodeURIComponent(row.symbol)}`),
                            row.symbol
                          )}
                          data-peek-name={row.name}
                          className="group cursor-pointer"
                        >
                          <td className="whitespace-nowrap">
                            <div className="flex items-center gap-2.5">
                              <StockAvatar symbol={row.symbol} name={row.name} size="sm" />
                              <div className="min-w-0 max-w-[136px] @[720px]:max-w-[188px] @[880px]:max-w-[240px] @[1200px]:max-w-[420px]">
                                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                                  <span className="font-medium text-fg-strong">{row.name}</span>
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      navigator.clipboard
                                        ?.writeText(row.symbol)
                                        .then(() =>
                                          toast.ok(`已复制证券代码 ${row.symbol}`, { durationMs: 1500 })
                                        )
                                        .catch(() => toast.error("复制失败"));
                                    }}
                                    className="num inline-flex items-center gap-0.5 text-xs text-faint transition-colors hover:text-accent"
                                    title="点击复制证券代码"
                                  >
                                    <span>{row.symbol}</span>
                                    <Copy className="h-2.5 w-2.5 opacity-0 transition-opacity group-hover:opacity-75" />
                                  </button>
                                  {isDynRow ? (
                                    <>
                                      <span className="inline-flex items-center gap-0.5 rounded-full border border-info/35 bg-info/10 px-1.5 py-0.2 text-2xs font-medium text-info">
                                        <Zap className="h-2.5 w-2.5" />
                                        {row.score != null ? `${row.score.toFixed(0)}分` : "动态命中"}
                                      </span>
                                      {row.theme && (
                                        <span className="max-w-full truncate rounded-full bg-surface px-1.5 py-0.2 text-2xs text-muted" title={row.theme}>
                                          {row.theme}
                                        </span>
                                      )}
                                    </>
                                  ) : (
                                    <span className="max-w-full truncate rounded-full bg-surface px-1.5 py-0.2 text-2xs text-muted" title={row.group_name || DEFAULT_WATCHLIST_GROUP}>
                                      {row.group_name || DEFAULT_WATCHLIST_GROUP}
                                    </span>
                                  )}
                                  {hasAlert && (
                                    <span
                                      className="inline-flex items-center gap-0.5 text-2xs text-accent"
                                      title={`盘中价格预警：上破 ${row.alert_above ?? "—"} / 下穿 ${row.alert_below ?? "—"}`}
                                    >
                                      <Bell className="h-3 w-3" />
                                    </span>
                                  )}
                                </div>
                                {row.note && (
                                  <div
                                    className="truncate text-2xs text-faint"
                                    title={formatCompactReason(row.note, isDynRow)}
                                  >
                                    {formatCompactReason(row.note, isDynRow)}
                                  </div>
                                )}
                              </div>
                            </div>
                          </td>
                          <td className="w-[88px] py-1.5 @[720px]:w-[120px] @[780px]:w-[136px]">
                            <div className="mx-auto w-[76px] @[720px]:w-[108px] @[780px]:w-[124px]">
                              <IntradaySparkline
                                points={spark?.points}
                                events={spark?.events}
                                pctChg={q?.pct_chg}
                                height={32}
                                interactive
                                loading={watchSparkLoading && !spark}
                              />
                            </div>
                          </td>
                          <td className={`num text-right font-medium ${cls}`}>
                            <TickCell value={q?.price}>{formatPrice(q?.price, digits)}</TickCell>
                          </td>
                          <td className="num text-right">
                            <span
                              className={`inline-block min-w-[66px] rounded-full px-2 py-0.5 text-center font-medium ${
                                (q?.pct_chg ?? 0) > 0
                                  ? "bg-[var(--color-up-soft)] up"
                                  : (q?.pct_chg ?? 0) < 0
                                    ? "bg-[var(--color-down-soft)] down"
                                    : "bg-surface text-muted"
                              }`}
                            >
                              {formatPct(q?.pct_chg)}
                            </span>
                          </td>
                          <td className="num text-right text-fg">
                            <MicroBar value={q?.amount} max={maxAmount} tone="accent">
                              {formatQuoteAmount(q, true)}
                            </MicroBar>
                          </td>
                          <td className="num hidden text-right text-muted @[880px]:table-cell">
                            {q?.turnover_rate ? `${q.turnover_rate.toFixed(2)}%` : "—"}
                          </td>
                          <td className="num hidden text-right text-muted @[1000px]:table-cell">
                            {formatMarketCapYi(q?.total_mv)}
                          </td>
                          <td
                            className="border-l border-line whitespace-nowrap text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="inline-flex items-center justify-end gap-1">
                              {isDynRow ? (
                                <>
                                  {row.in_static_watchlist ? (
                                    <span
                                      className="inline-flex items-center gap-0.5 rounded-xs border border-ok/35 bg-ok/10 px-1.5 py-0.5 text-2xs text-ok"
                                      title="该标的已在您的静态自选池中"
                                    >
                                      <Check className="h-3 w-3" />
                                      已自选
                                    </span>
                                  ) : (
                                    <button
                                      type="button"
                                      disabled={pinningSym === row.symbol}
                                      onClick={() => void handlePinDynamicStock(row)}
                                      className="inline-flex items-center gap-0.5 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-ok hover:text-ok"
                                      title="将此动态命中标的固定加入静态自选「策略精选」"
                                    >
                                      <BookmarkPlus className="h-3 w-3" />
                                      加自选
                                    </button>
                                  )}
                                  <QuickSymActions symbol={row.symbol} alwaysVisible hideAlert compactIconsOnly />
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
                                    onClick={() => handleDeleteWatchlist(row)}
                                    aria-label={`将 ${row.name} 移出自选`}
                                    className="p-1 text-faint opacity-75 transition-opacity hover:text-danger group-hover:opacity-100"
                                    title="移出自选（5秒内可撤销）"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          )}
          </DataState>
        </section>

        {/* 全市场 5300+ 流光分布光谱与黄白线剪刀差 */}
        <section className="panel @[1020px]/main:col-span-4">
          <div className="panel-head">
            <span className="panel-title">市场赚钱效应结构</span>
            <Segmented
              size="sm"
              ariaLabel="分布对比视图"
              value={distTab}
              onChange={setDistTab}
              options={[
                { value: "full", label: "全市场分布" },
                { value: "indices", label: "宽基对比" },
              ]}
            />
          </div>

          {distTab === "full" && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2 text-2xs text-muted">
              <span
                className="num min-w-0 flex-1"
                role="status"
                aria-label="涨跌统计口径"
                title={breadthDist?.no_trade_note}
              >
                {breadthDist?.snapshot_count ? (
                  <>
                    股票快照 {breadthDist.snapshot_count} 只
                    {breadthDist.exclude_st && ` · 剔除 ST ${breadthDist.excluded_st_count} 只`}
                    {breadthDist.exclude_bse && ` · 剔除北交所 ${breadthDist.excluded_bse_count} 只`}
                    {` · 无成交 ${breadthDist.no_trade_count} 只`}
                    {breadthDist.invalid_quote_count > 0 && ` · 行情无效 ${breadthDist.invalid_quote_count} 只`}
                    {` · 计入 ${breadthDist.sample_count} 只`}
                  </>
                ) : breadthQuery.isLoading ? "正在获取股票快照…" : "暂无可用股票快照"}
              </span>
              <label className="inline-flex shrink-0 cursor-pointer items-center gap-1 hover:text-fg">
                <input
                  type="checkbox"
                  checked={excludeStBreadth}
                  onChange={(e) => setExcludeStBreadth(e.target.checked)}
                  className="h-3 w-3 accent-accent"
                />
                剔除 ST
              </label>
            </div>
          )}
          {distTab === "full" && breadthDist && breadthDist.sample_count > 0 ? (
            <div className="space-y-3 p-3.5">
              <div className="grid grid-cols-3 gap-2 border-b border-line pb-2.5 text-xs">
                <div>
                  <div className="text-faint">样本中位数</div>
                  <div
                    className={`num mt-0.5 text-lg font-semibold ${trendClass(
                      breadthDist.median_pct
                    )}`}
                  >
                    {formatPct(breadthDist.median_pct)}
                  </div>
                </div>
                <div>
                  <div className="inline-flex items-center gap-1 text-faint">
                    <span>黄白线剪刀差</span>
                    <Tooltip
                      content={`样本等权涨跌幅（黄线 ${formatPct(
                        breadthDist.yellow_white_scissors.yellow_line_pct
                      )}）减去上证加权指数涨跌幅（白线 ${formatPct(
                        breadthDist.yellow_white_scissors.white_line_pct
                      )}）。正值代表中小盘题材跑赢权重，赚钱效应扩散；负值代表权重护盘、个股失血。`}
                    />
                  </div>
                  <div
                    className={`num mt-0.5 text-lg font-semibold ${trendClass(
                      breadthDist.yellow_white_scissors.scissors_diff
                    )}`}
                  >
                    {formatPct(breadthDist.yellow_white_scissors.scissors_diff)}
                  </div>
                </div>
                <div>
                  <div className="inline-flex items-center gap-1 text-faint">
                    <span>前5%拥挤度</span>
                    <Tooltip
                      align="right"
                      content="成交额排名前 5% 的个股占样本总成交额的比重。样本不足 20 只或成交额缺失时不计算。"
                    />
                  </div>
                  <div className="num mt-0.5 text-lg font-semibold text-fg-strong">
                    {breadthDist.crowding.top5_pct_turnover_share == null
                      ? "—"
                      : `${breadthDist.crowding.top5_pct_turnover_share.toFixed(1)}%`}
                  </div>
                </div>
              </div>

              {/* 流光分段涨跌光谱条（悬停读取各档家数） */}
              <BreadthSpectrum
                buckets={breadthDist.buckets}
                total={breadthDist.sample_count}
                upCount={breadthDist.up_count}
                downCount={breadthDist.down_count}
              />

              {/* 11 档涨跌分布细栏 */}
              <div className="space-y-1">
                {breadthDist.buckets.map((b) => {
                  const isUp =
                    b.label === "涨停" ||
                    b.label === ">7%" ||
                    b.label === "5~7%" ||
                    b.label === "3~5%" ||
                    b.label === "0~3%";
                  const isFlat = b.label === "平盘";
                  const barColor = isFlat
                    ? "var(--color-flat)"
                    : isUp
                      ? "var(--color-up)"
                      : "var(--color-down)";
                  const widthPct = Math.max(1.5, (b.count / maxBucketCount) * 100);
                  return (
                    <div key={b.label} className="grid grid-cols-12 items-center gap-2 text-xs">
                      <span className="num col-span-3 text-muted">{b.label}</span>
                      <div className="col-span-7 h-2.5 overflow-hidden rounded-full bg-surface">
                        <div
                          className="h-full rounded-full opacity-70"
                          style={{ width: `${widthPct}%`, background: barColor }}
                        />
                      </div>
                      <span
                        className={`num col-span-2 text-right ${
                          isFlat ? "text-muted" : isUp ? "up" : "down"
                        }`}
                      >
                        {b.count}
                      </span>
                    </div>
                  );
                })}
              </div>

              <div className="border-t border-line pt-2 text-xs text-muted">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    涨停 <strong className="num up">{breadthDist.limit_up_count}</strong>
                    {breadthDist.exclude_st && (breadthDist.st_limit_up_count ?? 0) > 0 && (
                      <span className="text-2xs text-faint">
                        {" "}
                        (不含ST · ST涨停 {breadthDist.st_limit_up_count})
                      </span>
                    )}{" "}
                    · 触板未封 <strong className="num text-accent">{breadthDist.broken_board_count}</strong> ·
                    跌停 <strong className="num down">{breadthDist.limit_down_count}</strong> · 大面{" "}
                    <strong className="num text-warn">{breadthDist.big_drawdown_count}</strong>
                  </span>
                </div>
                <div className="mt-1 text-2xs text-faint">
                  {breadthDist.limit_pool_matched_count
                    ? `东财专题池核对 ${breadthDist.limit_pool_matched_count} 只，分布按行情快照统计`
                    : "涨跌停与触板状态按行情快照统计"}
                </div>
                <div className="mt-1 text-faint">
                  {breadthDist.yellow_white_scissors.structure_label}
                </div>
              </div>
            </div>
          ) : distTab === "full" ? (
            <div className="p-4 text-center text-xs text-faint">
              {breadthQuery.isLoading ? (
                <div className="py-12">正在聚合全市场 5300+ 涨跌分布…</div>
              ) : breadthQuery.isError || breadthDist?.data_status === "unavailable" ? (
                <div className="space-y-2 py-10">
                  <div className="text-muted">{breadthDist?.snapshot_count ? "筛选后没有可统计的股票" : "全市场涨跌分布暂不可用"}</div>
                  <Button size="sm" onClick={() => void breadthQuery.refetch()}>
                    重新获取
                  </Button>
                </div>
              ) : (
                <div className="py-12">后台正在自动同步全市场行情，稍候将自动更新，或切换至「宽基对比」。</div>
              )}
            </div>
          ) : (
            <div className="p-3">
              <IndexOverviewChart indices={liveIndices} />
            </div>
          )}
        </section>
      </div>
      )}

      {/* 本地隐私优先模拟持仓与组合暴露风控账本 */}
      </>);
}
