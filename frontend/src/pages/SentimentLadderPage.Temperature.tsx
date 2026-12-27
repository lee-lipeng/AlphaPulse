import { ChevronDown, ChevronUp, Flame, ShieldAlert } from "lucide-react";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import { MarketDeepInsightCard } from "../components/widgets/MarketDeepInsightCard";
import { Panel, Segmented } from "../components/ui/primitives";
import { formatAmount, formatPct, trendClass } from "../lib/format";
import { LADDER_FOLD_LIMIT, SentimentHistoryChart } from "./SentimentLadderPage.state";
import type { useSentimentLadderPageState } from "./SentimentLadderPage.state";

export function renderTemperature(state: NonNullable<ReturnType<typeof useSentimentLadderPageState>>) {
  const { navigate, openLinkage, setPoolTab, openPeek, ladderView, setLadderView, ladderSort, setLadderSort,
    excludeSt, setRedlineSymbol, expandedLevels, setPoolSearch, setPoolPage, handleQuickPlan,
    data, toggleLevelExpand, s,
  } = state;
  return (<>
        {s && (
          <section className="panel-hero overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line @[620px]/main:grid-cols-4 @[1060px]/main:grid-cols-8">
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">情绪温度 (0-100)</div>
                <div
                  className={`num mt-1 text-lg font-semibold ${
                    s.score >= 55 ? "up" : s.score < 35 ? "down" : "text-accent"
                  }`}
                >
                  {s.score.toFixed(1)}
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">当前情绪阶段</div>
                <div className="mt-1 text-md font-semibold text-fg-strong">{s.stage}</div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">涨停 / 跌停家数</div>
                <div className="num mt-1 text-md font-semibold">
                  <span className="up">{s.limit_up_count}</span>
                  <span className="mx-1 text-faint">/</span>
                  <span className="down">{s.limit_down_count}</span>
                </div>
                {s.limit_down_seal_amount_yi != null && s.limit_down_seal_amount_yi > 0 && (
                  <div className="num mt-0.5 text-2xs text-warn">
                    跌停封单 {s.limit_down_seal_amount_yi.toFixed(1)}亿
                  </div>
                )}
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">最高连板空间</div>
                <div className="num mt-1 text-md font-semibold text-accent">
                  {s.max_continuous_board} 板
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">昨日涨停溢价 / 红盘率</div>
                <div className={`num mt-1 text-md font-semibold ${trendClass(s.prev_zt_premium)}`}>
                  {formatPct(s.prev_zt_premium)}
                  {s.prev_zt_red_ratio != null && (
                    <span className="ml-1 text-2xs font-normal text-muted">
                      ({s.prev_zt_red_ratio.toFixed(0)}%红)
                    </span>
                  )}
                </div>
                {(s.prev_multi_board_premium != null || s.prev_first_board_premium != null) && (
                  <div className="num mt-0.5 text-2xs text-faint">
                    连{s.prev_multi_board_premium != null ? formatPct(s.prev_multi_board_premium) : "—"} / 首
                    {s.prev_first_board_premium != null ? formatPct(s.prev_first_board_premium) : "—"}
                  </div>
                )}
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">连板晋级率</div>
                <div className="num mt-1 text-md font-semibold text-fg-strong">
                  {s.promotion_rate.toFixed(1)}%
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">炸板率 / 赚钱广度</div>
                <div className="num mt-1 text-md font-semibold text-fg">
                  {s.broken_board_rate.toFixed(1)}% · {s.up_ratio.toFixed(0)}%红
                </div>
              </div>
              <div className="bg-panel px-3 py-2.5">
                <div className="text-xs text-faint">大面 / 核按钮 / 天地板</div>
                <div
                  className={`num mt-1 text-md font-semibold ${
                    (s.big_drawdown_count ?? 0) >= 15 || (s.nuclear_drop_count ?? 0) >= 5
                      ? "text-danger"
                      : (s.big_drawdown_count ?? 0) > 5
                        ? "text-warn"
                        : "text-fg-strong"
                  }`}
                >
                  {s.big_drawdown_count ?? 0}
                  <span className="mx-1 text-faint">/</span>
                  <span className={(s.nuclear_drop_count ?? 0) > 0 ? "text-danger" : ""}>
                    {s.nuclear_drop_count ?? 0}核
                  </span>
                  {(s.sky_to_floor_count ?? 0) > 0 && (
                    <span className="ml-1 text-2xs text-danger">·{s.sky_to_floor_count}天地板</span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas px-3.5 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-muted">
                  仓位纪律：<strong className="text-fg-strong">{s.position_advice}</strong>
                </span>
                <span className="text-line-strong">·</span>
                <span className="text-muted">{s.strategy_hint}</span>
                {s.big_drawdown_count != null && s.big_drawdown_count > 0 && (
                  <>
                    <span className="text-line-strong">·</span>
                    <span
                      className={`num font-medium ${
                        s.big_drawdown_count > 5 ? "text-danger" : "text-warn"
                      }`}
                    >
                      亏钱效应大面：{s.big_drawdown_count} 家
                    </span>
                  </>
                )}
              </div>
              {s.has_ladder_gap && (
                <span className="tag border-accent text-accent">
                  梯队断层：{s.gap_levels.join("、")}板缺失
                </span>
              )}
            </div>

            {data?.official_limit_up_stats && (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line bg-canvas/45 px-3.5 py-1.5 text-2xs">
                <span className="font-medium text-accent">同花顺官方涨停晋级统计：</span>
                {data.official_limit_up_stats.seal_rate_pct != null && (
                  <span className="num text-fg">
                    官方封板率 <strong className="text-fg-strong">{data.official_limit_up_stats.seal_rate_pct}%</strong>
                    （封{data.official_limit_up_stats.limit_up_stock_count}/触{data.official_limit_up_stats.touched_limit_up_stock_count}）
                  </span>
                )}
                {(data.official_limit_up_stats.page_boards || [])
                  .filter((pb) => pb.promotion_rate != null)
                  .map((pb) => {
                    const lvlLabel =
                      pb.board_level === "two"
                        ? "2板"
                        : pb.board_level === "three"
                          ? "3板"
                          : pb.board_level === "four"
                            ? "4板"
                            : "5板+";
                    return (
                      <span key={pb.board_level} className="num text-muted">
                        {lvlLabel}晋级{" "}
                        <strong className="text-fg">
                          {(Number(pb.promotion_rate) * 100).toFixed(0)}%
                        </strong>
                        ({pb.stock_count}家)
                      </span>
                    );
                  })}
              </div>
            )}

            {data?.official_abnormal_monitors && data.official_abnormal_monitors.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 border-t border-line px-3.5 py-1.5 text-2xs">
                <span className="font-medium text-danger">交易所官方异动监控名单：</span>
                {data.official_abnormal_monitors.slice(0, 8).map((m, idx) => (
                  <button
                    key={`${m.symbol}-${m.monitor_type}-${m.start_date}-${idx}`}
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(m.symbol)}`)}
                    className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-0.5 ${
                      m.is_severe
                        ? "border-danger/60 bg-canvas text-danger"
                        : "border-warn/60 bg-canvas text-warn"
                    }`}
                    title={`监控区间：${m.start_date} ~ ${m.end_date}`}
                  >
                    <span className="font-medium">{m.name || m.symbol}</span>
                    <span>[{m.monitor_label}]</span>
                  </button>
                ))}
              </div>
            )}

            {data?.regulatory_watch && data.regulatory_watch.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 border-t border-line px-3.5 py-2 text-xs">
                <span className="inline-flex items-center gap-1 font-medium text-warn">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  严重异动监管红线（点击开 5 日滚动压异动沙盘）：
                </span>
                {data.regulatory_watch.slice(0, 6).map((rw) => (
                  <button
                    key={rw.symbol}
                    type="button"
                    onClick={() => setRedlineSymbol(rw.symbol)}
                    className="inline-flex items-center gap-1.5 rounded-xs border border-line-strong bg-canvas px-2 py-0.5 transition-colors hover:border-warn"
                    title={`点击展开未来 5 日滚动压异动沙盘 · 官方基准 ${rw.benchmark} · 30日偏离 ${rw.dev_30d_pct.toFixed(
                      1
                    )}% · 10日触发临界价 ${rw.trigger_price_10d.toFixed(2)}`}
                  >
                    <span className="font-medium text-fg-strong">
                      {rw.name}({rw.continuous_boards}板)
                    </span>
                    <span className="num text-muted">10日偏离 {rw.dev_10d_pct.toFixed(1)}%</span>
                    <span
                      className={`num font-medium ${
                        rw.severity === "red"
                          ? "text-danger"
                          : rw.severity === "yellow"
                            ? "text-warn"
                            : "text-faint"
                      }`}
                    >
                      [{rw.alert_label}·临界{rw.trigger_price_10d.toFixed(2)}]
                    </span>
                  </button>
                ))}
              </div>
            )}
          </section>
        )}

        {/* v5.0 跨日大盘与连板情绪周期深度研判（自动识别指数情绪背离、连板断层与5日真主线） */}
        <ErrorBoundary resetKey="sentiment-deep-insight">
          <MarketDeepInsightCard hideChart />
        </ErrorBoundary>

        {/* ADVICE-03：主线题材生命周期五阶段时钟与高低切导航 */}
        {data?.theme_lifecycles && data.theme_lifecycles.length > 0 && (
          <section className="panel overflow-hidden">
            <div className="panel-head py-1.5">
              <span className="panel-title">主线题材生命周期五阶段时钟</span>
              <span className="panel-meta">
                ①启动试错 → ②发酵主升 → ③高潮拥挤 → ④强分歧检验 → ⑤退潮出清
              </span>
            </div>
            <div className="grid grid-cols-1 gap-px bg-line @[620px]/main:grid-cols-2 @[1020px]/main:grid-cols-4">
              {data.theme_lifecycles.slice(0, 8).map((tl) => {
                const badgeCls =
                  tl.lifecycle_tone === "danger"
                    ? "border-[var(--color-danger)] text-danger"
                    : tl.lifecycle_tone === "warn"
                      ? "border-[var(--color-warn)] text-warn"
                      : tl.lifecycle_tone === "up"
                        ? "border-[var(--color-up)] up"
                        : "border-accent text-accent";
                return (
                  <div key={tl.theme} className="flex flex-col justify-between bg-panel px-3 py-2.5">
                    <div>
                      <div className="flex items-center justify-between gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            setPoolSearch(tl.theme);
                            setPoolTab("limit_up");
                            setPoolPage(1);
                          }}
                          className="truncate text-sm font-semibold text-fg-strong hover:text-accent"
                          title={`点击筛选「${tl.theme}」涨停池`}
                        >
                          {tl.theme}
                        </button>
                        <span className={`tag shrink-0 text-2xs font-medium ${badgeCls}`}>
                          {tl.lifecycle_stage}
                        </span>
                      </div>
                      <div className="num mt-1 flex flex-wrap items-center gap-2 text-2xs text-muted">
                        <span>涨停 {tl.limit_up_count}</span>
                        <span>最高 {tl.max_board}板</span>
                        {tl.broken_count > 0 && (
                          <span className="text-warn">炸 {tl.broken_count}</span>
                        )}
                        <button
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(tl.leader_symbol)}`)}
                          className="text-accent hover:underline"
                        >
                          龙:{tl.leader_name}
                        </button>
                      </div>
                    </div>
                    <div className="mt-1.5 text-2xs leading-snug text-faint">
                      {tl.lifecycle_action}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* v5.0 N天M板 / 断板反包高标生态追踪条 */}
        {(() => {
          const visibleDragons = (data?.rebound_dragons || []).filter(
            (rd) => !excludeSt || !rd.name.toUpperCase().includes("ST")
          );
          if (visibleDragons.length === 0) return null;
          return (
          <section className="panel overflow-hidden">
            <div className="panel-head py-1.5">
              <span className="panel-title inline-flex items-center gap-1.5">
                <Flame className="h-3.5 w-3.5 text-accent" />
                N天M板 / 断板反包高标追踪
              </span>
              <span className="panel-meta">捕捉躲异动断板横盘后二次走强与跨周人气抱团高标</span>
            </div>
            <div className="flex flex-wrap gap-2 p-2.5">
              {visibleDragons.slice(0, 12).map((rd) => (
                <div
                  key={rd.symbol}
                  className="flex items-center gap-2 rounded-sm border border-line-strong bg-canvas px-2.5 py-1.5 text-xs transition-colors hover:border-accent"
                >
                  <button
                    type="button"
                    onClick={() => navigate(`/technical/${encodeURIComponent(rd.symbol)}`)}
                    className="text-left"
                  >
                    <div className="flex items-center gap-1.5">
                      <span className="font-semibold text-fg-strong">{rd.name}</span>
                      <span className="tag border-accent/60 text-2xs font-semibold text-accent">
                        {rd.n_day_m_board}
                      </span>
                      <span className="tag text-2xs">{rd.status}</span>
                    </div>
                    <div className="num mt-0.5 flex items-center gap-2 text-2xs text-faint">
                      <span>{rd.theme}</span>
                      <span className={trendClass(rd.pct_chg)}>{formatPct(rd.pct_chg)}</span>
                      <span>{rd.amount_yi.toFixed(1)}亿</span>
                    </div>
                  </button>
                  <div className="flex flex-col gap-1 border-l border-line pl-1.5">
                    <button
                      type="button"
                      onClick={() => setRedlineSymbol(rd.symbol)}
                      className="rounded px-1 text-2xs text-warn hover:bg-raised"
                      title="测算压异动 5 日滚动基数安全价"
                    >
                      压异动
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleQuickPlan(rd.symbol, rd.name, rd.theme, rd.n_day_m_board)}
                      className="rounded px-1 text-2xs text-accent hover:bg-raised"
                      title="一键加入明日作战计划单"
                    >
                      +计划
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
          );
        })()}

        {/* 上半区：可视化连板天梯 / 题材×高度二维矩阵 + 历史情绪周期走势 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <Panel
            className="xl:col-span-7"
            title={ladderView === "ladder" ? "连板天梯" : "题材 × 连板高度 二维梯队矩阵"}
            meta={
              ladderView === "ladder"
                ? "按连板高度与封单强度分层（首板超12家默认折叠前排）"
                : "纵轴=连板高度/N天M板/首板 · 横轴=当日主线题材，一眼锁定最强身位与补涨断层"
            }
            actions={
              <div className="flex flex-wrap items-center gap-1.5">
                {ladderView === "ladder" && (
                  <Segmented<"seal" | "first_seal" | "theme">
                    size="sm"
                    ariaLabel="连板梯队排序方式"
                    value={ladderSort}
                    onChange={setLadderSort}
                    options={[
                      { value: "seal", label: "按封单" },
                      { value: "first_seal", label: "按首封" },
                      { value: "theme", label: "按题材" },
                    ]}
                  />
                )}
                <Segmented<"ladder" | "matrix">
                  size="sm"
                  ariaLabel="连板梯队视图切换"
                  value={ladderView}
                  onChange={setLadderView}
                  options={[
                    { value: "ladder", label: "连板天梯" },
                    { value: "matrix", label: "题材×高度矩阵" },
                  ]}
                />
              </div>
            }
          >
            {ladderView === "matrix" && data?.theme_height_matrix && data.theme_height_matrix.themes.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th className="w-16">高度</th>
                      {data.theme_height_matrix.themes.map((th) => (
                        <th key={th} className="min-w-[84px] whitespace-normal leading-tight">
                          <button
                            type="button"
                            onClick={() => openLinkage({ concept: th })}
                            className="text-left font-semibold text-fg-strong hover:text-accent hover:underline"
                            title={`查看「${th}」同板块分时联动`}
                          >
                            {th}
                          </button>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {data.theme_height_matrix.rows.map((row) => (
                      <tr key={row.row_key}>
                        <td className="num whitespace-nowrap font-semibold text-accent">
                          {row.label}
                        </td>
                        {data.theme_height_matrix!.themes.map((th) => {
                          const cells = row.cells[th] || [];
                          return (
                            <td key={`${row.row_key}-${th}`} className="align-top py-1.5">
                              {cells.length === 0 ? (
                                <span className="text-2xs text-faint">—</span>
                              ) : (
                                <div className="flex flex-wrap gap-1">
                                  {cells.slice(0, 6).map((c) => (
                                    <button
                                      key={c.symbol}
                                      type="button"
                                      onClick={() =>
                                        openPeek(
                                          c.symbol,
                                          c.name,
                                          cells.map((x) => ({ symbol: x.symbol, name: x.name }))
                                        )
                                      }
                                      className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-left text-2xs transition-colors hover:border-accent"
                                      title={`${c.name} (${c.symbol}) · 首封 ${c.first_seal_time} · 封单 ${formatAmount(c.seal_amount)} ${c.board_type}（点击速览，Enter进K线）`}
                                    >
                                      <span className="font-medium text-fg-strong">{c.name}</span>
                                      {c.n_day_m_board && (
                                        <span className="ml-1 text-2xs text-accent">
                                          {c.n_day_m_board}
                                        </span>
                                      )}
                                      <span className="num ml-1 text-2xs text-faint">
                                        {c.first_seal_time.slice(0, 5)}
                                      </span>
                                    </button>
                                  ))}
                                  {cells.length > 6 && (
                                    <span className="num text-2xs text-faint">
                                      +{cells.length - 6}
                                    </span>
                                  )}
                                </div>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
            <div className="divide-y divide-line">
              {(data?.ladder || []).map((group) => {
                const isExpanded = Boolean(expandedLevels[group.board_level]);
                const themeCounts = new Map<string, number>();
                for (const s of group.stocks) {
                  themeCounts.set(s.theme, (themeCounts.get(s.theme) || 0) + 1);
                }
                const orderedStocks = [...group.stocks].sort((a, b) => {
                  if (ladderSort === "first_seal") {
                    return (a.first_seal_time || "99:99").localeCompare(b.first_seal_time || "99:99");
                  }
                  if (ladderSort === "theme") {
                    const diff = (themeCounts.get(b.theme) || 0) - (themeCounts.get(a.theme) || 0);
                    if (diff !== 0) return diff;
                    const nameDiff = a.theme.localeCompare(b.theme, "zh-CN");
                    if (nameDiff !== 0) return nameDiff;
                    return (a.first_seal_time || "99:99").localeCompare(b.first_seal_time || "99:99");
                  }
                  return (b.seal_amount || 0) - (a.seal_amount || 0);
                });
                const needsFold = orderedStocks.length > LADDER_FOLD_LIMIT;
                const visibleStocks =
                  needsFold && !isExpanded
                    ? orderedStocks.slice(0, LADDER_FOLD_LIMIT)
                    : orderedStocks;

                return (
                  <div key={group.board_level} className="flex items-start gap-3 px-3.5 py-2.5">
                    <div className="w-24 shrink-0 pt-0.5">
                      <div className="num text-base font-semibold text-fg-strong">
                        {group.label}
                      </div>
                      <div className="num mt-0.5 text-xs text-faint">
                        {group.count} 家 · 晋级 {group.promotion_rate}%
                      </div>
                    </div>
                    <div className="flex flex-1 flex-wrap items-center gap-2">
                      {visibleStocks.length === 0 ? (
                        <span className="py-1 text-xs text-faint">— 该层级断层 —</span>
                      ) : (
                        visibleStocks.map((st) => (
                          <button
                            key={st.symbol}
                            type="button"
                            onClick={() =>
                              openPeek(
                                st.symbol,
                                st.name,
                                visibleStocks.map((x) => ({ symbol: x.symbol, name: x.name }))
                              )
                            }
                            title={`${st.name} (${st.symbol}) · 点击速览分时与日K（Enter 进完整K线）`}
                            className="rounded-sm border border-line-strong bg-canvas px-2.5 py-1.5 text-left transition-colors hover:border-line-hover hover:bg-raised"
                          >
                            <div className="flex items-center gap-1.5">
                              <span className="text-sm font-medium text-fg-strong">{st.name}</span>
                              <span className="tag text-2xs">{st.theme}</span>
                              {st.board_type && (
                                <span
                                  className={`tag text-2xs ${
                                    st.board_type === "一字板" || st.board_type === "秒板"
                                      ? "border-accent text-accent"
                                      : st.board_type.startsWith("烂板")
                                        ? "border-[var(--color-warn)] text-warn"
                                        : "text-muted"
                                  }`}
                                >
                                  {st.board_type}
                                </span>
                              )}
                            </div>
                            <div className="num mt-1 flex items-center gap-2 text-2xs text-faint">
                              <span className="up">{formatPct(st.pct_chg)}</span>
                              <span>封 {formatAmount(st.seal_amount)}</span>
                              <span>换 {st.turnover_rate.toFixed(1)}%</span>
                              <span>{st.first_seal_time.slice(0, 5)}</span>
                            </div>
                          </button>
                        ))
                      )}

                      {needsFold && (
                        <button
                          type="button"
                          onClick={() => toggleLevelExpand(group.board_level)}
                          className="btn btn-sm border-dashed text-accent"
                        >
                          {isExpanded ? (
                            <>
                              <ChevronUp className="h-3 w-3" />
                              收起至前排 {LADDER_FOLD_LIMIT} 家
                            </>
                          ) : (
                            <>
                              <ChevronDown className="h-3 w-3" />
                              展开全部 {orderedStocks.length} 家 (+
                              {orderedStocks.length - LADDER_FOLD_LIMIT})
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
            )}
          </Panel>

          <Panel
            className="xl:col-span-5"
            title="情绪周期演进"
            meta="情绪分(左轴) vs 上证涨跌%(右轴)"
            bodyClassName="p-3"
          >
            <SentimentHistoryChart history={data?.history || []} />
          </Panel>
        </div>

        {/* 下半区：涨跌停五池切换表 + 龙虎榜真实披露明细 */}
        </>);
}
