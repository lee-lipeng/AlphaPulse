/**
 * 短线盘中联动雷达与资金进攻/退潮作战台（SectorLinkagePage · /linkage）：
 * - 顶部：场景化盘中实时决策指引（Playbook）+ 电风扇轮动强度 + 资金跷跷板监测；
 * - 中上：全天板块强度分时赛跑图 / 盘中情绪微观分时曲线 + 资金进攻方向 vs 退潮方向双翼榜；
 * - 中下：嵌入式「板块五类角色同步分时对比与防诱多诊断舱」（点击上方任意板块实时切换）；
 * - 底部：负反馈监控墙 + 全网人气飙升榜 + 集合竞价板块开盘定调矩阵。
 */

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowRightLeft,
  Camera,
  Flame,
  Radar,
  Search,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { ErrorBoundary } from "../components/ui/ErrorBoundary";
import {
  AutoRefreshControl,
  Button,
  DataState,
  PageHeader,
  Panel,
  Segmented,
  SkeletonMetrics,
} from "../components/ui/primitives";
import { SectorLinkageCockpit } from "../components/widgets/SectorLinkageCockpit";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { formatAmount, formatPct, formatSessionLabel, trendClass } from "../lib/format";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { toast } from "../stores/toast";
import type { IntradaySentimentPoint, SectorRaceSeries } from "../types/market";

function SectorRaceChart({
  series,
  onPickSector,
}: {
  series: SectorRaceSeries[];
  onPickSector: (theme: string) => void;
}) {
  const domRef = useEChart(
    (t) => {
      const valid = series.filter((s) => s.points.length > 0);
      if (valid.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const allTimes = Array.from(
        new Set(valid.flatMap((s) => s.points.map((pt) => pt.tick_time)))
      ).sort();

      const attackColors = [t.up, t.accent, p.ma10, p.ma20, p.ma60];
      const retreatColors = [t.down, p.ma30, t.muted];
      let aIdx = 0;
      let rIdx = 0;

      const eSeries = valid.map((s) => {
        const color =
          s.side === "attack"
            ? attackColors[aIdx++ % attackColors.length]
            : retreatColors[rIdx++ % retreatColors.length];
        const ptMap = new Map(s.points.map((x) => [x.tick_time, x.avg_pct]));
        let carry: number | null = null;
        return {
          name: `${s.side === "attack" ? "▲" : "▼"} ${s.theme}`,
          type: "line",
          showSymbol: allTimes.length <= 3,
          symbolSize: 5,
          smooth: 0.15,
          lineStyle: {
            color,
            width: s.side === "attack" ? 2.1 : 1.5,
            type: s.side === "attack" ? "solid" : "dashed",
          },
          itemStyle: { color },
          data: allTimes.map((tk) => {
            const v = ptMap.get(tk);
            if (v !== undefined) {
              carry = v;
              return v;
            }
            return carry;
          }),
        };
      });

      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = params as Array<{
              axisValue: string;
              seriesName: string;
              color: string;
              value: number | null;
            }>;
            if (!list?.length) return "";
            const rows = list
              .filter((x) => x.value != null)
              .sort((a, b) => (b.value ?? -999) - (a.value ?? -999))
              .map(
                (x) =>
                  `<div style="display:flex;justify-content:space-between;gap:10px;">
                    <span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${x.color};margin-right:5px;"></span>${x.seriesName}</span>
                    <b style="font-family:${t.fontMono};">${(x.value ?? 0) >= 0 ? "+" : ""}${(x.value ?? 0).toFixed(2)}%</b>
                  </div>`
              )
              .join("");
            return `<div style="font-size:11px;margin-bottom:4px;color:${t.muted};">${list[0].axisValue} 板块强弱赛跑</div>${rows}`;
          },
        }),
        legend: {
          top: 0,
          left: 4,
          right: 4,
          type: "scroll",
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 14,
          itemHeight: 8,
        },
        grid: { left: 44, right: 14, top: 34, bottom: 24 },
        xAxis: {
          type: "category",
          data: allTimes,
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: {
            color: t.faint,
            fontSize: 10,
            fontFamily: t.fontMono,
            formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`,
          },
          splitLine: { lineStyle: { color: p.gridLine } },
        },
        series: eSeries.map((sr, i) =>
          i === 0
            ? {
                ...sr,
                markLine: {
                  silent: true,
                  symbol: "none",
                  lineStyle: { color: t.lineStrong, type: "dashed" },
                  label: { show: false },
                  data: [{ yAxis: 0 }],
                },
              }
            : sr
        ),
      };
    },
    [series]
  );

  return (
    <div className="space-y-1.5">
      <div ref={domRef} className="h-[270px] w-full" />
      <div className="flex flex-wrap items-center gap-1.5 px-2 pb-1">
        <span className="text-2xs text-faint">点击一键解剖分时联动：</span>
        {series.map((s) => (
          <button
            key={s.theme}
            type="button"
            onClick={() => onPickSector(s.theme)}
            className="rounded border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-accent hover:text-accent"
          >
            {s.theme}{" "}
            <span className={`num ${trendClass(s.latest_pct)}`}>{formatPct(s.latest_pct)}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

function IntradaySentimentMicroChart({ points }: { points: IntradaySentimentPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (points.length === 0) return null;
      const p = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number }>;
            const pt = list?.length ? points[list[0].dataIndex] : undefined;
            if (!pt) return "";
            return `${pt.tick_time} [${pt.stage}]<br/>情绪分: <b>${pt.score}</b> · 涨停 ${pt.limit_up_count} / 炸板 ${pt.broken_count} / 跌停 ${pt.limit_down_count}<br/>炸板率: ${pt.broken_rate}% · 红盘比: ${pt.up_ratio}% · 大面 ${pt.big_drawdown_count} 家`;
          },
        }),
        legend: {
          top: 0,
          textStyle: { color: t.muted, fontSize: 11 },
        },
        grid: { left: 40, right: 44, top: 30, bottom: 24 },
        xAxis: {
          type: "category",
          data: points.map((x) => x.tick_time),
          axisLine: { lineStyle: { color: t.line } },
          axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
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
        ],
        series: [
          {
            name: "情绪温度",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.2,
            showSymbol: points.length <= 3,
            lineStyle: { color: t.accent, width: 2 },
            itemStyle: { color: t.accent },
            areaStyle: { color: p.accentArea },
            data: points.map((x) => x.score),
          },
          {
            name: "实时炸板率%",
            type: "line",
            yAxisIndex: 1,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { color: t.down, width: 1.5, type: "dashed" },
            itemStyle: { color: t.down },
            data: points.map((x) => x.broken_rate),
          },
          {
            name: "全市场红盘比%",
            type: "line",
            yAxisIndex: 1,
            smooth: 0.2,
            showSymbol: false,
            lineStyle: { color: t.up, width: 1.3 },
            itemStyle: { color: t.up },
            data: points.map((x) => x.up_ratio),
          },
        ],
      };
    },
    [points]
  );

  if (points.length === 0) {
    return (
      <div className="flex h-[270px] items-center justify-center text-xs text-faint">
        盘中交易时段每分钟自动记录情绪微观轨迹，或点击右上角「采样当前帧」立即生成节点
      </div>
    );
  }
  return <div ref={domRef} className="h-[270px] w-full" />;
}

export function SectorLinkagePage() {
  const navigate = useNavigate();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [wingTab, setWingTab] = useState<"attack" | "retreat">("attack");
  const [chartTab, setChartTab] = useState<"race" | "sentiment">("race");
  const [hotTab, setHotTab] = useState<"surges" | "top">("surges");
  const [selectedConcept, setSelectedConcept] = useState<string>("");
  const [focusSymbol, setFocusSymbol] = useState<string>("");
  const [quickQuery, setQuickQuery] = useState<string>("");
  const [capturing, setCapturing] = useState(false);

  const policy = useRefreshPolicy("anomaly");
  const radarQuery = useQuery({
    queryKey: ["intraday-sector-radar"],
    queryFn: ({ signal }) => api.getIntradaySectorRadar(undefined, { signal }),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const radar = radarQuery.data;

  // 默认自动锁定当日最强资金进攻主线进入下方分时联动对比舱
  useEffect(() => {
    if (!selectedConcept && radar?.attack_sectors?.length) {
      setSelectedConcept(radar.attack_sectors[0].theme);
    }
  }, [radar, selectedConcept]);

  const cockpitQuery = useQuery({
    queryKey: ["sector-linkage-compare", selectedConcept, focusSymbol],
    queryFn: ({ signal }) =>
      api.getSectorLinkageCompare(
        {
          concept: selectedConcept,
          symbol: focusSymbol,
          includeBars: true,
        },
        { signal }
      ),
    enabled: Boolean(selectedConcept || focusSymbol),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const handleQuickLookup = (e: React.FormEvent) => {
    e.preventDefault();
    const q = quickQuery.trim();
    if (!q) return;
    if (/^\d{6}(\.(SH|SZ|BJ))?$/i.test(q)) {
      setFocusSymbol(q.toUpperCase());
      setSelectedConcept("");
    } else {
      // 既支持输入板块名（如 华为算力/机器人），也支持输入个股简称（后端自动解析）
      setSelectedConcept(q);
      setFocusSymbol(q);
    }
  };

  const handleCaptureFrame = async () => {
    setCapturing(true);
    try {
      const res = await api.triggerIntradayFrameCapture();
      if (res.captured) {
        toast.ok(`已采样 ${res.tick_time} 板块强度与情绪帧（${res.sectors_written ?? 0} 个板块）`);
        void radarQuery.refetch();
      } else {
        toast.info("当前未写入新帧，请确认行情快照就绪");
      }
    } catch (err) {
      toast.error((err as Error).message || "采样失败");
    } finally {
      setCapturing(false);
    }
  };

  const playbook = radar?.decision_playbook;
  const fan = radar?.fan_rotation;
  const negWall = radar?.negative_feedback_wall;

  const stanceColorVar =
    playbook?.stance_level === "danger"
      ? "var(--color-danger)"
      : playbook?.stance_level === "ok"
        ? "var(--color-up)"
        : "var(--color-warn)";

  const activeWingRows = wingTab === "attack" ? radar?.attack_sectors || [] : radar?.retreat_sectors || [];
  const activeHotRows = hotTab === "surges" ? radar?.hot_rank_surges || [] : radar?.hot_rank_top || [];

  return (
    <div className="space-y-4">
      <PageHeader
        title="盘中联动雷达 · 进攻退潮与防诱多作战台"
        meta={
          radar
            ? `交易日：${radar.trade_date} · 时段：${formatSessionLabel(radar.session)} · 已采 ${radar.timeline_points_count} 帧 · 资金源：${radar.flow_source}`
            : "板块资金进攻/退潮方向 · 前排/中军/20cm/低位补涨同屏分时对比 · 实时决策指引"
        }
      >
        <form onSubmit={handleQuickLookup} className="inline-flex items-center gap-1">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2 h-3 w-3 -translate-y-1/2 text-faint" />
            <input
              type="text"
              value={quickQuery}
              onChange={(e) => setQuickQuery(e.target.value)}
              placeholder="搜个股/板块查防诱多…"
              className="input input-sm w-40 pl-6 text-xs"
            />
          </div>
          <Button type="submit" size="sm">
            诊断
          </Button>
        </form>
        <Button
          size="sm"
          onClick={() => void handleCaptureFrame()}
          disabled={capturing}
          title="立即采集一帧当前板块强弱与情绪温度落盘（盘后记录 15:00 收盘定格帧）"
        >
          <Camera className="h-3.5 w-3.5" />
          {capturing ? "采样中…" : "采样当前帧"}
        </Button>
        <AutoRefreshControl
          page="anomaly"
          session={radar?.session}
          updatedAt={radarQuery.dataUpdatedAt}
          isFetching={radarQuery.isFetching}
          onRefresh={() => {
            void radarQuery.refetch();
            void cockpitQuery.refetch();
          }}
        />
      </PageHeader>

      <DataState
        loading={radarQuery.isLoading && !radar}
        error={!radar ? radarQuery.error : null}
        onRetry={() => void radarQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {/* 顶部：场景化盘中实时决策指引（Playbook） + 电风扇轮动指数 + 跷跷板提示 */}
        {playbook && fan && (
          <section
            className="panel panel-hero overflow-hidden"
            style={{ borderLeftWidth: 3, borderLeftColor: stanceColorVar }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Radar className="h-4 w-4 text-accent" />
                <span
                  className="rounded-[2px] border px-2 py-0.5 text-xs font-semibold"
                  style={{ borderColor: stanceColorVar, color: stanceColorVar }}
                >
                  {playbook.stance}
                </span>
                <span className="text-xs font-medium text-fg-strong">{playbook.window_label}</span>
                <span className="tag num">建议总仓 ≤ {playbook.position_cap_pct}%</span>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-2xs">
                <span
                  className="rounded border px-2 py-0.5 font-medium"
                  style={{
                    borderColor:
                      fan.level === "danger"
                        ? "var(--color-danger)"
                        : fan.level === "warn"
                          ? "var(--color-warn)"
                          : "var(--color-ok)",
                    color:
                      fan.level === "danger"
                        ? "var(--color-danger)"
                        : fan.level === "warn"
                          ? "var(--color-warn)"
                          : "var(--color-ok)",
                  }}
                >
                  轮动强度：{fan.regime}（切换 {fan.leader_switches} 次 · Top3占成交{" "}
                  {fan.top3_amount_share_pct}%）
                </span>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-3">
              {playbook.actions.map((act, idx) => (
                <div key={`${act.tag}-${idx}`} className="bg-panel px-3.5 py-2 text-xs">
                  <span
                    className="mr-1.5 inline-block rounded px-1.5 py-0.5 text-2xs font-semibold"
                    style={{
                      color:
                        act.level === "danger"
                          ? "var(--color-danger)"
                          : act.level === "ok"
                            ? "var(--color-up)"
                            : act.level === "warn"
                              ? "var(--color-warn)"
                              : "var(--color-accent)",
                      backgroundColor: "var(--color-canvas)",
                    }}
                  >
                    {act.tag}
                  </span>
                  <span className="leading-relaxed text-fg">{act.text}</span>
                </div>
              ))}
            </div>

            {radar?.seesaw_pairs && radar.seesaw_pairs.length > 0 && (
              <div className="flex flex-wrap items-center gap-3 border-t border-line bg-canvas/70 px-3.5 py-1.5 text-2xs">
                <span className="inline-flex items-center gap-1 font-semibold text-accent">
                  <ArrowRightLeft className="h-3.5 w-3.5" />
                  实时资金跷跷板：
                </span>
                {radar.seesaw_pairs.slice(0, 2).map((sp, i) => (
                  <span key={i} className="text-muted">
                    {sp.note}
                  </span>
                ))}
              </div>
            )}
          </section>
        )}

        {/* 中段上：左 7 列全天板块强度分时赛跑 / 盘中情绪轨，右 5 列资金进攻 vs 退潮双翼榜 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <div className="xl:col-span-7">
            <Panel
              title={chartTab === "race" ? "全天板块强弱分时赛跑图" : "盘中情绪温度与炸板率微观分时"}
              meta={
                chartTab === "race"
                  ? "实线 = 资金进攻 Top5 · 虚线 = 资金退潮 Top3 · 看早盘主攻与午后切换"
                  : "交易时段每分钟实采 · 第一时间捕捉情绪拐点与炸板扩散"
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
                      onPickSector={(th) => {
                        setSelectedConcept(th);
                        setFocusSymbol("");
                      }}
                    />
                  ) : (
                    <IntradaySentimentMicroChart points={radar?.sentiment_intraday_curve || []} />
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
              <div className="max-h-[322px] overflow-y-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>板块 / 走势阶段</th>
                      <th className="text-right">涨幅 / 3m</th>
                      <th className="text-right">主力净流</th>
                      <th className="text-right">涨停/炸</th>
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
                            <td className="whitespace-nowrap">
                              <div className="flex items-center gap-1">
                                {wingTab === "attack" ? (
                                  <TrendingUp className="h-3 w-3 shrink-0 text-up" />
                                ) : (
                                  <TrendingDown className="h-3 w-3 shrink-0 text-down" />
                                )}
                                <span className="font-medium text-fg-strong">{row.theme}</span>
                              </div>
                              <div className="text-2xs text-faint">
                                {row.phase_tag} · 红盘 {row.up_ratio_pct.toFixed(0)}%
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
                            <td className="whitespace-nowrap text-xs">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  if (row.leader_symbol) {
                                    setSelectedConcept(row.theme);
                                    setFocusSymbol(row.leader_symbol);
                                  }
                                }}
                                className="text-left hover:text-accent"
                              >
                                <div className="text-fg">{row.leader_name}</div>
                                <div className={`num text-2xs ${trendClass(row.leader_pct)}`}>
                                  {formatPct(row.leader_pct)}
                                </div>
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
            )}
          </DataState>
        </section>

        {/* 底部三宫格：负反馈监控墙 + 全网人气飙升榜 + 集合竞价板块开盘定调矩阵 */}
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
              <div className="max-h-[300px] overflow-y-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>负反馈锚</th>
                      <th>风险标签</th>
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
                          <td className="whitespace-nowrap">
                            <div className="font-medium text-fg-strong">{it.name}</div>
                            <div className="text-2xs text-faint">{it.theme}</div>
                          </td>
                          <td>
                            <span
                              className="tag text-2xs"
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
              <div className="max-h-[300px] overflow-x-hidden overflow-y-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th className="w-14">排名</th>
                      <th>标的</th>
                      <th className="text-right">涨幅</th>
                      <th className="w-10 text-right">K线</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeHotRows.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-8 text-center text-xs text-faint">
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
                          <td className="num whitespace-nowrap">
                            <span className="font-semibold text-accent">#{h.rank}</span>
                            {h.rank_change > 0 && (
                              <span className="ml-1 text-2xs text-up">↑{h.rank_change}</span>
                            )}
                          </td>
                          <td className="whitespace-nowrap">
                            <div className="font-medium text-fg-strong">{h.name}</div>
                            <div className="text-2xs text-faint">
                              {h.symbol} {h.theme ? `· ${h.theme}` : ""}
                            </div>
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(h.pct_chg)}`}>
                            {formatPct(h.pct_chg)}
                          </td>
                          <td className="text-right" onClick={(e) => e.stopPropagation()}>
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
              <div className="max-h-[300px] overflow-y-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>主线板块</th>
                      <th className="text-right">均开%</th>
                      <th className="text-right">一字/高开/核</th>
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
                          <td className="whitespace-nowrap">
                            <div className="font-medium text-fg-strong">{row.theme}</div>
                            <div className="text-2xs text-faint">
                              {row.leader_name} ({formatPct(row.leader_open_pct)})
                            </div>
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(row.avg_open_pct)}`}>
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
                            <span className="tag text-2xs">{row.stance}</span>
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
      </DataState>
    </div>
  );
}
