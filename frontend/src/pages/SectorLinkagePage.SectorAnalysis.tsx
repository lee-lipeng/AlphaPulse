import { Flame, Plus, Trash2, TrendingDown, TrendingUp } from "lucide-react";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { Button, DataState, Panel, SecuritySearchInput, Segmented, SkeletonMetrics } from "../components/ui/primitives";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { MultiStockIntradayCompare } from "../components/widgets/MultiStockIntradayCompare";
import { SectorLinkageCockpit } from "../components/widgets/SectorLinkageCockpit";
import { formatAmount, formatPct, trendClass } from "../lib/format";
import { SectorRaceChart, IntradaySentimentMicroChart } from "./SectorLinkagePage.Charts";
import type { useSectorLinkagePageState } from "./SectorLinkagePage.state";
import { renderSectorWatch } from "./SectorLinkagePage.SectorWatch";

export function renderSectorAnalysis(state: NonNullable<ReturnType<typeof useSectorLinkagePageState>>) {
  const {
    navigate, wingTab, setWingTab, chartTab, setChartTab, selectedConcept, setSelectedConcept,
    focusSymbol, setFocusSymbol, setActiveGroupId, newGroupName, setNewGroupName, addSymInput,
    setAddSymInput, addSymRes, setAddSymRes, savingGroups, compareGroups, activeCompareGroup,
    activeCompareSymbols, customIndexCurve, customCompareLoading, customCompareItems,
    handleAddSymbolToGroup, handleRemoveSymbolFromGroup, handleCreateGroup,
    handleDeleteActiveGroup, radar, cockpitQuery, activeWingRows, radarCurves,
    radarCurvesLoading, minuteSamples, minuteQuery,
  } = state;
  const useBreadth = (radar?.sentiment_intraday_curve?.length ?? 0) < 2 && (minuteSamples?.breadth.length ?? 0) >= 2;
  const pendingMinutes = minuteQuery.isFetching && !minuteSamples;
  return (<>

        {/* 中段上：左 7 列全天板块强度分时赛跑 / 盘中情绪轨，右 5 列资金进攻 vs 退潮双翼榜 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <div className="xl:col-span-7">
            <Panel
              title={chartTab === "race" ? "板块强弱分时" : useBreadth ? "成分股涨跌分时" : "盘中情绪分时"}
              meta={
                chartTab === "race"
                  ? "实线为进攻方向 · 虚线为退潮方向"
                  : useBreadth ? "全市场实采不足 · 以下为板块样本" : "情绪分、炸板率与红盘比"
              }
              actions={
                <Segmented<"race" | "sentiment">
                  size="sm"
                  ariaLabel="盘中走势图切换"
                  value={chartTab}
                  onChange={setChartTab}
                  options={[
                    { value: "race", label: "板块分时赛跑" },
                    { value: "sentiment", label: "盘中情绪微观轨" },
                  ]}
                />
              }
            >
              <div className="p-2">
                <ErrorBoundary resetKey={`radar-chart-${chartTab}`}>
                  {chartTab === "race" ? (
                    <SectorRaceChart
                      series={radar?.sector_race_series || []}
                      supplemental={minuteSamples?.sectors}
                      loading={pendingMinutes}
                      onPickSector={(th) => {
                        setSelectedConcept(th);
                        setFocusSymbol("");
                      }}
                    />
                  ) : (
                    <IntradaySentimentMicroChart
                      points={radar?.sentiment_intraday_curve || []}
                      breadth={useBreadth ? minuteSamples?.breadth : undefined}
                      loading={pendingMinutes}
                    />
                  )}
                </ErrorBoundary>
              </div>
            </Panel>
          </div>

          <div className="xl:col-span-5">
            <Panel
              title="资金进攻方向 vs 退潮方向双翼雷达"
              meta="点击任意板块即刻切换下方五类角色分时对比舱"
              actions={
                <Segmented<"attack" | "retreat">
                  size="sm"
                  ariaLabel="进攻退潮切换"
                  value={wingTab}
                  onChange={setWingTab}
                  options={[
                    { value: "attack", label: `进攻方向 (${radar?.attack_sectors.length ?? 0})` },
                    { value: "retreat", label: `退潮方向 (${radar?.retreat_sectors.length ?? 0})` },
                  ]}
                />
              }
            >
              <div className="max-h-[322px] overflow-x-auto overflow-y-auto">
                <table className="dt [&_th]:px-1.5 [&_td]:px-1.5">
                  <thead>
                    <tr>
                      <th>板块 / 阶段</th>
                      <th className="text-right">涨幅 / 3m</th>
                      <th className="text-right">主力净流</th>
                      <th className="text-right">停/炸</th>
                      <th>领涨锚</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeWingRows.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-8 text-center text-xs text-faint">
                          暂无板块资金数据
                        </td>
                      </tr>
                    ) : (
                      activeWingRows.map((row) => {
                        const isSelected = row.theme === selectedConcept;
                        return (
                          <tr
                            key={`${wingTab}-${row.theme}`}
                            onClick={() => {
                              setSelectedConcept(row.theme);
                              setFocusSymbol("");
                            }}
                            className={`cursor-pointer ${isSelected ? "bg-accent-deep/35" : ""}`}
                          >
                            <td className="max-w-[90px] whitespace-nowrap">
                              <div className="flex items-center gap-1" title={row.theme}>
                                {wingTab === "attack" ? (
                                  <TrendingUp className="h-3 w-3 shrink-0 text-up" />
                                ) : (
                                  <TrendingDown className="h-3 w-3 shrink-0 text-down" />
                                )}
                                <span className="truncate font-medium text-fg-strong">{row.theme}</span>
                              </div>
                              <div className="truncate text-2xs text-faint">
                                {row.phase_tag}{row.up_ratio_pct != null && ` · 红盘 ${row.up_ratio_pct.toFixed(0)}%`}
                              </div>
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <div className={`font-semibold ${trendClass(row.avg_pct_chg)}`}>
                                {formatPct(row.avg_pct_chg)}
                              </div>
                              <div className="text-2xs text-faint">
                                {radar?.session &&
                                (radar.session === "morning" || radar.session === "afternoon")
                                  ? (
                                      <span className={trendClass(row.ret_3m)}>
                                        3m {formatPct(row.ret_3m)}
                                      </span>
                                    )
                                  : Math.abs(row.ret_3m) >= 0.005
                                    ? (
                                        <span className={trendClass(row.ret_3m)}>
                                          3m {formatPct(row.ret_3m)}
                                        </span>
                                      )
                                    : "3m —"}
                              </div>
                            </td>
                            <td className="num whitespace-nowrap text-right">
                              <div className={`font-medium ${trendClass(row.main_net_inflow)}`}>
                                {row.main_net_inflow >= 0 ? "+" : ""}
                                {formatAmount(row.main_net_inflow)}
                              </div>
                              {row.net_delta_15m !== 0 && (
                                <div className={`text-2xs ${trendClass(row.net_delta_15m)}`}>
                                  Δ15m {row.net_delta_15m > 0 ? "+" : ""}
                                  {formatAmount(row.net_delta_15m)}
                                </div>
                              )}
                            </td>
                            <td className="num whitespace-nowrap text-right text-xs">
                              <span className="up font-semibold">{row.limit_up_count}</span>
                              <span className="mx-0.5 text-faint">/</span>
                              <span className={row.broken_count >= 2 ? "text-warn font-semibold" : "text-muted"}>
                                {row.broken_count}
                              </span>
                            </td>
                            <td className="whitespace-nowrap py-1 text-xs">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  if (row.leader_symbol) {
                                    setSelectedConcept(row.theme);
                                    setFocusSymbol(row.leader_symbol);
                                  }
                                }}
                                className="block text-left hover:text-accent"
                              >
                                <div className="flex items-center justify-between gap-1">
                                  <span className="max-w-[56px] truncate text-fg" title={row.leader_name}>
                                    {row.leader_name}
                                  </span>
                                  <span className={`num text-2xs ${trendClass(row.leader_pct)}`}>
                                    {formatPct(row.leader_pct, 1)}
                                  </span>
                                </div>
                                {row.leader_symbol && (
                                  <div className="mt-0.5">
                                    <IntradaySparkline
                                      points={radarCurves[row.leader_symbol]?.points}
                                      pctChg={row.leader_pct}
                                      width={48}
                                      height={16}
                                      interactive={false}
                                      loading={radarCurvesLoading && !radarCurves[row.leader_symbol]}
                                    />
                                  </div>
                                )}
                              </button>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>
        </div>

        {/* 中段下：自定义跨板块多股分时同屏联盯舱（v5.0 持久化预设 + 盘中自动刷新） */}
        <section className="space-y-2">
          <div className="panel flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-semibold text-fg-strong">跨板块自选多股联盯组</span>
              {compareGroups.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  onClick={() => setActiveGroupId(g.id)}
                  className={`rounded-xs border px-2 py-0.5 text-2xs transition-colors ${
                    g.id === activeCompareGroup?.id
                      ? "border-accent bg-accent-deep text-accent"
                      : "border-line bg-canvas text-muted hover:text-fg"
                  }`}
                >
                  {g.name} ({g.symbols.length})
                </button>
              ))}
              <div className="inline-flex items-center gap-1">
                <input
                  type="text"
                  value={newGroupName}
                  onChange={(e) => setNewGroupName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void handleCreateGroup();
                    }
                  }}
                  placeholder="新建组名…"
                  className="input input-sm w-24 text-2xs"
                />
                <Button size="sm" disabled={savingGroups || !newGroupName.trim()} onClick={() => void handleCreateGroup()}>
                  <Plus className="h-3 w-3" />
                  建组
                </Button>
                {compareGroups.length > 1 && activeCompareGroup && (
                  <button
                    type="button"
                    onClick={() => void handleDeleteActiveGroup()}
                    className="rounded p-1 text-faint hover:text-danger"
                    title="删除当前联盯组"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>

            <form onSubmit={(e) => void handleAddSymbolToGroup(e)} className="inline-flex items-center gap-1.5">
              <SecuritySearchInput
                controlSize="sm"
                dropdownAlign="right"
                disabled={savingGroups}
                value={addSymInput}
                onChange={(nextSym) => setAddSymInput(nextSym)}
                onResolutionChange={setAddSymRes}
                placeholder="代码 / 名称 / 拼音加入联盯…"
                ariaLabel="跨板块联盯标的搜索"
                className="w-52"
              />
              <Button
                type="submit"
                size="sm"
                variant="primary"
                disabled={savingGroups || !(addSymRes ? addSymRes.canSubmit : Boolean(addSymInput.trim()))}
              >
                + 加入同屏
              </Button>
            </form>
          </div>

          {activeCompareSymbols.length > 0 ? (
            <ErrorBoundary resetKey={`custom-compare-${activeCompareGroup?.id}`}>
              <MultiStockIntradayCompare
                title={`跨板块同屏联盯 · ${activeCompareGroup?.name || "自定义组"} (${activeCompareSymbols.length}只)`}
                meta="自由组合主线总龙、算力/机器人容量锚、证券指数锚同屏实时刷新对比"
                items={customCompareItems}
                indexCurve={customIndexCurve}
                loading={customCompareLoading}
                defaultMode="grid"
                connectGroup="linkage-custom-compare"
                onOpenStock={(sym) => navigate(`/technical/${encodeURIComponent(sym)}`)}
                onRemoveSymbol={(sym) => void handleRemoveSymbolFromGroup(sym)}
              />
            </ErrorBoundary>
          ) : (
            <div className="panel px-4 py-4 text-center text-xs text-faint">
              当前联盯组为空，可在右上角输入代码/名称/拼音搜索加入，或在全站任意标的铃铛菜单点击「+联盯」加入同屏对比
            </div>
          )}
        </section>

        {/* 中段下：嵌入式完整五类角色同屏分时对比与防诱多诊断舱 */}
        <section className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-accent" />
              <h2 className="text-sm font-semibold text-fg-strong">
                核心板块五类角色同屏分时对比 & 防诱多诊断舱
                {selectedConcept ? ` · 【${selectedConcept}】` : ""}
              </h2>
            </div>
            <span className="text-2xs text-faint">
              对比前排情绪龙、百亿中军、20cm 套利、低位补涨与负反馈拖累锚，一眼辨别真进攻 vs 独狼诱多
            </span>
          </div>
          <DataState
            loading={cockpitQuery.isLoading && !cockpitQuery.data}
            error={!cockpitQuery.data ? cockpitQuery.error : null}
            onRetry={() => void cockpitQuery.refetch()}
            skeleton={<SkeletonMetrics cols={5} />}
          >
            {cockpitQuery.data && (
              <div className="relative">
                {cockpitQuery.isPlaceholderData && cockpitQuery.isFetching && (
                  <div className="mb-2 flex items-center gap-2 rounded-xs border border-accent/40 bg-accent-deep/30 px-3 py-1.5 text-2xs text-accent">
                    正在加载【{selectedConcept || focusSymbol}】五类角色分时对比数据，请稍候…
                  </div>
                )}
                <div
                  className={
                    cockpitQuery.isPlaceholderData && cockpitQuery.isFetching
                      ? "pointer-events-none opacity-55 transition-opacity"
                      : "transition-opacity"
                  }
                >
                  <ErrorBoundary resetKey={`cockpit-${selectedConcept}-${focusSymbol}`}>
                    <SectorLinkageCockpit
                      data={cockpitQuery.data}
                      onSelectConcept={(c) => {
                        setSelectedConcept(c);
                        setFocusSymbol("");
                      }}
                      onSelectFocusSymbol={(sym) => setFocusSymbol(sym)}
                    />
                  </ErrorBoundary>
                </div>
              </div>
            )}
          </DataState>
        </section>

        {/* 底部三宫格：负反馈监控墙 + 全网人气飙升榜 + 集合竞价板块开盘定调矩阵 */}
        {renderSectorWatch(state)}
      </>);
}
