/**
 * 全天候多资产插件工具箱面板（MultiAssetToolboxPanel）：
 * 直接通过统一开放工具网关 `/api/v1/tools/{name}/invoke` 驱动两个官方插件：
 * 1. `get_etf_momentum_rotation` —— 全天候 ETF 动量轮动（对数斜率×R² + RSRS 择时 + 跨境溢价风险）
 * 2. `get_convertible_bond_radar` —— 可转债双低排行 / 强赎红灯 / 下修博弈 / 高弹性 T+0 联动
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Compass, Globe, Layers, RefreshCw, Search, ShieldAlert, Star } from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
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

export function MultiAssetToolboxPanel() {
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
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将 ${labelName} (${sym}) 加入自选分组「${groupName}」`);
    } catch (err) {
      toast.info((err as Error).message || "该标的可能已在自选中");
    } finally {
      setAddingSym("");
    }
  };

  const etfQuery = useQuery({
    queryKey: ["plugin-etf-rotation", lookback],
    enabled: subTool === "etf",
    placeholderData: keepPreviousData,
    staleTime: 120_000,
    queryFn: async ({ signal }) => {
      const res = await api.invokeDataTool(
        "get_etf_momentum_rotation",
        { lookback_days: Number(lookback), top_n: 3 },
        { signal }
      );
      if (!res.ok) throw new Error(res.error || "全天候 ETF 动量插件调用失败");
      return res.data as unknown as EtfRotationResult;
    },
  });

  const cbQuery = useQuery({
    queryKey: ["plugin-cb-radar", maxDl],
    enabled: subTool === "cb",
    placeholderData: keepPreviousData,
    staleTime: 180_000,
    queryFn: async ({ signal }) => {
      const res = await api.invokeDataTool(
        "get_convertible_bond_radar",
        { max_double_low: Number(maxDl), limit: 25 },
        { signal }
      );
      if (!res.ok) throw new Error(res.error || "可转债雷达插件调用失败");
      return res.data as unknown as ConvertibleBondRadarResult;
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

      {subTool === "etf" && (
        <DataState
          loading={etfQuery.isLoading && !etfData}
          error={!etfData ? etfQuery.error : null}
          onRetry={() => void etfQuery.refetch()}
          skeleton={<SkeletonTable rows={8} cols={8} />}
        >
          {etfData && (
            <div className="space-y-3">
              {/* 顶部轮动状态与跨境溢价告警条 */}
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
                <div className="panel p-3 lg:col-span-8">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-fg-strong">
                      <Compass className="h-4 w-4 text-accent" />
                      {etfData.regime}
                    </span>
                    <span className="num text-2xs text-faint">
                      插件 `get_etf_momentum_rotation` · {etfData.as_of}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed text-fg">{etfData.allocation_hint}</p>
                  {etfData.top_picks.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {etfData.top_picks.map((p, idx) => (
                        <button
                          key={p.symbol}
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(p.symbol)}`)}
                          className="inline-flex items-center gap-1.5 rounded-[3px] border border-accent/40 bg-accent/10 px-2 py-1 text-xs text-fg-strong transition-colors hover:border-accent"
                        >
                          <span className="num font-semibold text-accent">#{idx + 1}</span>
                          <span>{p.name}</span>
                          {p.macro_badge && (
                            <span
                              className={`rounded-[2px] px-1 py-0.5 text-[10px] font-medium ${
                                p.macro_fit === "tailwind"
                                  ? "bg-up/15 text-up"
                                  : p.macro_fit === "headwind"
                                    ? "bg-down/15 text-down"
                                    : "bg-surface text-muted"
                              }`}
                            >
                              {p.macro_badge}
                            </span>
                          )}
                          <span className="num text-2xs text-muted">
                            动量 {p.momentum_score != null ? p.momentum_score.toFixed(1) : "—"} · R²{" "}
                            {p.r2 != null ? p.r2.toFixed(2) : "—"}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="panel p-3 lg:col-span-4">
                  <div className="inline-flex items-center gap-1.5 text-xs font-medium text-fg-strong">
                    <AlertTriangle className="h-3.5 w-3.5 text-warn" />
                    跨境 ETF 溢价风险监控
                  </div>
                  {etfData.cross_border_alerts.length === 0 ? (
                    <div className="mt-2 text-2xs leading-relaxed text-muted">
                      当前纳指/标普/恒生互联等跨境 ETF 未检测到 ≥2% 显著高溢价（或净值估值暂未披露）。
                    </div>
                  ) : (
                    <div className="mt-2 space-y-1.5">
                      {etfData.cross_border_alerts.map((a) => (
                        <div
                          key={a.symbol}
                          className="flex items-center justify-between rounded-[3px] border border-warn/40 bg-canvas px-2 py-1 text-2xs"
                        >
                          <span className="font-medium text-fg-strong">{a.name}</span>
                          <span className="num font-semibold text-warn">
                            溢价 +{a.premium_pct?.toFixed(2)}% ({a.premium_tag})
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {/* Phase 3: 全球宏观象限 Top-Down × ETF 动量 Bottom-Up 双共振横幅 */}
              {etfData.macro_overlay?.available && (
                <div className="panel flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-fg-strong">
                      <Globe className="h-3.5 w-3.5 text-accent" />
                      全球宏观象限共振
                    </span>
                    <span className="rounded-[2px] border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-2xs font-medium text-accent">
                      {(etfData.macro_overlay.quadrant_label || "").split("（")[0]}
                    </span>
                    {etfData.macro_overlay.real_10y_tips != null && (
                      <span className="num text-2xs text-muted">
                        10Y TIPS {etfData.macro_overlay.real_10y_tips.toFixed(2)}%
                      </span>
                    )}
                    {etfData.macro_overlay.open_rai_score != null && (
                      <span className="num text-2xs text-muted">
                        Open-RAI {etfData.macro_overlay.open_rai_score > 0 ? "+" : ""}
                        {etfData.macro_overlay.open_rai_score.toFixed(2)}
                      </span>
                    )}
                    {(etfData.macro_overlay.resonance_picks?.length ?? 0) > 0 ? (
                      <span className="text-2xs text-up">
                        宏观×动量双共振：
                        {etfData.macro_overlay.resonance_picks!.map((r) => r.name).join(" · ")}
                      </span>
                    ) : (
                      <span className="text-2xs text-muted">
                        象限占优：{(etfData.macro_overlay.favored_assets || []).join(" · ")}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => navigate("/global-macro")}
                    className="inline-flex items-center gap-1 text-2xs text-accent hover:underline"
                  >
                    查看全球宏观终端
                    <ArrowRight className="h-3 w-3" />
                  </button>
                </div>
              )}

              {/* 17 只全天候 ETF 排行表 */}
              <Panel
                title="全天候多资产 ETF 动量评分榜（对数斜率 × R² · RSRS / MA20 择时）"
                meta="公式：年化回归斜率 × R² × 100；剔除高波动毛刺，兼顾宽基、红利、行业、黄金、国债与跨境全球"
                actions={
                  <Segmented
                    size="sm"
                    ariaLabel="ETF 资产类别筛选"
                    value={etfClassFilter}
                    onChange={setEtfClassFilter}
                    options={[
                      { value: "ALL", label: "全部" },
                      { value: "A股宽基", label: "A股宽基" },
                      { value: "成长主线", label: "行业成长" },
                      { value: "防御", label: "红利/黄金/国债" },
                      { value: "跨境", label: "跨境全球" },
                    ]}
                  />
                }
              >
                <div className="overflow-x-auto">
                  <table className="dt">
                    <thead>
                      <tr>
                        <th>标的 / 类别</th>
                        <th className="text-right">现价 / 今日</th>
                        <th className="text-right">动量分 (斜率×R²)</th>
                        <th className="text-right">趋势平滑 R²</th>
                        <th className="text-right">5日 / 20日</th>
                        <th className="text-right">20日波动率</th>
                        <th className="text-right">RSRS斜率</th>
                        <th className="text-right">跨境溢价</th>
                        <th>择时状态</th>
                        <th className="text-right">自选</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredEtfItems.map((it) => (
                        <tr
                          key={it.symbol}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(it.symbol)}`)
                          )}
                          className="group cursor-pointer"
                        >
                          <td className="whitespace-nowrap">
                            <div className="relative flex items-center gap-2">
                              <div>
                                <div className="flex items-center gap-1.5">
                                  <span className="font-medium text-fg-strong">{it.name}</span>
                                  <span className="num text-2xs text-faint">{it.symbol}</span>
                                  {it.macro_badge && (
                                    <span
                                      title={it.macro_reason || it.macro_badge}
                                      className={`rounded-[2px] px-1.5 py-0.5 text-[10px] font-medium ${
                                        it.macro_fit === "tailwind"
                                          ? "bg-up/15 text-up"
                                          : it.macro_fit === "headwind"
                                            ? "bg-down/15 text-down"
                                            : "bg-surface text-muted"
                                      }`}
                                    >
                                      {it.macro_badge}
                                    </span>
                                  )}
                                </div>
                                <div className="text-2xs text-muted">{it.asset_class}</div>
                              </div>
                              <QuickSymActions symbol={it.symbol} overlay />
                            </div>
                          </td>
                          <td className="num whitespace-nowrap text-right">
                            <div className="text-fg-strong">
                              {it.price != null ? it.price.toFixed(3) : "—"}
                            </div>
                            <div className={`text-2xs ${trendClass(it.pct_chg)}`}>
                              {it.pct_chg != null ? formatPct(it.pct_chg) : "—"}
                            </div>
                          </td>
                          <td
                            className={`num text-right font-semibold ${trendClass(it.momentum_score)}`}
                          >
                            {it.momentum_score != null ? it.momentum_score.toFixed(2) : "—"}
                          </td>
                          <td className="num text-right text-muted">
                            {it.r2 != null ? it.r2.toFixed(3) : "—"}
                          </td>
                          <td className="num whitespace-nowrap text-right text-xs">
                            <span className={trendClass(it.ret_5d_pct)}>
                              {it.ret_5d_pct != null ? formatPct(it.ret_5d_pct) : "—"}
                            </span>
                            {" / "}
                            <span className={trendClass(it.ret_20d_pct)}>
                              {it.ret_20d_pct != null ? formatPct(it.ret_20d_pct) : "—"}
                            </span>
                          </td>
                          <td className="num text-right text-muted">
                            {it.vol_20d_pct != null ? `${it.vol_20d_pct.toFixed(1)}%` : "—"}
                          </td>
                          <td className="num text-right text-muted">
                            {it.rsrs_slope != null ? it.rsrs_slope.toFixed(2) : "—"}
                          </td>
                          <td
                            className="num whitespace-nowrap text-right"
                            title={
                              it.ref_nav != null
                                ? `参考单位净值 ${it.ref_nav.toFixed(4)}${it.nav_time ? ` (${it.nav_time})` : ""}`
                                : undefined
                            }
                          >
                            {it.is_cross_border ? (
                              <div>
                                <span
                                  className={
                                    it.premium_pct != null && it.premium_pct >= 5
                                      ? "font-semibold text-danger"
                                      : it.premium_pct != null && it.premium_pct >= 2
                                        ? "font-medium text-warn"
                                        : it.premium_pct != null && it.premium_pct <= -1.5
                                          ? "font-medium text-ok"
                                          : "text-fg"
                                  }
                                >
                                  {it.premium_pct != null
                                    ? `${it.premium_pct >= 0 ? "+" : ""}${it.premium_pct.toFixed(2)}%`
                                    : it.premium_tag}
                                </span>
                                {it.ref_nav != null && (
                                  <div className="text-[10px] text-faint">
                                    净 {it.ref_nav.toFixed(3)}
                                  </div>
                                )}
                              </div>
                            ) : (
                              <span className="text-faint">—</span>
                            )}
                          </td>
                          <td className="whitespace-nowrap">
                            <span
                              className={`tag ${
                                it.timing_state === "强势可配"
                                  ? "border-[var(--color-up)]/40 up"
                                  : it.timing_state === "趋势走弱"
                                    ? "border-[var(--color-down)]/40 down"
                                    : "text-muted"
                              }`}
                            >
                              {it.timing_state}
                            </span>
                          </td>
                          <td className="text-right">
                            <button
                              type="button"
                              disabled={addingSym === it.symbol}
                              onClick={(e) =>
                                void handleQuickAddWatchlist(e, it.symbol, it.name, "ETF轮动")
                              }
                              className="rounded p-1 text-faint transition-colors hover:bg-raised hover:text-accent"
                              title={`将 ${it.name} 加入自选分组「ETF轮动」`}
                              aria-label={`将 ${it.name} 加入自选`}
                            >
                              <Star className="h-3.5 w-3.5" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            </div>
          )}
        </DataState>
      )}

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
