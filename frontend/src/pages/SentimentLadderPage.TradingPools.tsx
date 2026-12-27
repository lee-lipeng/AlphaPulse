import { ClipboardPlus } from "lucide-react";
import { MicroBar, Panel, QuickSymActions, Segmented, SortableTh, interactiveRowProps } from "../components/ui/primitives";
import { formatAmount, formatPct, formatPrice, trendClass } from "../lib/format";
import { type PoolTab } from "./SentimentLadderPage.state";
import type { useSentimentLadderPageState } from "./SentimentLadderPage.state";

export function renderTradingPools(state: NonNullable<ReturnType<typeof useSentimentLadderPageState>>) {
  const { navigate, poolTab, setPoolTab, setRedlineSymbol, poolSearch, setPoolSearch, onlyMultiBoard,
    setOnlyMultiBoard, poolPage, setPoolPage, POOL_PAGE_SIZE, handleQuickPlan, data, limitUpSort,
    brokenSort, prevLuSort, limitDownSort, maxSealAmount, s,
  } = state;
  return (<>
          <Panel
            fill
            className="min-h-[380px] @[1020px]/main:col-span-7 @[1020px]/main:max-h-[460px]"
            title="短线生态五池"
            actions={
              <Segmented<PoolTab>
                size="sm"
                ariaLabel="短线股票池切换"
                value={poolTab}
                onChange={(next) => {
                  setPoolTab(next);
                  setPoolPage(1);
                }}
                options={[
                  { value: "limit_up", label: `涨停 (${data?.pools.limit_up.length ?? 0})` },
                  { value: "broken", label: `炸板 (${data?.pools.broken.length ?? 0})` },
                  {
                    value: "prev_limit_up",
                    label: `昨涨停 (${data?.pools.prev_limit_up.length ?? 0})`,
                  },
                  {
                    value: "limit_down",
                    label: `跌停 (${data?.pools.limit_down.length ?? 0})`,
                  },
                  {
                    value: "big_noodle",
                    label: (() => {
                      const shown = data?.pools.big_noodle?.length ?? 0;
                      const total = s?.big_drawdown_count ?? 0;
                      return total > shown
                        ? `大面/核 (Top${shown}/全${total})`
                        : `大面/核 (${shown})`;
                    })(),
                  },
                ]}
              />
            }
          >
            {poolTab === "limit_up" && (() => {
              const kw = poolSearch.trim().toLowerCase();
              const filteredLu = limitUpSort.sortedRows.filter((r) => {
                if (onlyMultiBoard && r.continuous_boards < 2) return false;
                if (
                  kw &&
                  !r.name.toLowerCase().includes(kw) &&
                  !r.symbol.toLowerCase().includes(kw) &&
                  !r.theme.toLowerCase().includes(kw)
                ) {
                  return false;
                }
                return true;
              });
              const totalPages = Math.max(1, Math.ceil(filteredLu.length / POOL_PAGE_SIZE));
              const safePage = Math.min(poolPage, totalPages);
              const pagedLu = filteredLu.slice(
                (safePage - 1) * POOL_PAGE_SIZE,
                safePage * POOL_PAGE_SIZE
              );
              return (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/50 px-3 py-1.5 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        value={poolSearch}
                        onChange={(e) => {
                          setPoolSearch(e.target.value);
                          setPoolPage(1);
                        }}
                        placeholder="筛代码 / 简称 / 题材…"
                        className="input input-sm w-44"
                        aria-label="筛选涨停池标的"
                      />
                      <label className="inline-flex cursor-pointer items-center gap-1 text-muted hover:text-fg-strong">
                        <input
                          type="checkbox"
                          checked={onlyMultiBoard}
                          onChange={(e) => {
                            setOnlyMultiBoard(e.target.checked);
                            setPoolPage(1);
                          }}
                          className="h-3 w-3 accent-accent"
                        />
                        仅看连板 (≥2板)
                      </label>
                    </div>
                    <div className="num flex items-center gap-2 text-2xs text-faint">
                      <span>
                        共 {filteredLu.length} 家 · 第 {safePage}/{totalPages} 页
                      </span>
                      {totalPages > 1 && (
                        <>
                          <button
                            type="button"
                            disabled={safePage <= 1}
                            onClick={() => setPoolPage((p) => Math.max(1, p - 1))}
                            className="btn btn-sm"
                          >
                            上一页
                          </button>
                          <button
                            type="button"
                            disabled={safePage >= totalPages}
                            onClick={() => setPoolPage((p) => Math.min(totalPages, p + 1))}
                            className="btn btn-sm"
                          >
                            下一页
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="overflow-x-auto">
                  <table className="dt [&_th]:px-2 [&_td]:px-2">
                    <thead>
                      <tr>
                        <th>标的 / 题材</th>
                        <SortableTh
                          label="连板"
                          field="boards"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="首封/末封"
                          field="first_seal"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="封单/封成"
                          field="seal_amount"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <SortableTh
                          label="换手/成交"
                          field="turnover"
                          activeKey={limitUpSort.sortKey}
                          direction={limitUpSort.sortDir}
                          onToggle={limitUpSort.toggleSort}
                        />
                        <th className="sticky right-0 z-10 border-l border-line bg-panel text-right">
                          操作
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {pagedLu.map((r) => (
                        <tr
                          key={r.symbol}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                          )}
                          className="group cursor-pointer"
                        >
                          <td className="max-w-[136px] whitespace-nowrap">
                            <div className="relative flex items-center gap-1">
                              <div className="min-w-0">
                                <div className="flex items-center gap-1">
                                  <span className="truncate font-medium text-fg-strong">{r.name}</span>
                                  {r.board_type && (
                                    <span className="tag shrink-0 px-1 py-0 text-2xs">
                                      {r.board_type}
                                    </span>
                                  )}
                                  {r.official_monitor_label && (
                                    <span
                                      className="tag shrink-0 border-danger/60 px-1 py-0 text-2xs text-danger"
                                      title={`交易所官方监控：${r.official_monitor_range || ""}`}
                                    >
                                      {r.official_monitor_label}
                                    </span>
                                  )}
                                </div>
                                <div
                                  className="flex items-center gap-1.5 truncate text-2xs text-faint"
                                  title={`${r.symbol} · ${r.theme}`}
                                >
                                  <span className="num">{r.symbol.slice(0, 6)}</span>
                                  <span className="truncate text-muted">{r.theme}</span>
                                </div>
                              </div>
                              <QuickSymActions
                                symbol={r.symbol}
                                name={r.name}
                                price={r.price}
                                theme={r.theme}
                                overlay
                                compactIconsOnly
                              />
                            </div>
                          </td>
                          <td className="num whitespace-nowrap text-right font-semibold text-accent">
                            <div>{r.continuous_boards}板</div>
                            {r.n_day_m_board && (
                              <div className="text-2xs font-normal text-muted">{r.n_day_m_board}</div>
                            )}
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            <div>{r.first_seal_time.slice(0, 5)}</div>
                            <div className="text-2xs text-faint">
                              末 {r.last_seal_time ? r.last_seal_time.slice(0, 5) : "—"}
                              {r.broken_count > 0 && (
                                <span className="ml-1 text-warn">炸{r.broken_count}</span>
                              )}
                            </div>
                          </td>
                          <td className="num whitespace-nowrap text-right up">
                            <MicroBar value={r.seal_amount} max={maxSealAmount} tone="up">
                              {formatAmount(r.seal_amount)}
                            </MicroBar>
                            {(r.seal_to_amount_pct != null || r.seal_to_circ_pct != null) && (
                              <div className="text-2xs text-faint">
                                成{r.seal_to_amount_pct != null ? `${r.seal_to_amount_pct.toFixed(0)}%` : "—"}
                                /流{r.seal_to_circ_pct != null ? `${r.seal_to_circ_pct.toFixed(1)}%` : "—"}
                              </div>
                            )}
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            <div>
                              <span className="text-fg">{r.turnover_rate.toFixed(1)}%</span>
                              <span className="ml-1 text-faint">{formatAmount(r.amount)}</span>
                            </div>
                            {r.circ_mv_yi != null && r.circ_mv_yi > 0 && (
                              <div className="text-2xs text-faint">流 {r.circ_mv_yi.toFixed(0)}亿</div>
                            )}
                          </td>
                          <td
                            className="sticky right-0 z-10 border-l border-line bg-panel whitespace-nowrap text-right group-hover:bg-raised"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="inline-flex items-center gap-1">
                              {r.continuous_boards >= 2 && (
                                <button
                                  type="button"
                                  onClick={() => setRedlineSymbol(r.symbol)}
                                  className="rounded border border-line px-1 py-0.5 text-2xs text-warn hover:border-warn"
                                  title="压异动 5 日滚动基数沙盘"
                                >
                                  异动
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() =>
                                  void handleQuickPlan(
                                    r.symbol,
                                    r.name,
                                    r.theme,
                                    `${r.continuous_boards}板`
                                  )
                                }
                                className="rounded border border-line p-0.5 text-muted hover:border-accent hover:text-accent"
                                title="一键加入明日作战计划单"
                              >
                                <ClipboardPlus className="h-3 w-3" />
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  </div>
                </>
              );
            })()}

            {poolTab === "broken" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <SortableTh
                      label="现价"
                      field="price"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="现涨幅"
                      field="pct_chg"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="日内最高"
                      field="high_pct"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="回撤幅度"
                      field="pullback"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={brokenSort.sortKey}
                      direction={brokenSort.sortDir}
                      onToggle={brokenSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {brokenSort.sortedRows.map((r) => (
                    <tr
                      key={r.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{r.name}</span>
                          <span className="num text-xs text-faint">{r.symbol}</span>
                          <QuickSymActions symbol={r.symbol} overlay />
                        </div>
                      </td>
                      <td className="max-w-[88px] truncate text-muted" title={r.theme}>
                        {r.theme}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {formatPrice(r.price)}
                      </td>
                      <td className={`num whitespace-nowrap text-right ${trendClass(r.pct_chg)}`}>
                        {formatPct(r.pct_chg)}
                      </td>
                      <td className="num whitespace-nowrap text-right up">
                        {formatPct(r.high_pct)}
                      </td>
                      <td className="num whitespace-nowrap text-right down">
                        {r.pullback_pct > 0.005 ? `-${r.pullback_pct.toFixed(2)}%` : "0.00%"}
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {formatAmount(r.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            {poolTab === "prev_limit_up" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <SortableTh
                      label="竞价开盘溢价"
                      field="open_prem"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                    <SortableTh
                      label="当前涨跌幅"
                      field="current_pct"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={prevLuSort.sortKey}
                      direction={prevLuSort.sortDir}
                      onToggle={prevLuSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {prevLuSort.sortedRows.map((r) => (
                    <tr
                      key={r.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{r.name}</span>
                          {r.prev_boards != null && r.prev_boards >= 1 && (
                            <span className="tag num text-2xs text-accent">昨{r.prev_boards}板</span>
                          )}
                          <span className="num text-xs text-faint">{r.symbol}</span>
                          <QuickSymActions symbol={r.symbol} name={r.name} price={r.price} theme={r.theme} overlay />
                        </div>
                      </td>
                      <td className="max-w-[96px] truncate text-muted" title={r.theme}>
                        {r.theme}
                      </td>
                      <td
                        className={`num whitespace-nowrap text-right ${trendClass(
                          r.open_premium_pct
                        )}`}
                      >
                        {formatPct(r.open_premium_pct)}
                      </td>
                      <td
                        className={`num whitespace-nowrap text-right font-medium ${trendClass(
                          r.current_pct
                        )}`}
                      >
                        {formatPct(r.current_pct)}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {formatPrice(r.price)}
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {formatAmount(r.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            {poolTab === "limit_down" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                    <SortableTh
                      label="涨跌幅"
                      field="pct_chg"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                    <SortableTh
                      label="日内回撤"
                      field="pullback"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                    <SortableTh
                      label="成交额"
                      field="amount"
                      activeKey={limitDownSort.sortKey}
                      direction={limitDownSort.sortDir}
                      onToggle={limitDownSort.toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {limitDownSort.sortedRows.map((r) => (
                    <tr
                      key={r.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{r.name}</span>
                          <span className="num text-xs text-faint">{r.symbol}</span>
                          <QuickSymActions symbol={r.symbol} overlay />
                        </div>
                      </td>
                      <td className="max-w-[96px] truncate text-muted" title={r.theme}>
                        {r.theme}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {formatPrice(r.price)}
                      </td>
                      <td className="num whitespace-nowrap text-right font-medium down">
                        {formatPct(r.pct_chg)}
                      </td>
                      <td className="num whitespace-nowrap text-right down">
                        {r.pullback_pct != null
                          ? r.pullback_pct > 0.005
                            ? `-${r.pullback_pct.toFixed(2)}%`
                            : "0.00%"
                          : "—"}
                        {r.seal_amount != null && r.seal_amount > 0 && (
                          <div className="text-2xs text-warn">封 {formatAmount(r.seal_amount)}</div>
                        )}
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {formatAmount(r.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            {poolTab === "big_noodle" && (
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>题材</th>
                    <th>亏钱标签</th>
                    <th className="text-right">最新价 / 涨幅</th>
                    <th className="text-right">高点回撤</th>
                    <th className="text-right">成交额</th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.pools.big_noodle || []).length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-faint">
                        当前暂无显著大面（≥10%日内回撤）或核按钮标的
                      </td>
                    </tr>
                  ) : (
                    (data?.pools.big_noodle || []).map((r) => (
                      <tr
                        key={r.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(r.symbol)}`)
                        )}
                        className="group cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <div className="relative flex items-center gap-1.5">
                            <span className="font-medium text-fg-strong">{r.name}</span>
                            <span className="num text-xs text-faint">{r.symbol}</span>
                            <QuickSymActions
                              symbol={r.symbol}
                              name={r.name}
                              price={r.price}
                              theme={r.theme}
                              overlay
                            />
                          </div>
                        </td>
                        <td className="max-w-[96px] truncate text-muted" title={r.theme}>
                          {r.theme}
                        </td>
                        <td className="whitespace-nowrap">
                          <span className="tag border-danger/60 text-2xs text-danger">
                            {r.noodle_tag}
                          </span>
                        </td>
                        <td className={`num whitespace-nowrap text-right ${trendClass(r.pct_chg)}`}>
                          {formatPrice(r.price)} ({formatPct(r.pct_chg)})
                        </td>
                        <td className="num whitespace-nowrap text-right font-semibold down">
                          -{r.drawdown_from_high_pct.toFixed(1)}%
                        </td>
                        <td className="num whitespace-nowrap text-right text-muted">
                          {formatAmount(r.amount)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            )}
          </Panel>

          </>);
}
