import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useTableSort } from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import { computeSessionCountdown } from "../lib/format";
import type { AuctionCurvePoint, AuctionStockItem } from "../types/market";

type TabKey = "volume_burst" | "weak_to_strong" | "rush_buy" | "nuclear_drop";
type AuctionSortField = "open_pct" | "slope" | "ratio_prev" | "auction_amount" | "current_pct";

/** 独立 1s 倒计时叶组件：隔离竞价每秒重绘，避免整张集合竞价大表每秒重渲染 */
function AuctionCountdownBadge({ session }: { session: string }) {
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (!session.startsWith("auction") && session !== "pre_market") return;
    const t = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [session]);

  const countdown = computeSessionCountdown(session, nowMs);
  if (!countdown) return null;
  return (
    <span className="num rounded-xs border border-accent bg-accent-deep px-2 py-0.5 text-xs font-medium text-accent-strong">
      {countdown.label}
    </span>
  );
}

function AuctionCurveEChart({ points }: { points: AuctionCurvePoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (points.length === 0) return null;
      const p = getDynamicChartPalette(t);
      const times = points.map((pt) => pt.tick_time);
      const mark0920 = times.find((tm) => tm >= "09:20:00");
      return {
        backgroundColor: "transparent",
        animation: false,
        tooltip: buildChartTooltip({
          trigger: "axis",
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number }>;
            const pt = list?.length ? points[list[0].dataIndex] : undefined;
            if (!pt) return "";
            return `<div style="font-size:11px;font-family:${t.fontMono};">
              <b>${pt.tick_time}</b> · 撮合价 ${pt.price.toFixed(2)} (${pt.open_pct >= 0 ? "+" : ""}${pt.open_pct.toFixed(2)}%)<br/>
              买一/卖一: ${Math.round(pt.bid1_vol)} / ${Math.round(pt.ask1_vol)} 手<br/>
              未匹配买/卖: <span style="color:${t.up}">${Math.round(pt.unmatched_bid_vol)}</span> / <span style="color:${t.down}">${Math.round(pt.unmatched_ask_vol)}</span> 手
            </div>`;
          },
        }),
        legend: {
          top: 0,
          left: 4,
          textStyle: { color: t.muted, fontSize: 11 },
        },
        grid: { left: 46, right: 52, top: 30, bottom: 24 },
        xAxis: {
          type: "category",
          data: times,
          axisLine: { lineStyle: { color: t.line } },
          axisLabel: { color: t.faint, fontSize: 10, fontFamily: t.fontMono },
        },
        yAxis: [
          {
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
          {
            type: "value",
            axisLabel: {
              color: t.faint,
              fontSize: 10,
              fontFamily: t.fontMono,
              formatter: (v: number) => `${Math.abs(Math.round(v))}手`,
            },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "竞价匹配涨幅%",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.15,
            showSymbol: points.length <= 12,
            symbolSize: 5,
            lineStyle: { color: t.accent, width: 2 },
            itemStyle: { color: t.accent },
            markLine: mark0920
              ? {
                  silent: true,
                  symbol: "none",
                  lineStyle: { color: t.danger, type: "dashed", width: 1.5 },
                  label: {
                    show: true,
                    formatter: "09:20 禁撤红线",
                    color: t.danger,
                    fontSize: 10,
                    position: "insideEndTop",
                  },
                  data: [{ xAxis: mark0920 }],
                }
              : undefined,
            data: points.map((pt) => pt.open_pct),
          },
          {
            name: "未匹配买单(手)",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 10,
            itemStyle: { color: p.upBarSoft },
            data: points.map((pt) => pt.unmatched_bid_vol || 0),
          },
          {
            name: "未匹配卖单(手)",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 10,
            itemStyle: { color: p.downBarSoft },
            data: points.map((pt) => -(pt.unmatched_ask_vol || 0)),
          },
        ],
      };
    },
    [points]
  );

  return <div ref={domRef} className="h-[220px] w-full" />;
}

/** 表格行内迷你竞价轨迹微图：直观刻画 09:19试盘 → 09:25定盘 → 现价承接走势 */
function AuctionMiniTrajectory({
  p0919,
  p0925,
  pNow,
}: {
  p0919?: number | null;
  p0925: number;
  pNow?: number | null;
}) {
  const pts: number[] = [];
  if (p0919 != null && Number.isFinite(p0919)) pts.push(p0919);
  pts.push(p0925);
  if (pNow != null && Number.isFinite(pNow)) pts.push(pNow);
  if (pts.length < 2) return null;

  const w = 44;
  const h = 16;
  const minV = Math.min(0, ...pts) - 0.5;
  const maxV = Math.max(0, ...pts) + 0.5;
  const span = Math.max(1, maxV - minV);
  const toY = (v: number) => 2 + ((maxV - v) / span) * (h - 4);
  const zeroY = toY(0);
  const coords = pts.map((v, i) => ({
    x: 2 + (i / (pts.length - 1)) * (w - 4),
    y: toY(v),
  }));
  const d = coords.map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const endUp = pts[pts.length - 1] >= pts[0];
  const color = endUp ? "var(--color-up)" : "var(--color-down)";

  return (
    <svg
      width={w}
      height={h}
      viewBox={`0 0 ${w} ${h}`}
      className="inline-block shrink-0 align-middle"
      aria-hidden="true"
    >
      <line
        x1={0}
        y1={zeroY}
        x2={w}
        y2={zeroY}
        stroke="var(--color-line-strong)"
        strokeWidth="0.8"
        strokeDasharray="2 1.5"
      />
      <path d={d} fill="none" stroke={color} strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
      {coords.map((c, i) => (
        <circle key={i} cx={c.x} cy={c.y} r={i === coords.length - 1 ? 1.8 : 1.2} fill={color} />
      ))}
    </svg>
  );
}

export { type TabKey, type AuctionSortField, AuctionCountdownBadge, AuctionCurveEChart, AuctionMiniTrajectory };

export function useAuctionPageState() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<TabKey>("volume_burst");
  const [selectedSector, setSelectedSector] = useState<string | null>(null);
  const [freshSymbols, setFreshSymbols] = useState<Set<string>>(new Set());
  const [curveTarget, setCurveTarget] = useState<{ symbol: string; name: string } | null>(null);
  const prevSymbolsRef = useRef<Set<string> | null>(null);

  const prelimPolicy = useRefreshPolicy("auction");
  const auctionQuery = useQuery({
    queryKey: ["auction-analysis"],
    queryFn: ({ signal }) => api.getAuctionAnalysis({ signal }),
    refetchInterval: prelimPolicy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const curveQuery = useQuery({
    queryKey: ["auction-curve", curveTarget?.symbol, auctionQuery.data?.trade_date],
    queryFn: ({ signal }) =>
      api.getAuctionCurve(curveTarget!.symbol, auctionQuery.data?.trade_date, { signal }),
    enabled: Boolean(curveTarget?.symbol),
    refetchInterval: prelimPolicy.intervalMs,
  });

  const data = auctionQuery.data;
  const session = data?.session || "closed";

  const rawRows = data?.tabs[tab] || [];
  const rows = useMemo(() => {
    if (!selectedSector) return rawRows;
    const kw = selectedSector.toLowerCase();
    return rawRows.filter(
      (r) =>
        (r.theme || "").toLowerCase().includes(kw) ||
        kw.includes((r.theme || "").toLowerCase())
    );
  }, [rawRows, selectedSector]);
  const bm = data?.benchmark;

  // 识别盘中轮询新上榜标的并保持 5 秒「新」角标提示
  useEffect(() => {
    if (!data) return;
    const allCurrent = new Set<string>();
    Object.values(data.tabs).forEach((list) => list.forEach((item) => allCurrent.add(item.symbol)));
    if (prevSymbolsRef.current === null) {
      prevSymbolsRef.current = allCurrent;
      return;
    }
    const added = new Set<string>();
    for (const sym of allCurrent) {
      if (!prevSymbolsRef.current.has(sym)) added.add(sym);
    }
    prevSymbolsRef.current = allCurrent;
    if (added.size > 0) {
      setFreshSymbols(added);
      const timer = window.setTimeout(() => setFreshSymbols(new Set()), 5000);
      return () => window.clearTimeout(timer);
    }
  }, [data]);

  const extractors = useMemo<
    Record<AuctionSortField, (r: AuctionStockItem) => number | null | undefined>
  >(
    () => ({
      open_pct: (r) => r.open_pct_0925,
      slope: (r) => r.phase2_slope,
      ratio_prev: (r) => r.auction_ratio_prev,
      auction_amount: (r) => r.auction_amount,
      current_pct: (r) => r.current_pct,
    }),
    []
  );

  const { sortedRows, sortKey, sortDir, toggleSort } = useTableSort(
    rows,
    extractors,
    null,
    "desc",
    `auction-${tab}`
  );

  const maxRatioPrev = useMemo(
    () => Math.max(1, ...rows.map((r) => r.auction_ratio_prev || 0)),
    [rows]
  );
  return { navigate, tab, setTab, selectedSector, setSelectedSector, freshSymbols, curveTarget, setCurveTarget,
    auctionQuery, curveQuery, data, session, bm, sortedRows, sortKey, sortDir, toggleSort,
    maxRatioPrev,
  } as const;
}
