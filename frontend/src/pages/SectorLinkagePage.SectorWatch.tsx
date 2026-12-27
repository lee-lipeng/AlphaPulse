import { Activity, AlertTriangle, ShieldAlert } from "lucide-react";
import { Panel, Segmented } from "../components/ui/primitives";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { formatPct, trendClass } from "../lib/format";
import type { useSectorLinkagePageState } from "./SectorLinkagePage.state";

export function renderSectorWatch(state: NonNullable<ReturnType<typeof useSectorLinkagePageState>>) {
  const {
    navigate, openLinkage, hotTab, setHotTab, radar, negWall, activeHotRows, radarCurves,
    radarCurvesLoading,
  } = state;
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      {/* 1) 负反馈监控墙 */}
      <div className="xl:col-span-4">
        <Panel
          title="市场负反馈监控墙"
          meta={negWall?.summary || "监测昨高标核按钮与日内大面扩散"}
          actions={
            negWall && (
              <span
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-2xs font-semibold"
                style={{
                  color:
                    negWall.alert_level === "danger"
                      ? "var(--color-danger)"
                      : negWall.alert_level === "warn"
                        ? "var(--color-warn)"
                        : "var(--color-ok)",
                }}
              >
                {negWall.alert_level === "danger" ? (
                  <ShieldAlert className="h-3.5 w-3.5" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5" />
                )}
                {negWall.alert_level === "danger"
                  ? "退潮预警"
                  : negWall.alert_level === "warn"
                    ? "局部亏钱效应"
                    : "负反馈可控"}
              </span>
            )
          }
        >
          <div className="max-h-[300px] overflow-x-auto overflow-y-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>负反馈锚 / 风险</th>
                  <th>当日分时</th>
                  <th className="text-right">涨跌 / 回撤</th>
                </tr>
              </thead>
              <tbody>
                {(negWall?.items || []).length === 0 ? (
                  <tr>
                    <td colSpan={3} className="py-8 text-center text-xs text-faint">
                      当前暂无显著高标核按钮或放量跌停大面
                    </td>
                  </tr>
                ) : (
                  (negWall?.items || []).map((it) => (
                    <tr
                      key={it.symbol}
                      onClick={() => openLinkage({ symbol: it.symbol, concept: it.theme })}
                      className="cursor-pointer"
                    >
                      <td className="whitespace-nowrap py-1.5">
                        <div className="flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{it.name}</span>
                          <span className="max-w-[76px] truncate text-2xs text-faint">{it.theme}</span>
                        </div>
                        <span
                          className="mt-0.5 inline-block rounded border px-1 py-0 text-2xs leading-tight"
                          style={{
                            borderColor:
                              it.severity >= 3 ? "var(--color-danger)" : "var(--color-warn)",
                            color:
                              it.severity >= 3 ? "var(--color-danger)" : "var(--color-warn)",
                          }}
                        >
                          {it.tag}
                        </span>
                      </td>
                      <td className="py-1" onClick={(e) => e.stopPropagation()}>
                        <IntradaySparkline
                          points={radarCurves[it.symbol]?.points}
                          pctChg={it.pct_chg}
                          width={60}
                          height={24}
                          loading={radarCurvesLoading && !radarCurves[it.symbol]}
                        />
                      </td>
                      <td className="num whitespace-nowrap text-right">
                        <div className={`font-semibold ${trendClass(it.pct_chg)}`}>
                          {formatPct(it.pct_chg)}
                        </div>
                        <div className="text-2xs text-down">撤 {it.drawdown_pct.toFixed(1)}%</div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>

      {/* 2) 全网人气飙升榜 */}
      <div className="xl:col-span-4">
        <Panel
          title="全网人气与排名飙升榜"
          meta="东财股吧人气实时共识 · 点击查同板块联动"
          actions={
            <Segmented<"surges" | "top">
              size="sm"
              ariaLabel="人气榜视角"
              value={hotTab}
              onChange={setHotTab}
              options={[
                { value: "surges", label: "人气飙升" },
                { value: "top", label: "总榜 Top25" },
              ]}
            />
          }
        >
          <div className="max-h-[300px] overflow-x-auto overflow-y-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>人气标的</th>
                  <th>当日分时</th>
                  <th className="text-right">涨幅 / K线</th>
                </tr>
              </thead>
              <tbody>
                {activeHotRows.length === 0 ? (
                  <tr>
                    <td colSpan={3} className="py-8 text-center text-xs text-faint">
                      人气榜接口暂空（网络恢复后自动刷新）
                    </td>
                  </tr>
                ) : (
                  activeHotRows.map((h) => (
                    <tr
                      key={`${hotTab}-${h.symbol}`}
                      onClick={() => openLinkage({ symbol: h.symbol, concept: h.theme })}
                      className="cursor-pointer"
                    >
                      <td className="whitespace-nowrap py-1.5">
                        <div className="flex items-center gap-1">
                          <span className="num text-2xs font-semibold text-accent">#{h.rank}</span>
                          <span className="max-w-[74px] truncate font-medium text-fg-strong">
                            {h.name}
                          </span>
                          {h.rank_change > 0 && (
                            <span className="num text-2xs text-up">↑{h.rank_change}</span>
                          )}
                        </div>
                        <div className="max-w-[130px] truncate text-2xs text-faint">
                          {h.symbol} {h.theme ? `· ${h.theme}` : ""}
                        </div>
                      </td>
                      <td className="py-1" onClick={(e) => e.stopPropagation()}>
                        <IntradaySparkline
                          points={radarCurves[h.symbol]?.points}
                          pctChg={h.pct_chg}
                          width={60}
                          height={24}
                          loading={radarCurvesLoading && !radarCurves[h.symbol]}
                        />
                      </td>
                      <td className="num whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                        <div className={`font-semibold ${trendClass(h.pct_chg)}`}>
                          {formatPct(h.pct_chg)}
                        </div>
                        <button
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(h.symbol)}`)}
                          className="text-2xs text-accent hover:underline"
                        >
                          K线
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>

      {/* 3) 集合竞价板块开盘定调矩阵 */}
      <div className="xl:col-span-4">
        <Panel
          title="集合竞价板块定调矩阵"
          meta="09:25 一字锁死 / 高开家数 / 09:20 撤单诱多 / 核按钮"
          actions={
            <span className="inline-flex items-center gap-1 text-2xs text-faint">
              <Activity className="h-3 w-3" />
              早盘主攻锚
            </span>
          }
        >
          <div className="max-h-[300px] overflow-x-auto overflow-y-auto">
            <table className="dt [&_th]:px-2 [&_td]:px-2">
              <thead>
                <tr>
                  <th>主线板块</th>
                  <th className="text-right">均开%</th>
                  <th className="text-right">锁/高/核</th>
                  <th>开盘定调</th>
                </tr>
              </thead>
              <tbody>
                {(radar?.auction_sector_matrix || []).length === 0 ? (
                  <tr>
                    <td colSpan={4} className="py-8 text-center text-xs text-faint">
                      当日 09:19–09:25 竞价切片落盘后自动聚合展示
                    </td>
                  </tr>
                ) : (
                  (radar?.auction_sector_matrix || []).map((row) => (
                    <tr
                      key={row.theme}
                      onClick={() => openLinkage({ concept: row.theme, symbol: row.leader_symbol })}
                      className="cursor-pointer"
                    >
                      <td className="max-w-[92px] whitespace-nowrap">
                        <div className="truncate font-medium text-fg-strong" title={row.theme}>
                          {row.theme}
                        </div>
                        <div className="truncate text-2xs text-faint" title={`${row.leader_name} (${formatPct(row.leader_open_pct)})`}>
                          {row.leader_name} ({formatPct(row.leader_open_pct)})
                        </div>
                      </td>
                      <td className={`num whitespace-nowrap text-right font-semibold ${trendClass(row.avg_open_pct)}`}>
                        {formatPct(row.avg_open_pct)}
                      </td>
                      <td className="num whitespace-nowrap text-right text-xs">
                        <span className="text-up">{row.limit_lock_count}</span>/
                        <span className="text-accent">{row.high_open_count}</span>/
                        <span className={row.nuke_count > 0 ? "text-down font-semibold" : "text-faint"}>
                          {row.nuke_count}
                        </span>
                      </td>
                      <td className="whitespace-nowrap">
                        <span className="tag px-1.5 text-2xs">{row.stance}</span>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    </div>
  );
}
