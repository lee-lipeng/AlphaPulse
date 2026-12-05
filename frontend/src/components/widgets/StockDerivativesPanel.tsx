/**
 * 个股每日机构多空与期权衍生品联合分析面板（嵌入 TechnicalPage）：
 * - 展示单只 A 股个股自身每日融资融券多空单趋势（杠杆多头融资净买入 + 合规空头融券余量/净卖出）；
 * - 展示近 60 日龙虎榜机构专用席位买卖净额与历史记录；
 * - 自动锚定对应场内 ETF 股票期权（PCR / Max Pain / Call-Put 墙 / QVIX / Net GEX）与中金所机构多空变动，
 *   结合 20/60 日滚动 Beta 输出 0-100 多空共振/背离评分与实战预警。
 */

import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowRight, Scale, ShieldAlert, TrendingUp } from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../../lib/chartTheme";
import { trendClass } from "../../lib/format";
import type { StockMarginDailyItem } from "../../types/market";

function fmtWanToYi(wan: number | null | undefined, signed = false): string {
  if (wan == null || !Number.isFinite(wan)) return "—";
  const sign = signed && wan > 0 ? "+" : "";
  if (Math.abs(wan) >= 10_000) return `${sign}${(wan / 10_000).toFixed(2)}亿`;
  return `${sign}${wan.toFixed(0)}万`;
}

function fmtSignedLots(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const sign = n > 0 ? "+" : "";
  return `${sign}${Math.round(n).toLocaleString("zh-CN")}`;
}

function StockMarginMiniChart({ history }: { history: StockMarginDailyItem[] }) {
  const domRef = useEChart(
    (t) => {
      if (history.length === 0) return null;
      const dyn = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          confine: true,
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            const idx = list[0]?.dataIndex ?? 0;
            const pt = history[idx];
            if (!pt) return "";
            return [
              `<div style="font-weight:600;margin-bottom:3px;color:${t.fgStrong}">${pt.trade_date}</div>`,
              `<div style="color:${pt.rz_net_buy_wan >= 0 ? t.up : t.down}">融资净买入(多)：<b>${fmtWanToYi(pt.rz_net_buy_wan, true)}</b></div>`,
              `<div style="color:${t.muted}">融资余额：${pt.rz_balance_yi.toFixed(2)} 亿 (${pt.rz_balance_ratio_pct.toFixed(2)}%)</div>`,
              `<div style="color:${t.warn}">融券余量(空)：<b>${(pt.rq_remain_shares / 1e4).toFixed(2)} 万股</b> (日净卖 ${(pt.rq_net_sell_shares / 1e4).toFixed(2)}万)</div>`,
            ].join("");
          },
        }),
        legend: {
          top: 0,
          left: "center",
          textStyle: { color: t.muted, fontSize: 10 },
          itemWidth: 10,
        },
        grid: { left: 46, right: 44, top: 28, bottom: 22 },
        xAxis: {
          type: "category",
          data: history.map((h) => h.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            name: "净买(万)",
            nameTextStyle: { color: t.faint, fontSize: 9 },
            axisLabel: { color: t.faint, fontSize: 9 },
            splitLine: { lineStyle: { color: dyn.gridLine } },
          },
          {
            type: "value",
            name: "融券(万股)",
            nameTextStyle: { color: t.faint, fontSize: 9 },
            axisLabel: { color: t.faint, fontSize: 9 },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "融资净买入(万)",
            type: "bar",
            yAxisIndex: 0,
            barMaxWidth: 14,
            data: history.map((h) => ({
              value: h.rz_net_buy_wan,
              itemStyle: { color: h.rz_net_buy_wan >= 0 ? t.up : t.down, opacity: 0.78 },
            })),
          },
          {
            name: "融券余量(万股)",
            type: "line",
            yAxisIndex: 1,
            smooth: 0.25,
            showSymbol: false,
            lineStyle: { width: 1.6, color: t.warn },
            data: history.map((h) => Number((h.rq_remain_shares / 1e4).toFixed(2))),
          },
        ],
      };
    },
    [history]
  );

  if (history.length === 0) {
    return (
      <div className="flex h-[155px] items-center justify-center rounded-[3px] border border-dashed border-line text-xs text-faint">
        非两融标的或暂无近期融资融券明细
      </div>
    );
  }
  return <div ref={domRef} className="h-[155px] w-full" />;
}

export function StockDerivativesPanel({ symbol }: { symbol: string }) {
  const navigate = useNavigate();

  const fusionQuery = useQuery({
    queryKey: ["stock-derivatives-fusion", symbol],
    queryFn: ({ signal }) => api.getStockDerivativesFusion(symbol, { signal }),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: 0,
  });

  const d = fusionQuery.data;

  const stanceColor =
    d?.fusion.stance === "bullish" || d?.fusion.stance === "mild_bull"
      ? "text-ok"
      : d?.fusion.stance === "bearish" || d?.fusion.stance === "mild_bear"
        ? "text-danger"
        : "text-muted";

  return (
    <div className="panel">
      <div className="panel-head">
        <span className="panel-title inline-flex items-center gap-1.5">
          <Scale className="h-3.5 w-3.5 text-accent" />
          每日机构多空与期权衍生品联动
        </span>
        <div className="flex items-center gap-2">
          {d && (
            <span className={`num text-xs font-semibold ${stanceColor}`}>
              {d.fusion.score.toFixed(0)}分 · {d.fusion.regime}
            </span>
          )}
          <button
            type="button"
            onClick={() => navigate("/options")}
            className="inline-flex items-center gap-1 rounded-[3px] border border-line bg-canvas px-2 py-0.5 text-2xs text-muted transition-colors hover:border-accent hover:text-accent"
          >
            期权雷达全景
            <ArrowRight className="h-3 w-3" />
          </button>
        </div>
      </div>

      {fusionQuery.isLoading && !d ? (
        <div className="p-4 text-xs text-faint">正在加载个股两融多空单、机构龙虎榜与锚定股票期权数据...</div>
      ) : fusionQuery.isError || !d ? (
        <div className="p-4 text-xs text-faint">暂无法获取该标的的衍生品与两融联动数据</div>
      ) : (
        <div className="space-y-3 p-3 text-xs">
          {/* 制度口径与锚定映射摘要 */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[3px] border border-line bg-canvas px-2.5 py-1.5 text-2xs text-muted">
            <span>
              <strong className="text-fg">锚定衍生品：</strong>
              {d.mapping.anchor_etf_name}（{d.mapping.anchor_etf}）· 中金所{" "}
              <strong className="text-accent">
                {d.mapping.cffex_futures}/{d.mapping.cffex_option}
              </strong>
              {d.beta_linkage.beta_60d != null && (
                <span className="num ml-2 text-fg">
                  60日 Beta={d.beta_linkage.beta_60d.toFixed(2)} (相关系数{" "}
                  {d.beta_linkage.corr_60d?.toFixed(2) ?? "—"})
                </span>
              )}
            </span>
            <span className="text-faint">{d.mapping.match_reason}</span>
          </div>

          {/* V4 四维资金画像：主力资金 + 两融杠杆 + 机构龙虎榜 + 换手率 */}
          {d.capital_profile && (
            <div
              className={`rounded-[3px] border px-2.5 py-2 text-2xs ${
                d.capital_profile.tone === "danger"
                  ? "border-danger/50 bg-danger/10"
                  : d.capital_profile.tone === "ok"
                    ? "border-ok/40 bg-ok/10"
                    : d.capital_profile.tone === "warn"
                      ? "border-warn/40 bg-warn/10"
                      : "border-line bg-canvas"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-semibold text-fg-strong">
                  <span>四维资金画像：</span>
                  <span
                    className={
                      d.capital_profile.tone === "danger"
                        ? "text-danger"
                        : d.capital_profile.tone === "ok"
                          ? "text-ok"
                          : d.capital_profile.tone === "warn"
                            ? "text-warn"
                            : "text-muted"
                    }
                  >
                    {d.capital_profile.label}
                  </span>
                </span>
                {d.capital_profile.evidences.length > 0 && (
                  <span className="text-muted">
                    {d.capital_profile.evidences.slice(0, 2).join(" · ")}
                  </span>
                )}
              </div>
              {d.capital_profile.risk_warning && (
                <div className="mt-1 text-fg">{d.capital_profile.risk_warning}</div>
              )}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {/* 左栏：个股自身每日两融杠杆多空单 + 龙虎榜机构买卖 */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-medium text-fg-strong">
                  个股每日两融杠杆多空单（近20日）
                </span>
                {d.stock_margin.latest && (
                  <span className="num text-2xs text-faint">
                    截至 {d.stock_margin.latest.trade_date}
                  </span>
                )}
              </div>

              {d.stock_margin.latest && (
                <div className="grid grid-cols-3 gap-1.5 rounded-[3px] border border-line bg-canvas p-2">
                  <div>
                    <div className="text-2xs text-faint">融资余额 / 占比</div>
                    <div className="num font-semibold text-fg-strong">
                      {d.stock_margin.latest.rz_balance_yi.toFixed(2)}亿
                      {d.stock_margin.latest.rz_balance_ratio_pct > 0 && (
                        <span className="ml-1 text-2xs font-normal text-muted">
                          ({d.stock_margin.latest.rz_balance_ratio_pct.toFixed(1)}%)
                        </span>
                      )}
                    </div>
                  </div>
                  <div>
                    <div className="text-2xs text-faint">1日 / 5日融资净买</div>
                    <div
                      className={`num font-semibold ${trendClass(
                        d.stock_margin.latest.rz_net_buy_wan
                      )}`}
                    >
                      {fmtWanToYi(d.stock_margin.latest.rz_net_buy_wan, true)}
                      <span className="ml-1 text-2xs font-normal text-muted">
                        / {fmtWanToYi(d.stock_margin.latest.rz_net_buy_5d_wan, true)}
                      </span>
                    </div>
                  </div>
                  <div>
                    <div className="text-2xs text-faint">融券余量 / 日净卖</div>
                    <div className="num font-semibold text-warn">
                      {(d.stock_margin.latest.rq_remain_shares / 1e4).toFixed(1)}万股
                      <span
                        className={`ml-1 text-2xs ${trendClass(
                          -d.stock_margin.latest.rq_net_sell_shares
                        )}`}
                      >
                        ({d.stock_margin.latest.rq_net_sell_shares >= 0 ? "+" : ""}
                        {(d.stock_margin.latest.rq_net_sell_shares / 1e4).toFixed(1)}万)
                      </span>
                    </div>
                  </div>
                </div>
              )}

              <StockMarginMiniChart history={d.stock_margin.history} />

              {/* 近期机构龙虎榜买卖 */}
              <div className="rounded-[3px] border border-line bg-canvas p-2">
                <div className="flex items-center justify-between">
                  <span className="text-2xs font-medium text-fg">近 90 日龙虎榜机构专用席位</span>
                  {d.stock_org_lhb.summary.appearances > 0 ? (
                    <span
                      className={`num text-2xs font-semibold ${trendClass(
                        d.stock_org_lhb.summary.total_net_buy_yi
                      )}`}
                    >
                      上榜 {d.stock_org_lhb.summary.appearances} 次 · 净买卖{" "}
                      {d.stock_org_lhb.summary.total_net_buy_yi >= 0 ? "+" : ""}
                      {d.stock_org_lhb.summary.total_net_buy_yi.toFixed(2)} 亿
                    </span>
                  ) : (
                    <span className="text-2xs text-faint">近期未登机构龙虎榜</span>
                  )}
                </div>
                {d.stock_org_lhb.records.length > 0 && (
                  <div className="mt-1.5 space-y-1">
                    {d.stock_org_lhb.records.slice(0, 3).map((rec, idx) => (
                      <div
                        key={`${rec.trade_date}-${idx}`}
                        className="flex items-center justify-between text-2xs text-muted"
                      >
                        <span className="num text-faint">{rec.trade_date}</span>
                        <span>
                          买 {rec.buy_count} 席 / 卖 {rec.sell_count} 席
                        </span>
                        <span className={`num font-medium ${trendClass(rec.net_buy_wan)}`}>
                          净 {fmtWanToYi(rec.net_buy_wan, true)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* 右栏：锚定股票期权情绪 + 中金所机构每日多空单 + 共振/背离因子 */}
            <div className="space-y-2.5">
              <div className="font-medium text-fg-strong">
                锚定期权 ({d.anchor_option.name}) 与中金所机构多空环境
              </div>

              <div className="grid grid-cols-3 gap-1.5 rounded-[3px] border border-line bg-canvas p-2">
                <div>
                  <div className="text-2xs text-faint">持仓 / 成交 PCR</div>
                  <div className="num font-semibold text-fg-strong">
                    {d.anchor_option.oi_pcr != null ? `${d.anchor_option.oi_pcr.toFixed(1)}%` : "—"}
                    <span className="ml-1 text-2xs font-normal text-muted">
                      / {d.anchor_option.volume_pcr != null ? `${d.anchor_option.volume_pcr.toFixed(1)}%` : "—"}
                    </span>
                  </div>
                </div>
                <div>
                  <div className="text-2xs text-faint">最大痛点 / 偏离</div>
                  <div className="num font-semibold text-warn">
                    {d.anchor_option.max_pain != null ? d.anchor_option.max_pain.toFixed(3) : "—"}
                    {d.anchor_option.max_pain_distance_pct != null && (
                      <span className="ml-1 text-2xs font-normal text-muted">
                        ({d.anchor_option.max_pain_distance_pct >= 0 ? "+" : ""}
                        {d.anchor_option.max_pain_distance_pct.toFixed(1)}%)
                      </span>
                    )}
                  </div>
                </div>
                <div>
                  <div className="text-2xs text-faint">QVIX / Net GEX</div>
                  <div className="num font-semibold text-fg-strong">
                    {d.anchor_option.qvix != null ? d.anchor_option.qvix.toFixed(1) : "—"}
                    <span
                      className={`ml-1 text-2xs ${
                        (d.anchor_option.net_gex_yi ?? 0) >= 0 ? "text-ok" : "text-danger"
                      }`}
                    >
                      ({d.anchor_option.net_gex_yi != null ? `${d.anchor_option.net_gex_yi >= 0 ? "+" : ""}${d.anchor_option.net_gex_yi.toFixed(2)}亿` : "—"})
                    </span>
                  </div>
                </div>
              </div>

              {/* 中金所对应期指 & 股指期权前20机构多空变动 */}
              <div className="space-y-1.5 rounded-[3px] border border-line bg-canvas p-2">
                {[
                  { label: `期指 ${d.anchor_cffex_futures.product}`, box: d.anchor_cffex_futures },
                  { label: `股指期权 ${d.anchor_cffex_option.product}`, box: d.anchor_cffex_option },
                ].map(({ label, box }) => (
                  <div key={label} className="flex flex-wrap items-center justify-between gap-2 text-2xs">
                    <span className="font-medium text-fg">
                      {label}
                      <span className="ml-1 text-faint">({box.trade_date || "—"})</span>
                    </span>
                    <div className="num flex items-center gap-2">
                      <span>
                        前20净变{" "}
                        <strong className={trendClass(box.summary?.top20_net_chg ?? 0)}>
                          {fmtSignedLots(box.summary?.top20_net_chg)}
                        </strong>
                      </span>
                      <span>
                        中信{" "}
                        <strong className={trendClass(box.summary?.citic_net_chg ?? 0)}>
                          {fmtSignedLots(box.summary?.citic_net_chg)}
                        </strong>
                      </span>
                      <span className="text-muted">{box.summary?.signal_label || "—"}</span>
                    </div>
                  </div>
                ))}
              </div>

              {/* 多空共振/背离因子清单 */}
              <div className="space-y-1 rounded-[3px] border border-line bg-canvas p-2 text-2xs">
                {d.fusion.divergence_alerts.map((a, i) => (
                  <div key={`div-${i}`} className="flex items-start gap-1 text-warn">
                    <ShieldAlert className="mt-0.5 h-3 w-3 shrink-0" />
                    <span>{a}</span>
                  </div>
                ))}
                {d.fusion.bull_factors.map((f, i) => (
                  <div key={`bull-${i}`} className="flex items-start gap-1 text-ok">
                    <TrendingUp className="mt-0.5 h-3 w-3 shrink-0" />
                    <span>{f}</span>
                  </div>
                ))}
                {d.fusion.bear_factors.map((f, i) => (
                  <div key={`bear-${i}`} className="text-danger">
                    · {f}
                  </div>
                ))}
                {d.fusion.bull_factors.length === 0 &&
                  d.fusion.bear_factors.length === 0 &&
                  d.fusion.divergence_alerts.length === 0 && (
                    <div className="text-faint">
                      当前个股两融多空与锚定衍生品机构仓位处于均衡博弈区间，无显著极端背离
                    </div>
                  )}
              </div>

              <div className="text-2xs leading-relaxed text-faint">{d.disclosure}</div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
