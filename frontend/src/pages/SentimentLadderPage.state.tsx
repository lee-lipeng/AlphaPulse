import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { useQuickPeek } from "../stores/quickPeek";
import { toast } from "../stores/toast";
import { useTableSort } from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { buildChartTooltip, getDynamicChartPalette } from "../lib/chartTheme";
import type { SentimentHistoryPoint, SentimentLadderResponse } from "../types/market";

type LimitUpRow = SentimentLadderResponse["pools"]["limit_up"][number];
type BrokenRow = SentimentLadderResponse["pools"]["broken"][number];
type PrevLimitUpRow = SentimentLadderResponse["pools"]["prev_limit_up"][number];
type LimitDownRow = SentimentLadderResponse["pools"]["limit_down"][number];

type PoolTab = "limit_up" | "broken" | "prev_limit_up" | "limit_down" | "big_noodle";
const LADDER_FOLD_LIMIT = 12;

function SentimentHistoryChart({ history }: { history: SentimentHistoryPoint[] }) {
  const domRef = useEChart(
    (t) => {
      if (history.length === 0) return null;
      const p = getDynamicChartPalette(t);
      return {
        backgroundColor: "transparent",
        tooltip: buildChartTooltip({
          formatter: (params: unknown) => {
            const list = params as Array<{ dataIndex: number }>;
            if (!list?.length) return "";
            const pt = history[list[0].dataIndex];
            if (!pt) return "";
            const sign = pt.index_pct_chg > 0 ? "+" : "";
            return `${pt.trade_date} [${pt.stage}]<br/>情绪温度: <b>${pt.score}</b> 分<br/>涨停/跌停: ${pt.limit_up_count} / ${pt.limit_down_count}<br/>上证涨跌: ${sign}${pt.index_pct_chg.toFixed(2)}%`;
          },
        }),
        legend: {
          top: 0,
          left: 4,
          textStyle: { color: t.muted, fontSize: 11 },
          itemWidth: 14,
          itemHeight: 8,
        },
        grid: { left: 36, right: 44, top: 30, bottom: 26 },
        xAxis: {
          type: "category",
          data: history.map((h) => h.trade_date.slice(5)),
          axisLine: { lineStyle: { color: t.line } },
          axisTick: { show: false },
          axisLabel: { color: t.muted, fontSize: 10 },
        },
        yAxis: [
          {
            type: "value",
            min: 0,
            max: 105,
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
            name: "情绪得分",
            type: "line",
            yAxisIndex: 0,
            smooth: 0.25,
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
            data: history.map((h) => h.score),
          },
          {
            name: "上证涨跌",
            type: "bar",
            yAxisIndex: 1,
            barMaxWidth: 12,
            data: history.map((h) => ({
              value: h.index_pct_chg,
              itemStyle: {
                color: h.index_pct_chg >= 0 ? p.upBarSoft : p.downBarSoft,
              },
            })),
          },
        ],
      };
    },
    [history]
  );

  return <div ref={domRef} className="h-[260px] w-full" />;
}

export { type LimitUpRow, type BrokenRow, type PrevLimitUpRow, type LimitDownRow, type PoolTab, LADDER_FOLD_LIMIT, SentimentHistoryChart };

export function useSentimentLadderPageState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const [searchParams] = useSearchParams();
  const initialTheme = searchParams.get("theme") || "";
  const [poolTab, setPoolTab] = useState<PoolTab>("limit_up");
  const openPeek = useQuickPeek((s) => s.openPeek);
  const [ladderView, setLadderView] = useState<"ladder" | "matrix">("ladder");
  const [ladderSort, setLadderSort] = useState<"seal" | "first_seal" | "theme">("seal");
  const [excludeSt, setExcludeSt] = useState(true);
  const [redlineSymbol, setRedlineSymbol] = useState<string | null>(null);
  const [expandedLevels, setExpandedLevels] = useState<Record<number, boolean>>({});
  const [poolSearch, setPoolSearch] = useState(initialTheme);
  const [onlyMultiBoard, setOnlyMultiBoard] = useState(false);
  const [poolPage, setPoolPage] = useState(1);
  const POOL_PAGE_SIZE = 50;

  useEffect(() => {
    const t = searchParams.get("theme");
    if (t) {
      setPoolSearch(t);
      setPoolTab("limit_up");
      setPoolPage(1);
    }
  }, [searchParams]);

  const policy = useRefreshPolicy("sentiment");
  const ladderQuery = useQuery({
    queryKey: ["sentiment-ladder", excludeSt],
    queryFn: ({ signal }) => api.getSentimentLadder({ signal }, excludeSt),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const [syncing, setSyncing] = useState(false);
  const refreshLadder = async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      const data = await api.getSentimentLadder(undefined, excludeSt, true);
      queryClient.setQueryData(["sentiment-ladder", excludeSt], data);
    } catch (err) {
      toast.error((err as Error).message || "刷新情绪数据失败");
    } finally {
      setSyncing(false);
    }
  };

  const handleQuickPlan = async (sym: string, name: string, theme: string, role: string) => {
    try {
      await api.upsertBattlePlan({
        symbol: sym,
        name,
        theme,
        role,
        entry_trigger: "竞价承接达预期/分歧转一致关注",
      });
      await queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      toast.ok(`已将 ${name} 加入次日作战计划单`);
    } catch (err) {
      toast.error((err as Error).message || "加入作战计划失败");
    }
  };

  const lhbSeatsQuery = useQuery({
    queryKey: ["lhb-seat-profiles"],
    queryFn: ({ signal }) => api.getLhbSeatProfiles(undefined, { signal }),
    staleTime: 180_000,
    placeholderData: keepPreviousData,
  });

  const lhbProfileMap = useMemo(() => {
    const m = new Map<string, (typeof lhbSeatsQuery.data extends { profiles: infer P } | undefined ? P : never)[number]>();
    for (const p of lhbSeatsQuery.data?.profiles || []) {
      m.set(p.symbol, p);
    }
    return m;
  }, [lhbSeatsQuery.data]);

  const data = ladderQuery.data;

  const toggleLevelExpand = (level: number) => {
    setExpandedLevels((prev) => ({ ...prev, [level]: !prev[level] }));
  };

  const limitUpSort = useTableSort<
    LimitUpRow,
    "boards" | "first_seal" | "seal_amount" | "turnover" | "amount"
  >(
    data?.pools.limit_up || [],
    useMemo(
      () => ({
        boards: (r) => r.continuous_boards,
        first_seal: (r) => r.first_seal_time,
        seal_amount: (r) => r.seal_amount,
        turnover: (r) => r.turnover_rate,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-limit-up"
  );

  const brokenSort = useTableSort<
    BrokenRow,
    "price" | "pct_chg" | "high_pct" | "pullback" | "amount"
  >(
    data?.pools.broken || [],
    useMemo(
      () => ({
        price: (r) => r.price,
        pct_chg: (r) => r.pct_chg,
        high_pct: (r) => r.high_pct,
        pullback: (r) => r.pullback_pct,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-broken"
  );

  const prevLuSort = useTableSort<
    PrevLimitUpRow,
    "open_prem" | "current_pct" | "price" | "amount"
  >(
    data?.pools.prev_limit_up || [],
    useMemo(
      () => ({
        open_prem: (r) => r.open_premium_pct,
        current_pct: (r) => r.current_pct,
        price: (r) => r.price,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-prev-lu"
  );

  const limitDownSort = useTableSort<
    LimitDownRow,
    "price" | "pct_chg" | "pullback" | "amount"
  >(
    data?.pools.limit_down || [],
    useMemo(
      () => ({
        price: (r) => r.price,
        pct_chg: (r) => r.pct_chg,
        pullback: (r) => r.pullback_pct,
        amount: (r) => r.amount,
      }),
      []
    ),
    null,
    "desc",
    "sentiment-limit-down"
  );

  const maxSealAmount = useMemo(
    () => Math.max(1, ...(data?.pools.limit_up || []).map((r) => r.seal_amount || 0)),
    [data?.pools.limit_up]
  );

  const s = data?.sentiment;
  return { navigate, openLinkage, poolTab, setPoolTab, openPeek, ladderView, setLadderView, ladderSort,
    setLadderSort, excludeSt, setExcludeSt, redlineSymbol, setRedlineSymbol, expandedLevels,
    poolSearch, setPoolSearch, onlyMultiBoard, setOnlyMultiBoard, poolPage, setPoolPage,
    POOL_PAGE_SIZE, ladderQuery, syncing, refreshLadder, handleQuickPlan, lhbProfileMap, data, toggleLevelExpand,
    limitUpSort, brokenSort, prevLuSort, limitDownSort, maxSealAmount, s,
  } as const;
}
