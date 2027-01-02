import { Activity, BarChart3, Scale, TrendingUp } from "lucide-react";
import { Panel, Segmented, SortableTh, interactiveRowProps } from "../components/ui/primitives";
import { formatPct, trendClass } from "../lib/format";
import { fmtLots, OptionPcrQvixChart, CffexInstHistoryChart } from "./OptionsDerivativesPage.state";
import type { useOptionsDerivativesPageState } from "./OptionsDerivativesPage.state";

export function renderDerivativesCharts(state: NonNullable<ReturnType<typeof useOptionsDerivativesPageState>>) {
  const { navigate, focusUnderlying, cffexVar, setCffexVar, windowDays, focusBroker, setFocusBroker,
    instCurveMode, setInstCurveMode, data, inst, etfSort, brokerSort, handleSelectEtf,
    focusDisplayName,
  } = state;
  return (<>
        {/* 主区第一行：左 9 大股票期权每日统计 + PCR/QVIX 曲线；右 中金所机构每日多空单雷达 */}
        <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
          {/* 左侧：9 大场内股票期权每日统计与 PCR/QVIX 趋势 */}
          <div className="space-y-4 @[1200px]/main:col-span-6">
            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <BarChart3 className="h-3.5 w-3.5 text-accent" />
                  9 大场内股票期权每日统计
                </span>
              }
              meta={data?.stats_trade_date || "最新"}
            >
              <div className="overflow-x-auto">
                <table className="dt w-full text-[11px]">
                  <thead>
                    <tr>
                      <th className="whitespace-nowrap px-1.5 text-left">标的 / 风格</th>
                      <SortableTh
                        label="现价"
                        field="spot_pct_chg"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="成交"
                        field="total_volume"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="未平仓"
                        field="total_oi"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="成PCR"
                        field="volume_pcr"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="持PCR"
                        field="oi_pcr"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                      <SortableTh
                        label="QVIX"
                        field="qvix"
                        activeKey={etfSort.sortKey}
                        direction={etfSort.sortDir}
                        onToggle={etfSort.toggleSort}
                        align="right"
                        className="whitespace-nowrap px-1.5"
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {etfSort.sortedRows.map((item) => {
                      const active = item.underlying === focusUnderlying;
                      return (
                        <tr
                          key={item.underlying}
                          {...interactiveRowProps(() => handleSelectEtf(item))}
                          className={active ? "bg-accent/10" : undefined}
                        >
                          <td className="px-1.5">
                            <div className="flex items-center gap-1 whitespace-nowrap">
                              <span className="font-medium text-fg-strong">{item.name}</span>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  navigate(`/technical/${encodeURIComponent(item.underlying)}`);
                                }}
                                className="num text-2xs text-faint hover:text-accent"
                                title="跳转到该 ETF 的 K 线与技术分析页"
                              >
                                {item.underlying.split(".")[0]}
                              </button>
                            </div>
                            <div className="whitespace-nowrap text-2xs text-faint">
                              {item.style} · {item.cffex_futures}/{item.cffex_option} ·{" "}
                              {item.trade_date.slice(5)}
                            </div>
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            <div>{item.spot_price != null ? item.spot_price.toFixed(3) : "—"}</div>
                            <div className={`text-2xs ${trendClass(item.spot_pct_chg ?? 0)}`}>
                              {item.spot_pct_chg != null ? formatPct(item.spot_pct_chg) : "—"}
                            </div>
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            {fmtLots(item.total_volume)}
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right font-medium text-fg-strong">
                            {fmtLots(item.total_oi)}
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            {item.volume_pcr.toFixed(1)}%
                          </td>
                          <td
                            className={`num whitespace-nowrap px-1.5 text-right font-medium ${
                              item.oi_pcr >= 90
                                ? "text-ok"
                                : item.oi_pcr <= 55
                                  ? "text-warn"
                                  : "text-fg"
                            }`}
                          >
                            {item.oi_pcr.toFixed(1)}%
                          </td>
                          <td className="num whitespace-nowrap px-1.5 text-right">
                            <div>{item.qvix != null ? item.qvix.toFixed(1) : "—"}</div>
                            {item.qvix_percentile_1y != null && (
                              <div className="text-2xs text-faint">
                                {Math.round(item.qvix_percentile_1y)}%位
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                    {etfSort.sortedRows.length === 0 && (
                      <tr>
                        <td colSpan={7} className="py-6 text-center text-faint">
                          暂无交易所每日统计，点击右上角「同步回补15日」立即拉取
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Panel>

            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <TrendingUp className="h-3.5 w-3.5 text-accent" />
                  {focusDisplayName} · PCR 与 QVIX 波动率趋势
                </span>
              }
              meta={`近 ${windowDays} 交易日`}
            >
              <div className="p-2">
                <OptionPcrQvixChart
                  pcrHistory={data?.focus_pcr_history ?? []}
                  qvixHistory={data?.focus_qvix_history ?? []}
                  title={focusDisplayName}
                />
              </div>
            </Panel>
          </div>

          {/* 右侧：中金所每日机构多空单雷达（IF/IH/IC/IM + IO/MO/HO） */}
          <div className="@container space-y-4 @[1200px]/main:col-span-6">
            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <Activity className="h-3.5 w-3.5 text-accent" />
                  中金所每日机构多空持仓龙虎榜（全合约合并）
                </span>
              }
              meta={
                <span className="inline-flex items-center gap-2">
                  <span>{inst?.product_meta?.name || cffexVar}</span>
                  <span className="text-accent">{inst?.summary?.signal_label || ""}</span>
                </span>
              }
            >
              {/* 品种切换栏 */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
                <div className="flex flex-wrap gap-1">
                  {(data?.catalog?.cffex_products ?? []).map((p) => {
                    const active = p.product === cffexVar;
                    return (
                      <button
                        key={p.product}
                        type="button"
                        onClick={() => setCffexVar(p.product)}
                        className={`rounded-sm border px-2 py-0.5 text-xs transition-colors ${
                          active
                            ? "border-accent bg-accent/15 font-semibold text-accent"
                            : "border-line bg-canvas text-muted hover:text-fg-strong"
                        }`}
                      >
                        {p.product}
                        <span className="ml-1 text-2xs opacity-75">
                          {p.kind === "option" ? "期权" : "期指"}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <span className="num text-2xs text-faint">
                  多空比 {inst?.summary?.long_short_ratio?.toFixed(3) ?? "—"} · 前20净单{" "}
                  <strong className={trendClass(inst?.summary?.top20_net_oi ?? 0)}>
                    {fmtLots(inst?.summary?.top20_net_oi, true)}
                  </strong>
                </span>
              </div>

              {/* 头部重点机构多空速览条（点击切换下方历史追踪席位） */}
              {(inst?.key_brokers ?? []).length > 0 && (
                <div className="grid grid-cols-2 gap-1.5 border-b border-line bg-canvas/50 px-3 py-2 @[560px]:grid-cols-5">
                  {(inst?.key_brokers ?? []).slice(0, 5).map((b) => {
                    const selected = b.broker === focusBroker;
                    return (
                      <button
                        key={b.broker}
                        type="button"
                        onClick={() => {
                          setFocusBroker(b.broker);
                          setInstCurveMode("broker");
                        }}
                        className={`rounded-sm border px-2 py-1 text-left transition-colors ${
                          selected
                            ? "border-accent bg-accent/10"
                            : "border-line bg-panel hover:border-line-strong"
                        }`}
                      >
                        <div className="truncate text-2xs font-medium text-fg-strong">
                          {b.broker}
                        </div>
                        <div className={`num text-xs font-semibold ${trendClass(b.net_chg)}`}>
                          日变 {fmtLots(b.net_chg, true)}
                        </div>
                        <div className="num text-2xs text-faint">
                          净 {fmtLots(b.net_oi, true)}
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}

              {/* 前 20 机构详细多单/空单/增减排序表 */}
              <div className="max-h-[296px] overflow-auto">
                <table className="dt w-full text-xs">
                  <thead className="sticky top-0 z-10 bg-panel">
                    <tr>
                      <th className="text-left">机构会员</th>
                      <SortableTh
                        label="多单"
                        field="long_oi"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="多单增减"
                        field="long_chg"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="空单"
                        field="short_oi"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="空单增减"
                        field="short_chg"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="净持仓"
                        field="net_oi"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                      <SortableTh
                        label="当日净变"
                        field="net_chg"
                        activeKey={brokerSort.sortKey}
                        direction={brokerSort.sortDir}
                        onToggle={brokerSort.toggleSort}
                        align="right"
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {brokerSort.sortedRows
                      .filter(
                        (b) =>
                          b.long_oi > 0 ||
                          b.short_oi > 0 ||
                          b.long_chg !== 0 ||
                          b.short_chg !== 0
                      )
                      .slice(0, 22)
                      .map((b) => {
                      const isKey = b.broker === focusBroker;
                      return (
                        <tr
                          key={b.broker}
                          {...interactiveRowProps(() => {
                            setFocusBroker(b.broker);
                            setInstCurveMode("broker");
                          })}
                          className={isKey ? "bg-accent/10" : undefined}
                        >
                          <td className="font-medium text-fg-strong">{b.broker}</td>
                          <td className="num text-right text-up">{fmtLots(b.long_oi)}</td>
                          <td className={`num text-right ${trendClass(b.long_chg)}`}>
                            {fmtLots(b.long_chg, true)}
                          </td>
                          <td className="num text-right text-down">{fmtLots(b.short_oi)}</td>
                          <td className={`num text-right ${trendClass(-b.short_chg)}`}>
                            {fmtLots(b.short_chg, true)}
                          </td>
                          <td className={`num text-right font-medium ${trendClass(b.net_oi)}`}>
                            {fmtLots(b.net_oi, true)}
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(b.net_chg)}`}>
                            {fmtLots(b.net_chg, true)}
                          </td>
                        </tr>
                      );
                    })}
                    {brokerSort.sortedRows.length === 0 && (
                      <tr>
                        <td colSpan={7} className="py-6 text-center text-faint">
                          暂无中金所 {cffexVar} 机构持仓数据，点击右上角「同步回补15日」获取
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Panel>

            <Panel
              title={
                <span className="inline-flex items-center gap-1.5">
                  <Scale className="h-3.5 w-3.5 text-accent" />
                  {cffexVar} · {instCurveMode === "broker" ? `${focusBroker} 席位` : "前 20 机构合并"}
                  净多空历史曲线
                </span>
              }
              actions={
                <Segmented
                  value={instCurveMode}
                  onChange={setInstCurveMode}
                  options={[
                    { value: "broker", label: focusBroker },
                    { value: "top20", label: "前20合计" },
                  ]}
                />
              }
            >
              <div className="p-2">
                <CffexInstHistoryChart
                  series={
                    instCurveMode === "broker"
                      ? (inst?.focus_broker_history ?? [])
                      : (inst?.top20_history ?? [])
                  }
                  label={`${cffexVar} · ${instCurveMode === "broker" ? focusBroker : "前20机构合计"}`}
                />
              </div>
            </Panel>
          </div>
        </div>

        {/* 主区第二行：期权链持仓墙 / Max Pain / Net GEX 深度分析 + T 型报价 / 异动合约 / ETF期权龙虎榜 */}
        </>);
}
