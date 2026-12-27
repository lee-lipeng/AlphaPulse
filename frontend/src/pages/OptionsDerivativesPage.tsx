/**
 * 每日股票期权与机构多空雷达工作台（OptionsDerivativesPage）：
 * - 实时聚合上交所/深交所全部 9 大场内股票期权（ETF 期权）每日 PCR、未平仓量与 QVIX 波动率指数；
 * - 深度展示中金所 7 大股指期货/期权（IF/IH/IC/IM/IO/MO/HO）前 20 机构每日多单、空单、净持仓与日增减变动
 *   （重点追踪中信期货、国泰君安、东证期货、海通期货等头部机构）；
 * - 实时解析新浪 ETF 期权 T 型报价与完整 Greeks/IV，计算 Max Pain 最大痛点、Call/Put 持仓墙、
 *   Net GEX 净 Gamma 敞口、IV 偏度及异动合约，并与东方财富 ETF 期权龙虎榜交叉印证。
 */

import { Database, Flame, RefreshCw, Scale } from "lucide-react";
import { AutoRefreshControl, Button, DataState, PageHeader, Panel, Segmented, SkeletonMetrics } from "../components/ui/primitives";
import { formatPct, trendClass } from "../lib/format";
import { fmtLots, fmtSigned, StrikeWallChart } from "./OptionsDerivativesPage.state";
import { renderDerivativesCharts } from "./OptionsDerivativesPage.DerivativesCharts";
import { useOptionsDerivativesPageState } from "./OptionsDerivativesPage.state";
import { renderOptionChain } from "./OptionsDerivativesPage.OptionChain";

export function OptionsDerivativesPage() {
  const state = useOptionsDerivativesPageState();
  const {
    focusUnderlying, cffexVar, expiryMonth, setExpiryMonth, windowDays, setWindowDays,
    wallMode, setWallMode, chainTab, setChainTab, lhbTypeFilter, setLhbTypeFilter,
    overviewQuery, futuresBasis, syncMutation, data, chain, inst, mkt, filteredLhb, focusStat,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <Scale className="h-4 w-4 text-accent" />
            期权与期指多空数据
          </span>
        }
        meta={
          <span className="inline-flex flex-wrap items-center gap-2">
            <span>
              期权统计日：<strong className="num text-fg">{data?.stats_trade_date || "—"}</strong>
            </span>
            <span>·</span>
            <span>
              中金所持仓日：<strong className="num text-fg">{inst?.trade_date || "—"}</strong>
            </span>
            <span
              className="tag text-2xs text-warn"
              title="交易所期权持仓量(OI)/PCR 与中金所机构龙虎榜为 T-1 盘后结算口径；现价与上方股指期货基差为盘中实时行情"
            >
              持仓/PCR 为 T-1 日频结算 · 现价/基差实时
            </span>
          </span>
        }
      >
        <Segmented
          value={windowDays}
          onChange={setWindowDays}
          options={[
            { value: "15", label: "15日" },
            { value: "30", label: "30日" },
            { value: "60", label: "60日" },
          ]}
        />
        <Button
          size="sm"
          loading={syncMutation.isPending}
          onClick={() => syncMutation.mutate(15)}
          title="同步近 15 个交易日期权统计、中金所机构持仓与期权龙虎榜"
        >
          <Database className="h-3.5 w-3.5" />
          同步回补15日
        </Button>
        <AutoRefreshControl
          page="options"
          updatedAt={overviewQuery.dataUpdatedAt}
          isFetching={overviewQuery.isFetching}
          onRefresh={() => void overviewQuery.refetch()}
        />
      </PageHeader>

      {/* 实时股指期货基差与年化贴水监控带（IF / IH / IC / IM 一站式呈现） */}
      {futuresBasis.length > 0 && (
        <div className="panel flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="font-semibold text-fg-strong">股指期货实时基差</span>
            <span className="tag text-2xs text-accent">盘中实时</span>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {futuresBasis.map((fb) => (
              <div
                key={fb.contract}
                className="num inline-flex items-center gap-1.5 rounded-xs border border-line bg-canvas px-2 py-0.5"
                title={`${fb.name}：期指 ${fb.futures_price} vs 现货 ${fb.spot_price}（${fb.status}）`}
              >
                <span className="font-medium text-fg-strong">{fb.contract}</span>
                <span className="text-muted">{fb.futures_price}</span>
                <span className={trendClass(fb.basis_points)}>
                  {fb.basis_points > 0 ? `+${fb.basis_points}` : fb.basis_points}
                </span>
                <span
                  className={`text-2xs font-medium ${
                    fb.annualized_basis_pct <= -15
                      ? "text-danger"
                      : trendClass(fb.annualized_basis_pct)
                  }`}
                >
                  年化 {fb.annualized_basis_pct > 0 ? "+" : ""}
                  {fb.annualized_basis_pct}%
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 顶部 6 格高密度 KPI 概览条 */}
      {overviewQuery.isLoading && !data ? (
        <SkeletonMetrics cols={6} />
      ) : (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <div className="panel p-3">
            <div className="text-2xs text-faint">9大股票期权日成交</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {fmtLots(mkt?.total_volume)} <span className="text-xs font-normal text-muted">张</span>
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              购 {fmtLots(mkt?.call_volume)} / 沽 {fmtLots(mkt?.put_volume)}
            </div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">全市场未平仓总量 (OI)</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {fmtLots(mkt?.total_oi)} <span className="text-xs font-normal text-muted">张</span>
            </div>
            <div className="mt-0.5 text-2xs text-accent">{mkt?.sentiment_tag || "—"}</div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">全市场持仓 / 成交 PCR</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {mkt?.oi_pcr != null ? `${mkt.oi_pcr.toFixed(1)}%` : "—"}
              <span className="ml-1.5 text-xs font-normal text-muted">
                / {mkt?.volume_pcr != null ? `${mkt.volume_pcr.toFixed(1)}%` : "—"}
              </span>
            </div>
            <div className="mt-0.5 text-2xs text-faint">认沽 / 认购比</div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">
              {chain?.name || focusUnderlying} 最大痛点
            </div>
            <div className="num mt-1 text-lg font-semibold text-warn">
              {chain?.max_pain?.max_pain_price != null
                ? chain.max_pain.max_pain_price.toFixed(3)
                : "—"}
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              偏离 {fmtSigned(chain?.max_pain?.distance_pct, 2, "%")}
              {chain?.days_left != null ? ` · 剩 ${chain.days_left} 天` : ""}
            </div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">焦点 IV / QVIX · Net GEX</div>
            <div className="num mt-1 text-lg font-semibold text-fg-strong">
              {focusStat?.qvix != null
                ? focusStat.qvix.toFixed(1)
                : chain?.atm_iv_pct != null
                  ? `${chain.atm_iv_pct.toFixed(1)}%`
                  : "—"}
              <span
                className={`ml-1.5 text-xs font-medium ${
                  (chain?.net_gex_yi ?? 0) >= 0 ? "text-ok" : "text-danger"
                }`}
              >
                GEX {fmtSigned(chain?.net_gex_yi, 2, "亿")}
              </span>
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              1年分位 {focusStat?.qvix_percentile_1y != null ? `${focusStat.qvix_percentile_1y}%` : "—"} · Skew{" "}
              {fmtSigned(chain?.iv_skew_pct, 1, "%")}
            </div>
          </div>

          <div className="panel p-3">
            <div className="text-2xs text-faint">中金所 {cffexVar} 前20机构净变</div>
            <div
              className={`num mt-1 text-lg font-semibold ${trendClass(
                inst?.summary?.top20_net_chg ?? 0
              )}`}
            >
              {fmtLots(inst?.summary?.top20_net_chg, true)}{" "}
              <span className="text-xs font-normal text-muted">手</span>
            </div>
            <div className="num mt-0.5 text-2xs text-muted">
              中信净变{" "}
              <span className={trendClass(inst?.summary?.citic_net_chg ?? 0)}>
                {fmtLots(inst?.summary?.citic_net_chg, true)}
              </span>
            </div>
          </div>
        </div>
      )}

      <DataState
        loading={overviewQuery.isLoading && !data}
        error={overviewQuery.error}
        onRetry={() => void overviewQuery.refetch()}
        empty={!data}
      >{renderDerivativesCharts(state)}<Panel
          title={
            <span className="inline-flex items-center gap-2">
              <Flame className="h-3.5 w-3.5 text-accent" />
              <span>
                {chain?.name || focusUnderlying}（{focusUnderlying}）期权链深度剖析
              </span>
              {chain?.spot_price ? (
                <span className="num text-xs font-normal text-muted">
                  标的现价 <strong className="text-fg-strong">{chain.spot_price.toFixed(3)}</strong>{" "}
                  <span className={trendClass(chain.spot_pct_chg)}>
                    ({formatPct(chain.spot_pct_chg)})
                  </span>
                </span>
              ) : null}
            </span>
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              {/* 到期月切换 */}
              {(chain?.expiry_months ?? []).length > 0 && (
                <div className="flex items-center gap-1">
                  {(chain?.expiry_months ?? []).map((m) => {
                    const active = (expiryMonth || chain?.selected_expiry_month) === m;
                    return (
                      <button
                        key={m}
                        type="button"
                        onClick={() => setExpiryMonth(m)}
                        className={`num rounded-sm border px-2 py-0.5 text-2xs transition-colors ${
                          active
                            ? "border-accent bg-accent/15 font-semibold text-accent"
                            : "border-line bg-canvas text-muted hover:text-fg-strong"
                        }`}
                      >
                        {m}
                      </button>
                    );
                  })}
                </div>
              )}
              <Segmented
                value={wallMode}
                onChange={setWallMode}
                options={[
                  { value: "oi_wall", label: "Call/Put 持仓墙" },
                  { value: "gex", label: "Net GEX 敞口" },
                  { value: "max_pain", label: "Max Pain 曲线" },
                ]}
              />
            </div>
          }
        >
          {/* 关键衍生壁垒摘要带 */}
          <div className="grid grid-cols-1 gap-2 border-b border-line bg-canvas/50 px-3 py-2 text-xs md:grid-cols-4">
            <div>
              <span className="text-faint">认购阻力墙（Call OI Top2）：</span>
              <span className="num font-medium text-up">
                {(chain?.call_walls ?? [])
                  .slice(0, 2)
                  .map((w) => `${w.strike.toFixed(3)} (${fmtLots(w.oi)})`)
                  .join(" / ") || "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">认沽支撑墙（Put OI Top2）：</span>
              <span className="num font-medium text-down">
                {(chain?.put_walls ?? [])
                  .slice(0, 2)
                  .map((w) => `${w.strike.toFixed(3)} (${fmtLots(w.oi)})`)
                  .join(" / ") || "—"}
              </span>
            </div>
            <div>
              <span className="text-faint">平值 IV / 虚值 Skew：</span>
              <span className="num font-medium text-fg-strong">
                {chain?.atm_iv_pct != null ? `${chain.atm_iv_pct.toFixed(1)}%` : "—"} /{" "}
                {fmtSigned(chain?.iv_skew_pct, 2, "%")}
              </span>
            </div>
            <div className="truncate" title={chain?.gex_note}>
              <span className="text-faint">Gamma 环境：</span>
              <span
                className={
                  (chain?.net_gex_yi ?? 0) >= 0.5
                    ? "text-ok"
                    : (chain?.net_gex_yi ?? 0) <= -0.5
                      ? "text-danger"
                      : "text-fg"
                }
              >
                {chain?.gex_regime || "—"}
              </span>
            </div>
          </div>

          <div className="p-2">
            <StrikeWallChart chain={chain} mode={wallMode} />
          </div>

          {/* 下半区切换：完整 T 型报价 / 异动合约雷达 / ETF 期权机构龙虎榜 */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-y border-line px-3 py-2">
            <Segmented
              value={chainTab}
              onChange={setChainTab}
              options={[
                { value: "t_chain", label: `T型报价链 (${chain?.t_chain?.length ?? 0}档)` },
                {
                  value: "unusual",
                  label: `异动合约雷达 (${chain?.unusual_contracts?.length ?? 0})`,
                },
                {
                  value: "lhb",
                  label: `ETF期权机构龙虎榜 (${
                    data?.option_lhb?.underlying && data.option_lhb.underlying !== focusUnderlying
                      ? `参考: ${data.option_lhb.underlying_name}`
                      : data?.option_lhb?.underlying_name || ""
                  })`,
                },
              ]}
            />
            {chainTab === "lhb" && (
              <Segmented
                value={lhbTypeFilter}
                onChange={setLhbTypeFilter}
                options={[
                  { value: "ALL", label: "全部" },
                  { value: "认购持仓量", label: "认购持仓" },
                  { value: "认沽持仓量", label: "认沽持仓" },
                  { value: "认购交易量", label: "认购成交" },
                  { value: "认沽交易量", label: "认沽成交" },
                ]}
              />
            )}
          </div>

          {renderOptionChain(state)}

          {chainTab === "unusual" && (
            <div className="overflow-x-auto">
              <table className="dt w-full text-xs">
                <thead>
                  <tr>
                    <th className="text-left">合约简称</th>
                    <th className="text-center">方向</th>
                    <th className="text-right">行权价</th>
                    <th className="text-right">虚实值偏离</th>
                    <th className="text-right">最新价 / 涨跌</th>
                    <th className="text-right">日成交</th>
                    <th className="text-right">持仓OI</th>
                    <th className="text-right">量仓比</th>
                    <th className="text-right">IV</th>
                    <th className="text-left">异动标签</th>
                  </tr>
                </thead>
                <tbody>
                  {(chain?.unusual_contracts ?? []).map((u) => (
                    <tr key={u.code}>
                      <td className="font-medium text-fg-strong">{u.name}</td>
                      <td className="text-center">
                        <span
                          className={`rounded-xs px-1.5 py-0.5 text-2xs font-medium ${
                            u.side === "call"
                              ? "bg-up/15 text-up"
                              : "bg-down/15 text-down"
                          }`}
                        >
                          {u.side === "call" ? "认购" : "认沽"}
                        </span>
                      </td>
                      <td className="num text-right">{u.strike.toFixed(3)}</td>
                      <td className="num text-right text-muted">
                        {fmtSigned(u.moneyness_pct, 1, "%")}
                      </td>
                      <td className="num text-right">
                        <span>{u.price.toFixed(4)}</span>
                        <span className={`ml-1 text-2xs ${trendClass(u.pct_chg)}`}>
                          {formatPct(u.pct_chg)}
                        </span>
                      </td>
                      <td className="num text-right font-medium">{fmtLots(u.volume)}</td>
                      <td className="num text-right text-muted">{fmtLots(u.oi)}</td>
                      <td className="num text-right font-semibold text-accent">
                        {u.vol_oi_ratio.toFixed(2)}x
                      </td>
                      <td className="num text-right text-muted">
                        {u.iv_pct != null ? `${u.iv_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td className="text-warn">{u.tag}</td>
                    </tr>
                  ))}
                  {(chain?.unusual_contracts ?? []).length === 0 && (
                    <tr>
                      <td colSpan={10} className="py-6 text-center text-faint">
                        当前到期月暂无达到高活跃阈值的异动期权合约
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}

          {chainTab === "lhb" && (
            <div className="overflow-x-auto">
              <div className="flex items-center justify-between bg-canvas/40 px-3 py-1.5 text-2xs text-faint">
                <span>
                  标的：{data?.option_lhb?.underlying_name}（{data?.option_lhb?.underlying}）
                </span>
                <span>披露交易日：{data?.option_lhb?.trade_date || "—"}</span>
              </div>
              <table className="data-table w-full text-xs">
                <thead>
                  <tr>
                    <th className="text-left">榜单类型</th>
                    <th className="text-center">名次</th>
                    <th className="text-left">期权经营机构</th>
                    <th className="text-right">成交/持仓量</th>
                    <th className="text-right">日增减</th>
                    <th className="text-right">净量</th>
                    <th className="text-right">占总市场比</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredLhb.map((r, idx) => (
                    <tr key={`${r.trade_type}-${r.broker}-${idx}`}>
                      <td>
                        <span
                          className={
                            r.trade_type.includes("认购") ? "text-up" : "text-down"
                          }
                        >
                          {r.trade_type}
                        </span>
                      </td>
                      <td className="num text-center text-faint">
                        {r.rank > 0 ? `#${r.rank}` : "合计"}
                      </td>
                      <td className="font-medium text-fg-strong">{r.broker}</td>
                      <td className="num text-right">{fmtLots(r.qty)}</td>
                      <td className={`num text-right ${trendClass(r.qty_change)}`}>
                        {fmtLots(r.qty_change, true)}
                      </td>
                      <td className={`num text-right font-medium ${trendClass(r.net_qty)}`}>
                        {fmtLots(r.net_qty, true)}
                      </td>
                      <td className="num text-right text-muted">
                        {(r.ratio * 100).toFixed(2)}%
                      </td>
                    </tr>
                  ))}
                  {filteredLhb.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-6 text-center text-faint">
                        暂无该标的期权龙虎榜记录，可点击右上角「同步回补15日」拉取
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      </DataState>

      {/* 底部快速刷新状态提示 */}
      {overviewQuery.isFetching && data && (
        <div className="flex items-center justify-end gap-1.5 text-2xs text-faint">
          <RefreshCw className="h-3 w-3 animate-spin" />
          正在更新期权与机构多空数据...
        </div>
      )}
    </div>
  );
}
