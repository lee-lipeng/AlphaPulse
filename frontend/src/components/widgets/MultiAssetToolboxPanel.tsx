/**
 * 全天候多资产插件工具箱面板（MultiAssetToolboxPanel）：
 * 直接通过统一开放工具网关 `/api/v1/extensions/{name}/read` 驱动两个官方插件：
 * 1. `get_etf_momentum_rotation` —— 全天候 ETF 动量轮动（对数斜率×R² + RSRS 择时 + 跨境溢价风险）
 * 2. `get_convertible_bond_radar` —— 可转债双低排行 / 强赎红灯 / 下修博弈 / 高弹性 T+0 联动
 */

import { Layers, RefreshCw, Search, ShieldAlert, Star } from "lucide-react";
import {
  Button,
  DataState,
  Input,
  Panel,
  QuickSymActions,
  Segmented,
  Select,
  SkeletonTable,
  interactiveRowProps,
} from "../ui/primitives";
import { useMultiAssetToolboxPanelState } from "./MultiAssetToolboxPanel.state";
import { renderEtfRotation } from "./MultiAssetToolboxPanel.EtfRotation";

export function MultiAssetToolboxPanel() {
  const state = useMultiAssetToolboxPanelState();
  const {
    navigate, subTool, setSubTool, lookback, setLookback, cbTab, setCbTab, maxDl, setMaxDl,
    cbKeyword, setCbKeyword, cbSort, setCbSort, addingSym, handleQuickAddWatchlist, etfQuery,
    cbQuery, cbData, activeCbRows,
  } = state;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented
          ariaLabel="全天候品种工具切换"
          value={subTool}
          onChange={setSubTool}
          options={[
            { value: "etf", label: "全天候 ETF 动量轮动（插件）" },
            { value: "cb", label: "可转债双低 / 强赎 / 下修雷达（插件）" },
          ]}
        />
        <div className="flex flex-wrap items-center gap-2">
          {subTool === "etf" ? (
            <>
              <Segmented
                size="sm"
                ariaLabel="动量回归窗口"
                value={lookback}
                onChange={setLookback}
                options={[
                  { value: "20", label: "20日动量" },
                  { value: "25", label: "25日经典" },
                  { value: "40", label: "40日波段" },
                ]}
              />
              <Button size="sm" onClick={() => void etfQuery.refetch()} loading={etfQuery.isFetching}>
                {!etfQuery.isFetching && <RefreshCw className="h-3 w-3" />}
                刷新轮动
              </Button>
            </>
          ) : (
            <>
              <Segmented
                size="sm"
                ariaLabel="双低阈值上限"
                value={maxDl}
                onChange={setMaxDl}
                options={[
                  { value: "125", label: "双低≤125" },
                  { value: "135", label: "双低≤135" },
                  { value: "150", label: "双低≤150" },
                ]}
              />
              <Button size="sm" onClick={() => void cbQuery.refetch()} loading={cbQuery.isFetching}>
                {!cbQuery.isFetching && <RefreshCw className="h-3 w-3" />}
                刷新转债
              </Button>
            </>
          )}
        </div>
      </div>

      {renderEtfRotation(state)}

      {subTool === "cb" && (
        <DataState
          loading={cbQuery.isLoading && !cbData}
          error={!cbData ? cbQuery.error : null}
          onRetry={() => void cbQuery.refetch()}
          skeleton={<SkeletonTable rows={8} cols={8} />}
        >
          {cbData && (
            <div className="space-y-3">
              {!cbData.available ? (
                <div className="panel p-4 text-xs text-muted">
                  当前东财可转债公共接口暂未返回数据（状态：{cbData.source_status || "unavailable"}
                  ），系统严格遵循 Zero-Fake 原则不生成假数据，请检查网络后点击右上角「刷新转债」。
                </div>
              ) : (
                <>
                  <section className="panel overflow-hidden">
                    <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-5">
                      <div className="bg-panel px-3 py-2.5">
                        <div className="text-2xs text-faint">存续可转债总数</div>
                        <div className="num mt-0.5 text-md font-semibold text-fg-strong">
                          {cbData.total_bonds} 只
                        </div>
                      </div>
                      <div className="bg-panel px-3 py-2.5">
                        <div className="text-2xs text-faint">全市场价格中位数</div>
                        <div className="num mt-0.5 text-md font-semibold text-fg-strong">
                          {cbData.median_price != null ? `${cbData.median_price.toFixed(2)} 元` : "—"}
                        </div>
                      </div>
                      <div className="bg-panel px-3 py-2.5">
                        <div className="text-2xs text-faint">转股溢价率中位数</div>
                        <div className="num mt-0.5 text-md font-semibold text-accent">
                          {cbData.median_premium_pct != null
                            ? `${cbData.median_premium_pct.toFixed(1)}%`
                            : "—"}
                        </div>
                      </div>
                      <div className="bg-panel px-3 py-2.5">
                        <div className="text-2xs text-faint">双低值中位数</div>
                        <div className="num mt-0.5 text-md font-semibold text-fg-strong">
                          {cbData.median_double_low != null
                            ? cbData.median_double_low.toFixed(1)
                            : "—"}
                        </div>
                      </div>
                      <div className="bg-panel px-3 py-2.5">
                        <div className="text-2xs text-faint">强赎触发/红灯数</div>
                        <div className="num mt-0.5 text-md font-semibold text-danger">
                          {cbData.redeem_alerts.length} 只
                        </div>
                      </div>
                    </div>
                  </section>

                  <Panel
                    title={
                      <span className="inline-flex items-center gap-1.5">
                        <Layers className="h-3.5 w-3.5 text-accent" />
                        可转债四维策略雷达（插件 `get_convertible_bond_radar`）
                      </span>
                    }
                    actions={
                      <div className="flex flex-wrap items-center gap-2">
                        <div className="relative flex items-center">
                          <Search className="pointer-events-none absolute left-2 h-3 w-3 text-faint" />
                          <Input
                            controlSize="sm"
                            value={cbKeyword}
                            onChange={(e) => setCbKeyword(e.target.value)}
                            placeholder="筛选转债/正股…"
                            className="w-36 pl-6"
                          />
                        </div>
                        <Select
                          controlSize="sm"
                          value={cbSort}
                          onChange={(e) =>
                            setCbSort(
                              e.target.value as "default" | "double_low" | "price" | "premium" | "scale"
                            )
                          }
                        >
                          <option value="default">策略默认序</option>
                          <option value="double_low">按双低升序</option>
                          <option value="price">按现价升序</option>
                          <option value="premium">按溢价率升序</option>
                          <option value="scale">按规模升序(小盘)</option>
                        </Select>
                        <Segmented
                          size="sm"
                          ariaLabel="可转债策略雷达榜单"
                          value={cbTab}
                          onChange={setCbTab}
                          options={[
                            { value: "double_low", label: `双低 (${cbData.double_low_top.length})` },
                            { value: "redeem", label: `强赎 (${cbData.redeem_alerts.length})` },
                            {
                              value: "downward",
                              label: `下修 (${cbData.downward_revision_watch.length})`,
                            },
                            { value: "t0", label: `T+0 (${cbData.high_beta_t0.length})` },
                          ]}
                        />
                      </div>
                    }
                  >
                    <div className="overflow-x-auto">
                      <table className="dt">
                        <thead>
                          <tr>
                            <th>转债名称 / 代码</th>
                            <th className="text-right">现价</th>
                            <th className="text-right">转股价值</th>
                            <th className="text-right">转股溢价率</th>
                            <th className="text-right">双低值</th>
                            <th>正股联动</th>
                            <th className="text-right">规模 / 评级</th>
                            <th>风险与条款提示</th>
                            <th className="text-right">自选</th>
                          </tr>
                        </thead>
                        <tbody>
                          {activeCbRows.length === 0 ? (
                            <tr>
                              <td colSpan={9} className="py-6 text-center text-xs text-faint">
                                当前筛选条件下暂无符合特征的可转债
                              </td>
                            </tr>
                          ) : (
                            activeCbRows.map((b) => (
                              <tr
                                key={b.symbol}
                                {...interactiveRowProps(() => {
                                  if (b.stock_symbol) {
                                    navigate(`/technical/${encodeURIComponent(b.stock_symbol)}`);
                                  }
                                })}
                                className="group cursor-pointer"
                              >
                                <td className="whitespace-nowrap">
                                  <div className="font-medium text-fg-strong">{b.name}</div>
                                  <div className="num text-2xs text-faint">{b.symbol}</div>
                                </td>
                                <td className="num text-right font-semibold text-fg-strong">
                                  {b.price.toFixed(2)}
                                </td>
                                <td className="num text-right text-muted">
                                  {b.convert_value != null ? b.convert_value.toFixed(2) : "—"}
                                </td>
                                <td
                                  className={`num text-right ${
                                    b.premium_rate_pct <= 15
                                      ? "text-ok"
                                      : b.premium_rate_pct >= 50
                                        ? "text-warn"
                                        : "text-fg"
                                  }`}
                                >
                                  {b.premium_rate_pct.toFixed(2)}%
                                </td>
                                <td className="num text-right font-semibold text-accent">
                                  {b.double_low.toFixed(1)}
                                </td>
                                <td className="whitespace-nowrap">
                                  <div className="relative flex items-center gap-1.5">
                                    <div>
                                      <span className="text-fg-strong">{b.stock_name || "—"}</span>
                                      {b.stock_symbol && (
                                        <span className="num ml-1 text-2xs text-faint">
                                          {b.stock_symbol}
                                        </span>
                                      )}
                                    </div>
                                    {b.stock_symbol && (
                                      <QuickSymActions symbol={b.stock_symbol} overlay />
                                    )}
                                  </div>
                                </td>
                                <td className="num whitespace-nowrap text-right text-2xs text-muted">
                                  {b.remain_scale_yi != null ? `${b.remain_scale_yi.toFixed(1)}亿` : "—"} ·{" "}
                                  {b.rating}
                                </td>
                                <td className="max-w-[220px] truncate text-2xs">
                                  {b.redeem_risk_level === "red" ? (
                                    <span className="inline-flex items-center gap-1 font-medium text-danger">
                                      <ShieldAlert className="h-3 w-3 shrink-0" />
                                      {b.redeem_reason}
                                    </span>
                                  ) : b.redeem_risk_level === "warn" ? (
                                    <span className="text-warn">{b.redeem_reason}</span>
                                  ) : (
                                    <span className="text-faint">到期 {b.expire_date || "—"}</span>
                                  )}
                                </td>
                                <td className="text-right">
                                  <button
                                    type="button"
                                    disabled={addingSym === b.symbol}
                                    onClick={(e) =>
                                      void handleQuickAddWatchlist(e, b.symbol, b.name, "可转债")
                                    }
                                    className="rounded p-1 text-faint transition-colors hover:bg-raised hover:text-accent"
                                    title={`将 ${b.name} 加入自选分组「可转债」`}
                                    aria-label={`将 ${b.name} 加入自选`}
                                  >
                                    <Star className="h-3.5 w-3.5" />
                                  </button>
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </Panel>
                </>
              )}
            </div>
          )}
        </DataState>
      )}
    </div>
  );
}
