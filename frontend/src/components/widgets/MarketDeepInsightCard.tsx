/**
 * 跨日行情深度研判卡片（MarketDeepInsightCard · v5.0）：
 * - 拒绝“单日涨跌数字复读机”，融合近 5/10/20/60 日大盘趋势量价、情绪周期演化与背离、
 *   5 日题材主线延续性、大资金与市场宽度暗线印证，提供高辨识度的独到观点与明日双情境推演剧本；
 * - 支持 compact 模式（行情首页首屏速览）与完整模式（每日复盘 / 涨停连板页联动 25 日走势图与历史日回放）。
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  Compass,
  Flame,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import { useEChart } from "../../hooks/useEChart";
import { api } from "../../lib/api";
import { getDynamicChartPalette } from "../../lib/chartTokens";
import { buildChartTooltip } from "../../lib/echartsRegistry";
import { formatPct, trendClass } from "../../lib/format";
import type { DeepInsightSeriesPoint } from "../../types/market";
import { Button, DataState, Segmented, SkeletonMetrics } from "../ui/primitives";

interface MarketDeepInsightCardProps {
  /** 指定历史交易日（YYYY-MM-DD），留空则展示最新交易日 */
  tradeDate?: string;
  /** 精简模式：用于行情首页首屏，折叠走势图与双剧本并提供一键直达复盘页入口 */
  compact?: boolean;
  /** 隐藏内嵌三轴联动图（当宿主页面已有独立情绪演进图时避免重复展示） */
  hideChart?: boolean;
  /** 默认回看交易日数 */
  defaultLookback?: 15 | 25 | 40;
  /** 是否允许发起请求（用于等待宿主页面日期就绪，避免首屏竞态取消） */
  enabled?: boolean;
}

function toneBadgeClass(tone: string): string {
  switch (tone) {
    case "up":
      return "border-[var(--color-up)] bg-[var(--color-up-soft)] text-up";
    case "danger":
      return "border-[var(--color-danger)] bg-[var(--color-danger-soft)] text-danger";
    case "warn":
      return "border-[var(--color-warn)] bg-[var(--color-warn-soft)] text-warn";
    default:
      return "border-[var(--color-accent)] bg-[var(--color-accent-soft)] text-accent";
  }
}

function toneStripClass(tone: string): string {
  switch (tone) {
    case "up":
      return "border-l-[var(--color-up)]";
    case "danger":
      return "border-l-[var(--color-danger)]";
    case "warn":
      return "border-l-[var(--color-warn)]";
    default:
      return "border-l-[var(--color-accent)]";
  }
}

function toneDotClass(tone: string): string {
  switch (tone) {
    case "up":
      return "bg-[var(--color-up)]";
    case "danger":
      return "bg-[var(--color-danger)]";
    case "warn":
      return "bg-[var(--color-warn)]";
    default:
      return "bg-[var(--color-accent)]";
  }
}

function formatSentimentSourceLabel(src?: string): string {
  switch (src) {
    case "official_eod":
      return "官方四池";
    case "lake_ohlcv":
      return "全市场日线精算";
    case "live_eod":
      return "盘后实盘";
    case "live_intraday":
      return "盘中实时";
    default:
      return src || "实盘落库";
  }
}

function CrossDayEvolutionChart({ series }: { series: DeepInsightSeriesPoint[] }) {
  const maxBoardCeiling = useMemo(() => {
    let m = 6;
    for (const pt of series) {
      if (pt.max_board != null && pt.max_board > m) m = pt.max_board;
    }
    return m + 2;
  }, [series]);

  const domRef = useEChart(
    (t) => {
      if (series.length === 0) return null;
      const p = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        legend: {
          top: 2,
          right: 8,
          itemWidth: 12,
          itemHeight: 8,
          textStyle: { color: t.muted, fontSize: 11 },
          data: ["情绪温度", "上证涨跌%", "最高连板"],
        },
        tooltip: buildChartTooltip({
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number }>;
            if (!list?.length) return "";
            const pt = series[list[0].dataIndex];
            if (!pt) return "";
            const pctTxt =
              pt.sh_pct_chg != null
                ? `${pt.sh_pct_chg > 0 ? "+" : ""}${pt.sh_pct_chg.toFixed(2)}%`
                : "—";
            const closeTxt = pt.sh_close != null ? `${pt.sh_close.toFixed(2)}` : "—";
            const scoreTxt = pt.sentiment_score != null ? `${pt.sentiment_score.toFixed(1)} 分` : "暂无核验数据";
            const boardTxt = pt.max_board != null ? `${pt.max_board} 板` : "—";
            const luLd =
              pt.limit_up != null && pt.limit_down != null
                ? `${pt.limit_up} 涨停 / ${pt.limit_down} 跌停`
                : "当日暂无情绪落库";
            const brokenTxt = pt.broken_rate != null ? `${pt.broken_rate.toFixed(1)}%` : "—";
            const upTxt = pt.up_ratio != null ? `${pt.up_ratio.toFixed(1)}%` : "—";
            const ma20Txt = pt.pct_above_ma20 != null ? `${pt.pct_above_ma20.toFixed(1)}%` : "—";
            const stageTag = pt.sentiment_stage ? ` · ${pt.sentiment_stage}` : "";
            const srcTag = pt.sentiment_source
              ? ` · 来源：${formatSentimentSourceLabel(pt.sentiment_source)}`
              : "";
            return [
              `<div style="font-weight:600;margin-bottom:4px">${pt.trade_date}${stageTag}</div>`,
              `上证指数：<b>${closeTxt}</b> (${pctTxt})`,
              `情绪温度：<b>${scoreTxt}</b> · 最高连板：<b>${boardTxt}</b>`,
              `涨跌停：${luLd} · 炸板率：${brokenTxt}`,
              `全市场红盘率：${upTxt} · 站上20日线占比：${ma20Txt}`,
              srcTag ? `<span style="opacity:0.75;font-size:11px">${srcTag.slice(3)}</span>` : "",
            ]
              .filter(Boolean)
              .join("<br/>");
          },
        }),
        grid: { left: 38, right: 44, top: 30, bottom: 26 },
        xAxis: {
          type: "category",
          data: series.map((s) => s.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.muted, fontSize: 10, fontFamily: t.fontMono },
        },
        yAxis: [
          {
            type: "value",
            min: 0,
            max: 100,
            axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
            splitLine: { lineStyle: { color: p.gridLine } },
          },
          {
            type: "value",
            axisLabel: {
              color: t.faint,
              fontSize: 10,
              fontFamily: t.fontMono,
              formatter: "{value}%",
            },
            splitLine: { show: false },
          },
          {
            type: "value",
            show: false,
            min: 0,
            max: maxBoardCeiling,
          },
        ],
        series: [
          {
            name: "情绪温度",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.25,
            connectNulls: false,
            symbol: "circle",
            symbolSize: 5,
            lineStyle: { color: t.accent, width: 2 },
            itemStyle: { color: t.accent },
            areaStyle: { color: p.accentArea },
            markLine: {
              silent: true,
              symbol: "none",
              label: {
                show: true,
                position: "insideStartTop",
                distance: 4,
                color: t.faint,
                fontSize: 10,
                backgroundColor: t.panel,
                padding: [1, 4],
                borderRadius: 2,
                formatter: (pt: { value: number }) => (pt.value >= 70 ? "过热 78" : "冰点 28"),
              },
              lineStyle: { type: "dashed", color: t.lineStrong },
              data: [{ yAxis: 78 }, { yAxis: 28 }],
            },
            data: series.map((s) => s.sentiment_score),
          },
          {
            name: "上证涨跌%",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 11,
            data: series.map((s) => ({
              value: s.sh_pct_chg,
              itemStyle: {
                color: (s.sh_pct_chg ?? 0) >= 0 ? p.upBarSoft : p.downBarSoft,
              },
            })),
          },
          {
            name: "最高连板",
            type: "line",
            yAxisIndex: 2,
            step: "middle",
            connectNulls: false,
            symbol: "diamond",
            symbolSize: 5,
            lineStyle: { color: t.warn, width: 1.5, type: "dashed" },
            itemStyle: { color: t.warn },
            data: series.map((s) => s.max_board),
          },
        ],
      };
    },
    [series, maxBoardCeiling]
  );

  return <div ref={domRef} className="h-[248px] w-full" />;
}

export function MarketDeepInsightCard({
  tradeDate,
  compact = false,
  hideChart = false,
  defaultLookback = 25,
  enabled = true,
}: MarketDeepInsightCardProps) {
  const navigate = useNavigate();
  const [lookback, setLookback] = useState<15 | 25 | 40>(defaultLookback);

  const query = useQuery({
    queryKey: ["deep-market-insight", tradeDate || "latest", compact ? 20 : lookback],
    queryFn: ({ signal }) =>
      api.getDeepMarketInsight(
        { trade_date: tradeDate || undefined, lookback_days: compact ? 20 : lookback },
        { signal }
      ),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 25_000,
  });

  const data = query.data;
  const sh = data?.index_trend?.sh;
  const style = data?.index_trend?.style_rotation;
  const sc = data?.sentiment_cycle;
  const sm = data?.smart_money;
  const tc = data?.theme_continuity;
  const dq = data?.data_quality;

  const hasThemes = Boolean(
    tc && (tc.persistent.length > 0 || tc.emerging.length > 0 || tc.fading.length > 0)
  );

  return (
    <DataState
      loading={query.isLoading && !data}
      error={!data ? query.error : null}
      onRetry={() => void query.refetch()}
      skeleton={<SkeletonMetrics cols={4} />}
    >
      {data && (
        <section className="@container panel overflow-hidden">
          {/* 顶栏：通俗直观的标题 + 回看区间切换或一键深看入口 */}
          <div className="panel-head flex-wrap gap-2 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <Compass className="h-3.5 w-3.5 shrink-0 text-accent" />
              <span className="panel-title">
                {compact ? "跨日行情深度解读" : "大盘与情绪周期深度研判（跨日走势）"}
              </span>
              <span className={`tag font-medium ${toneBadgeClass(data.stance_tone)}`}>
                {data.stance_tag}
              </span>
              <span className={`tag ${toneBadgeClass(data.divergence.tone)}`}>
                {data.divergence.label}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <span className="num text-xs text-faint">
                日频归档基准 {data.trade_date} · 近 {data.lookback_days} 日
              </span>
              <span
                className="tag text-2xs text-muted"
                title="跨日深度研判基于日频收盘归档与近 N 日序列计算，盘中请结合顶部实时指数与盘中总闸门对照"
              >
                日频基准
              </span>
              {!compact ? (
                <>
                  <Segmented<"15" | "25" | "40">
                    size="sm"
                    ariaLabel="跨日回看窗口"
                    value={String(lookback) as "15" | "25" | "40"}
                    onChange={(v) => setLookback(Number(v) as 15 | 25 | 40)}
                    options={[
                      { value: "15", label: "15日" },
                      { value: "25", label: "25日" },
                      { value: "40", label: "40日" },
                    ]}
                  />
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void query.refetch()}
                    title="刷新跨日研判数据"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${query.isFetching ? "animate-spin text-accent" : ""}`}
                    />
                  </Button>
                </>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => navigate("/review")}>
                  查看 25 日走势与明日剧本
                  <ArrowRight className="h-3 w-3" />
                </Button>
              )}
            </div>
          </div>

          {/* 核心一句话独到定调 + 4项跨日关键量化锚 */}
          <div className={`border-b border-line border-l-2 bg-canvas/60 px-3.5 py-2.5 ${toneStripClass(data.stance_tone)}`}>
            <div className="text-sm font-medium leading-relaxed text-fg-strong">
              {data.headline}
            </div>
            <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs @[780px]:grid-cols-4">
              <div className="flex flex-col">
                <span className="text-2xs text-faint">上证近5日 / 近20日</span>
                {sh ? (
                  <span className="num mt-0.5 font-medium text-fg">
                    <span className={trendClass(sh.ret_5d)}>{formatPct(sh.ret_5d)}</span>
                    <span className="mx-1 text-faint">/</span>
                    <span className={trendClass(sh.ret_20d)}>{formatPct(sh.ret_20d)}</span>
                    <span className="ml-1.5 text-2xs text-muted">
                      (距20日线 {formatPct(sh.dist_ma20_pct)})
                    </span>
                  </span>
                ) : (
                  <span className="mt-0.5 text-faint">历史数据积累中</span>
                )}
              </div>

              <div className="flex flex-col">
                <span className="text-2xs text-faint">大小盘风格倾向</span>
                <span className="num mt-0.5 font-medium text-fg-strong">
                  {style?.label ?? "—"}
                  {style && (
                    <span className={`ml-1.5 text-2xs ${trendClass(style.small_vs_large_5d)}`}>
                      1000相对300 {formatPct(style.small_vs_large_5d)}
                    </span>
                  )}
                </span>
              </div>

              <div className="flex flex-col">
                <span className="text-2xs text-faint">情绪3日变化 / 30日分位</span>
                {sc?.available ? (
                  <span className="num mt-0.5 font-medium text-fg">
                    <span className={trendClass(sc.score_delta_3d)}>
                      {sc.score_delta_3d > 0 ? "+" : ""}
                      {sc.score_delta_3d.toFixed(1)}分
                    </span>
                    <span className="mx-1 text-faint">·</span>
                    <span className="text-fg-strong">{sc.score_percentile_30d.toFixed(0)}%分位</span>
                    <span className="ml-1 text-2xs text-muted">(当前{sc.score}分)</span>
                  </span>
                ) : (
                  <span className="mt-0.5 text-faint">样本积累中</span>
                )}
              </div>

              <div className="flex flex-col">
                <span className="text-2xs text-faint">连板高度 / 5日宽基ETF</span>
                <span className="num mt-0.5 font-medium text-fg">
                  <span className="text-accent">
                    {sc?.available ? `${sc.max_board_latest}板` : "—"}
                  </span>
                  {sc?.available && (
                    <span className="ml-1 text-2xs text-faint">(5日高{sc.max_board_5d_peak}板)</span>
                  )}
                  <span className="mx-1 text-faint">·</span>
                  <span className={trendClass(sm?.etf_net_5d_yi ?? 0)}>
                    {sm ? `${sm.etf_net_5d_yi > 0 ? "+" : ""}${sm.etf_net_5d_yi.toFixed(1)}亿` : "—"}
                  </span>
                </span>
              </div>
            </div>
          </div>

          {/* 完整模式：跨日「大盘涨跌 × 情绪温度 × 最高连板」三轴联动演化图 */}
          {!compact && !hideChart && data.series.length >= 2 && (
            <div className="border-b border-line px-3 py-2">
              <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="font-medium text-fg-strong">
                  近 {data.series.length} 日大盘涨跌、情绪温度与连板高度联动演化
                </span>
                <span className="text-2xs text-faint">
                  悬停任意日期可对比当日指数、情绪分数、涨跌停家数、炸板率与 20 日线上方占比
                </span>
              </div>
              <CrossDayEvolutionChart series={data.series} />
            </div>
          )}

          {/* 四维跨日深研看点卡片（大盘趋势量价 / 连板情绪周期 / 板块主线延续 / 大资金与宽度） */}
          <div
            className={`grid grid-cols-1 gap-px bg-line ${
              compact ? "@[680px]:grid-cols-2 @[1120px]:grid-cols-4" : "@[760px]:grid-cols-2"
            }`}
          >
            {data.insights.map((ins) => (
              <div key={ins.category} className="flex flex-col justify-between bg-panel p-3">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-2xs font-medium text-muted">
                      <span className={`h-1.5 w-1.5 rounded-full ${toneDotClass(ins.tone)}`} />
                      {ins.category}
                    </span>
                  </div>
                  <div className="mt-1 text-sm font-semibold text-fg-strong">{ins.title}</div>
                  <p className="mt-1 text-xs leading-relaxed text-fg">{ins.verdict}</p>
                  {!compact && (
                    <p className="mt-1 text-xs leading-relaxed text-muted">{ins.evidence}</p>
                  )}
                </div>
                <div className="mt-2 rounded-sm border border-line bg-canvas/70 px-2.5 py-1.5 text-xs leading-relaxed text-fg">
                  <span className="mr-1 font-medium text-accent">操作参考：</span>
                  {ins.action_hint}
                </div>
              </div>
            ))}
          </div>

          {/* 5 日题材主线延续性导航条（区分真主线 vs 新发酵 vs 退潮） */}
          {!compact && hasThemes && tc && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line bg-canvas/40 px-3.5 py-2 text-xs">
              <span className="inline-flex items-center gap-1 font-medium text-fg-strong">
                <Flame className="h-3.5 w-3.5 text-warn" />
                近 {tc.window_days} 日主线追踪
              </span>
              {tc.persistent.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-2xs text-faint">持续主线：</span>
                  {tc.persistent.map((t) => (
                    <button
                      key={`p-${t.theme}`}
                      type="button"
                      onClick={() => navigate(`/sentiment?theme=${encodeURIComponent(t.theme)}`)}
                      className="tag border-[var(--color-up)] bg-[var(--color-up-soft)] text-up transition-opacity hover:opacity-85"
                      title={`近 ${tc.window_days} 个复盘日活跃 ${t.days} 天，点击查看涨停池成分股`}
                    >
                      {t.theme} · {t.days}日
                    </button>
                  ))}
                </div>
              )}
              {tc.emerging.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-2xs text-faint">新发酵：</span>
                  {tc.emerging.map((t) => (
                    <button
                      key={`e-${t.theme}`}
                      type="button"
                      onClick={() => navigate(`/sentiment?theme=${encodeURIComponent(t.theme)}`)}
                      className="tag border-[var(--color-accent)] bg-[var(--color-accent-soft)] text-accent transition-opacity hover:opacity-85"
                      title="点击前往涨停连板页筛选该方向标的"
                    >
                      {t.theme}
                    </button>
                  ))}
                </div>
              )}
              {tc.fading.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-2xs text-faint">热度回落：</span>
                  {tc.fading.map((t) => (
                    <span
                      key={`f-${t.theme}`}
                      className="tag border-line text-faint line-through decoration-line-strong"
                    >
                      {t.theme}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 完整模式：明日双情境条件推演剧本 */}
          {!compact && (
            <div className="grid grid-cols-1 gap-px border-t border-line bg-line @[760px]:grid-cols-2">
              <div className="bg-panel p-3">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-up">
                  <TrendingUp className="h-3.5 w-3.5 shrink-0" />
                  {data.playbook.bull_case.title}
                </div>
                <div className="mt-1.5 space-y-1 text-xs leading-relaxed">
                  <p className="text-fg">
                    <span className="font-medium text-muted">触发条件：</span>
                    {data.playbook.bull_case.trigger}
                  </p>
                  <p className="text-fg-strong">
                    <span className="font-medium text-up">应对策略：</span>
                    {data.playbook.bull_case.action}
                  </p>
                </div>
              </div>
              <div className="bg-panel p-3">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-danger">
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
                  {data.playbook.bear_case.title}
                </div>
                <div className="mt-1.5 space-y-1 text-xs leading-relaxed">
                  <p className="text-fg">
                    <span className="font-medium text-muted">证伪信号：</span>
                    {data.playbook.bear_case.trigger}
                  </p>
                  <p className="text-fg-strong">
                    <span className="font-medium text-danger">防守动作：</span>
                    {data.playbook.bear_case.action}
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* 数据真实性溯源条（完整模式）：清晰展示核验来源、缺口与市场宽度时效 */}
          {!compact && dq && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas/40 px-3.5 py-1.5 text-2xs text-faint">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 text-muted">
                  <CheckCircle2 className="h-3 w-3 text-[var(--color-ok)]" />
                  真实数据核验：{dq.verified_sentiment_days}/{dq.window_trading_days} 个交易日
                </span>
                {Object.entries(dq.source_breakdown).map(([k, cnt]) => (
                  <span key={k} className="num">
                    · {formatSentimentSourceLabel(k)} {cnt}日
                  </span>
                ))}
                {dq.missing_sentiment_dates.length > 0 && (
                  <span className="text-warn">
                    · 待补缺口：{dq.missing_sentiment_dates.slice(-3).join("、")}
                  </span>
                )}
              </div>
              {dq.breadth_is_stale && dq.breadth_as_of && (
                <span className="text-warn">
                  市场宽度(20日线占比)截至 {dq.breadth_as_of}（后台自动补齐中）
                </span>
              )}
            </div>
          )}
        </section>
      )}
    </DataState>
  );
}
