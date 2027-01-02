import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "../../lib/queryKeys";
import { api } from "../../lib/api";
import { refreshWatchlistAfterWrite } from "../../lib/queryClient";
import { toast } from "../../stores/toast";

interface EtfRotationItem {
  symbol: string;
  name: string;
  asset_class: string;
  is_cross_border: boolean;
  available: boolean;
  price: number | null;
  pct_chg: number | null;
  ref_nav: number | null;
  nav_time?: string;
  premium_pct: number | null;
  premium_tag: string;
  momentum_score: number | null;
  annualized_return_pct: number | null;
  r2: number | null;
  ret_5d_pct: number | null;
  ret_20d_pct: number | null;
  vol_20d_pct: number | null;
  above_ma20: boolean | null;
  rsrs_slope: number | null;
  timing_state: string;
  macro_fit?: "tailwind" | "neutral" | "headwind" | string;
  macro_badge?: string;
  macro_reason?: string;
}

interface EtfMacroOverlay {
  available: boolean;
  as_of?: string;
  quadrant_code?: string;
  quadrant_label?: string;
  liquidity_signal?: string;
  dollar_smile_zone?: string;
  dollar_smile_label?: string;
  open_rai_score?: number | null;
  real_10y_tips?: number | null;
  favored_assets?: string[];
  black_swan_count?: number;
  resonance_picks?: Array<{
    symbol: string;
    name: string;
    macro_badge: string;
    momentum_score: number | null;
  }>;
}

interface EtfRotationResult {
  as_of: string;
  lookback_days: number;
  regime: string;
  allocation_hint: string;
  macro_overlay?: EtfMacroOverlay;
  top_picks: Array<{
    symbol: string;
    name: string;
    asset_class: string;
    momentum_score: number | null;
    r2: number | null;
    timing_state: string;
    macro_fit?: string;
    macro_badge?: string;
  }>;
  cross_border_alerts: Array<{
    symbol: string;
    name: string;
    price: number | null;
    ref_nav: number | null;
    premium_pct: number | null;
    premium_tag: string;
  }>;
  items: EtfRotationItem[];
}

interface ConvertibleBondItem {
  symbol: string;
  name: string;
  price: number;
  convert_value: number | null;
  premium_rate_pct: number;
  double_low: number;
  stock_symbol: string;
  stock_name: string;
  stock_price: number | null;
  remain_scale_yi: number | null;
  rating: string;
  expire_date: string;
  redeem_risk_level: string;
  redeem_reason: string;
}

interface ConvertibleBondRadarResult {
  as_of: string;
  available: boolean;
  source_status?: string;
  total_bonds: number;
  median_price: number | null;
  median_premium_pct: number | null;
  median_double_low: number | null;
  double_low_top: ConvertibleBondItem[];
  redeem_alerts: ConvertibleBondItem[];
  downward_revision_watch: ConvertibleBondItem[];
  high_beta_t0: ConvertibleBondItem[];
}

export { type EtfRotationItem, type EtfMacroOverlay, type EtfRotationResult, type ConvertibleBondItem, type ConvertibleBondRadarResult };

export function useMultiAssetToolboxPanelState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [subTool, setSubTool] = useState<"etf" | "cb">("etf");
  const [lookback, setLookback] = useState<"20" | "25" | "40">("25");
  const [etfClassFilter, setEtfClassFilter] = useState<string>("ALL");
  const [cbTab, setCbTab] = useState<"double_low" | "redeem" | "downward" | "t0">("double_low");
  const [maxDl, setMaxDl] = useState<"125" | "135" | "150">("135");
  const [cbKeyword, setCbKeyword] = useState("");
  const [cbSort, setCbSort] = useState<"default" | "double_low" | "price" | "premium" | "scale">("default");
  const [addingSym, setAddingSym] = useState<string>("");

  const handleQuickAddWatchlist = async (
    e: React.MouseEvent,
    sym: string,
    labelName: string,
    groupName: string
  ) => {
    e.stopPropagation();
    if (!sym || addingSym) return;
    setAddingSym(sym);
    try {
      await api.addWatchlist({ symbol: sym, name: labelName, group_name: groupName });
      void refreshWatchlistAfterWrite(queryClient);
      toast.ok(`已将 ${labelName} (${sym}) 加入自选分组「${groupName}」`);
    } catch (err) {
      toast.info((err as Error).message || "该标的可能已在自选中");
    } finally {
      setAddingSym("");
    }
  };

  const etfQuery = useQuery({
    queryKey: queryKeys.dataTool("get_etf_momentum_rotation", lookback),
    enabled: subTool === "etf",
    placeholderData: keepPreviousData,
    staleTime: 120_000,
    queryFn: async ({ signal, queryKey: [, tool] }) => {
      const res = await api.invokeDataTool(
        tool,
        { lookback_days: Number(lookback), top_n: 3 },
        { signal }
      );
      if (!res.ok) throw new Error(res.error || "全天候 ETF 动量插件调用失败");
      return res.data as unknown as EtfRotationResult;
    },
  });

  const cbQuery = useQuery({
    queryKey: queryKeys.dataTool("get_convertible_bond_radar", maxDl),
    enabled: subTool === "cb",
    placeholderData: keepPreviousData,
    staleTime: 180_000,
    retry: 0,
    queryFn: async ({ signal, queryKey: [, tool] }) => {
      // 给易限流的东财可转债公共接口增加 12 秒前端熔断超时，避免无限停留在灰色骨架屏
      const controller = new AbortController();
      const onParentAbort = () => controller.abort();
      signal?.addEventListener("abort", onParentAbort, { once: true });
      const timer = window.setTimeout(() => controller.abort(), 12_000);
      try {
        const res = await api.invokeDataTool(
          tool,
          { max_double_low: Number(maxDl), limit: 25 },
          { signal: controller.signal }
        );
        if (!res.ok) throw new Error(res.error || "可转债雷达插件调用失败");
        return res.data as unknown as ConvertibleBondRadarResult;
      } catch (err) {
        if (controller.signal.aborted && !signal?.aborted) {
          throw new Error(
            "东财可转债公共接口超时未响应（可能已触发限流熔断），请稍后重试或前往「系统设置」重置熔断器"
          );
        }
        throw err;
      } finally {
        window.clearTimeout(timer);
        signal?.removeEventListener("abort", onParentAbort);
      }
    },
  });

  const etfData = etfQuery.data;
  const cbData = cbQuery.data;

  const filteredEtfItems = useMemo(() => {
    const raw = etfData?.items || [];
    if (etfClassFilter === "ALL") return raw;
    if (etfClassFilter === "防御") {
      return raw.filter((x) => ["红利防御", "避险商品", "利率防御"].includes(x.asset_class));
    }
    if (etfClassFilter === "跨境") {
      return raw.filter((x) => x.is_cross_border);
    }
    return raw.filter((x) => x.asset_class === etfClassFilter);
  }, [etfData, etfClassFilter]);

  const activeCbRows: ConvertibleBondItem[] = useMemo(() => {
    const raw: ConvertibleBondItem[] = !cbData
      ? []
      : cbTab === "double_low"
        ? cbData.double_low_top
        : cbTab === "redeem"
          ? cbData.redeem_alerts
          : cbTab === "downward"
            ? cbData.downward_revision_watch
            : cbData.high_beta_t0;
    const kw = cbKeyword.trim().toLowerCase();
    const filtered = kw
      ? raw.filter(
          (b) =>
            b.name.toLowerCase().includes(kw) ||
            b.symbol.toLowerCase().includes(kw) ||
            b.stock_name.toLowerCase().includes(kw) ||
            b.stock_symbol.toLowerCase().includes(kw)
        )
      : raw;
    if (cbSort === "default") return filtered;
    const copy = [...filtered];
    if (cbSort === "double_low") copy.sort((a, b) => a.double_low - b.double_low);
    else if (cbSort === "price") copy.sort((a, b) => a.price - b.price);
    else if (cbSort === "premium") copy.sort((a, b) => a.premium_rate_pct - b.premium_rate_pct);
    else if (cbSort === "scale") {
      copy.sort((a, b) => (a.remain_scale_yi ?? 9999) - (b.remain_scale_yi ?? 9999));
    }
    return copy;
  }, [cbData, cbTab, cbKeyword, cbSort]);
  return { navigate, subTool, setSubTool, lookback, setLookback, etfClassFilter, setEtfClassFilter,
    cbTab, setCbTab, maxDl, setMaxDl, cbKeyword, setCbKeyword, cbSort, setCbSort, addingSym,
    handleQuickAddWatchlist, etfQuery, cbQuery, etfData, cbData, filteredEtfItems, activeCbRows,
  } as const;
}
