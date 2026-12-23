/**
 * 盘后分时联动复盘与六维高辨识度次日推演工作台（PostMarketReplayPanel）：
 * - 无缝嵌入「每日复盘 DailyReviewPage」，随历史交易日选择器时空穿梭回放；
 * - 涵盖：六维核心观察股与一票一策三情景剧本、板块全天四时段强弱演进与多股+上证指数分时复盘、
 *   三层动态龙虎榜营业部席位画像（含近一月真实胜率同步 + 在线自定义游资/量化席位打标管理）、
 *   以及交易所 3日/10日/30日精准偏离与主动压异动控盘雷达。
 */

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Archive,
  ChevronDown,
  ChevronUp,
  Crown,
  Flame,
  Layers,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Tag,
  Trash2,
  Zap,
} from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, formatPrice, trendClass } from "../../lib/format";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { toast } from "../../stores/toast";
import type { LhbBranchLabelItem, LhbSeatProfile, LhbSeatRow } from "../../types/market";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { Button, DataState, Panel, Segmented, SkeletonMetrics } from "../ui/primitives";
import { SectorLinkageCockpit } from "./SectorLinkageCockpit";

interface Props {
  tradeDate?: string;
  enabled?: boolean;
}

const SEAT_CATEGORY_OPTIONS: Array<{ value: LhbBranchLabelItem["seat_category"]; label: string }> = [
  { value: "locked_hot_money", label: "一线实力/格局游资" },
  { value: "pioneer_hot_money", label: "短线点火/兑现敏感" },
  { value: "quant_hf", label: "高频量化/做T席位" },
  { value: "lhasa_retail", label: "互联网散户大本营" },
  { value: "institution", label: "机构专用/长线" },
  { value: "normal_branch", label: "常规席位" },
];

const SOURCE_BADGE: Record<string, string> = {
  user_label: "自定义",
  editable_label: "可编辑库",
  dynamic_behavior: "动态战绩",
  institutional: "制度识别",
};

export function PostMarketReplayPanel({ tradeDate, enabled = true }: Props) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [selectedConcept, setSelectedConcept] = useState<string>("");
  const [subTab, setSubTab] = useState<"watch" | "replay" | "lhb" | "abnormal">("watch");
  const [expandedLhb, setExpandedLhb] = useState<string | null>(null);
  const [archiving, setArchiving] = useState(false);

  // 动态龙虎榜席位管理与在线打标状态
  const [syncingStats, setSyncingStats] = useState(false);
  const [showLabelMgr, setShowLabelMgr] = useState(false);
  const [labelKw, setLabelKw] = useState("");
  const [labelCat, setLabelCat] = useState<LhbBranchLabelItem["seat_category"]>("locked_hot_money");
  const [labelText, setLabelText] = useState("");
  const [labelNote, setLabelNote] = useState("");
  const [savingLabel, setSavingLabel] = useState(false);

  // 切换历史复盘交易日时清空上次选中的概念，防跨日题材错位
  useEffect(() => {
    setSelectedConcept("");
  }, [tradeDate]);

  const replayQuery = useQuery({
    queryKey: ["post-market-replay", tradeDate || "", selectedConcept],
    queryFn: ({ signal }) =>
      api.getPostMarketReplay(
        { tradeDate: tradeDate || undefined, concept: selectedConcept || undefined },
        { signal }
      ),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });

  const labelsQuery = useQuery({
    queryKey: ["lhb-branch-labels"],
    queryFn: ({ signal }) => api.listLhbBranchLabels({ signal }),
    enabled: subTab === "lhb" && showLabelMgr,
    staleTime: 60_000,
  });

  const data = replayQuery.data;

  const handleArchive1m = async () => {
    setArchiving(true);
    try {
      const res = await api.triggerPostReplayArchive1m(tradeDate);
      toast.ok(
        `已归档 ${res.archive.symbols} 只核心股 ${res.archive.bars_written} 条 1m 分时，更新 ${res.genes.written} 只股性基因`
      );
      void replayQuery.refetch();
    } catch (err) {
      toast.error((err as Error).message || "分时归档失败");
    } finally {
      setArchiving(false);
    }
  };

  const handleSyncBranchStats = async () => {
    setSyncingStats(true);
    try {
      const res = await api.syncLhbBranchStats("近一月");
      if (res.synced > 0) {
        toast.ok(`已同步最新 ${res.synced} 家活跃营业部近一月真实胜率统计`);
        await queryClient.invalidateQueries({ queryKey: ["post-market-replay"] });
        await queryClient.invalidateQueries({ queryKey: ["lhb-seat-profiles"] });
      } else {
        toast.info("东财营业部统计接口暂冷却，保留本地已同步胜率库");
      }
    } catch (err) {
      toast.error((err as Error).message || "同步营业部胜率库失败");
    } finally {
      setSyncingStats(false);
    }
  };

  const handleQuickTagBranch = (seat: LhbSeatRow) => {
    // 提取营业部最具辨识度的后半段地名/关键词便于用户编辑
    const shortKw = seat.branch_name
      .replace(/^.*证券(股份有限公司|有限责任公司)?/, "")
      .replace(/证券营业部$/, "")
      .trim() || seat.branch_name;
    setLabelKw(shortKw);
    setLabelText("");
    setLabelCat(
      (seat.seat_category as LhbBranchLabelItem["seat_category"]) || "locked_hot_money"
    );
    setLabelNote(`来自 ${seat.branch_name}`);
    setShowLabelMgr(true);
  };

  const handleSaveBranchLabel = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!labelKw.trim() || !labelText.trim()) {
      toast.error("请填写营业部关键词与自定义标签");
      return;
    }
    setSavingLabel(true);
    try {
      await api.upsertLhbBranchLabel({
        branch_keyword: labelKw.trim(),
        seat_category: labelCat,
        seat_label: labelText.trim(),
        note: labelNote.trim(),
      });
      toast.ok(`已保存席位标签「${labelText.trim()}」，画像实时重算生效`);
      setLabelKw("");
      setLabelText("");
      setLabelNote("");
      void labelsQuery.refetch();
      await queryClient.invalidateQueries({ queryKey: ["post-market-replay"] });
      await queryClient.invalidateQueries({ queryKey: ["lhb-seat-profiles"] });
    } catch (err) {
      toast.error((err as Error).message || "保存席位标签失败");
    } finally {
      setSavingLabel(false);
    }
  };

  const handleDeleteBranchLabel = async (id: number) => {
    try {
      await api.deleteLhbBranchLabel(id);
      toast.ok("已移除该席位自定义标签");
      void labelsQuery.refetch();
      await queryClient.invalidateQueries({ queryKey: ["post-market-replay"] });
      await queryClient.invalidateQueries({ queryKey: ["lhb-seat-profiles"] });
    } catch (err) {
      toast.error((err as Error).message || "删除失败");
    }
  };

  const renderLhbBadgeColor = (lvl: LhbSeatProfile["profile_level"]) => {
    if (lvl === "bullish") return "var(--color-up)";
    if (lvl === "danger") return "var(--color-danger)";
    if (lvl === "warn") return "var(--color-warn)";
    return "var(--color-muted)";
  };

  return (
    <section className="space-y-4">
      <div className="panel flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <Sparkles className="h-4 w-4 text-accent" />
          <span className="text-sm font-semibold text-fg-strong">
            情绪周期深度复盘与次日剧本引擎
          </span>
          {data?.trade_date && (
            <span className="tag num text-2xs">复盘日 {data.trade_date}</span>
          )}
        </div>
        <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
          <Segmented<"watch" | "replay" | "lhb" | "abnormal">
            size="sm"
            wrap
            ariaLabel="深度复盘视图切换"
            value={subTab}
            onChange={setSubTab}
            options={[
              {
                value: "watch",
                label: `核心观察股与剧本 (${data?.high_recognition_watch_pool.length ?? 0})`,
              },
              {
                value: "replay",
                label: "分时强弱/卡位/共振复盘",
              },
              {
                value: "lhb",
                label: `动态龙虎榜画像 (${data?.lhb_seat_profiles.length ?? 0})`,
              },
              {
                value: "abnormal",
                label: `压异动/红线 (${data?.abnormal_suppress_radar.length ?? 0})`,
              },
            ]}
          />
          <Button
            size="sm"
            onClick={() => void handleArchive1m()}
            disabled={archiving}
            title="立即将当日涨停/炸板/中军与大盘指数的 1m 分时归档入 DuckDB，并重算历史涨停股性基因"
          >
            <Archive className="h-3.5 w-3.5" />
            {archiving ? "归档中…" : "归档核心分时"}
          </Button>
        </div>
      </div>

      <DataState
        loading={!enabled || (replayQuery.isLoading && !data)}
        error={!data ? replayQuery.error : null}
        onRetry={() => void replayQuery.refetch()}
        skeleton={<SkeletonMetrics cols={4} />}
      >
        {/* Tab 1：六维高辨识度核心观察股 + 一票一策三情景推演剧本 */}
        {subTab === "watch" && data && (
          <div className="space-y-3">
            {data.high_recognition_watch_pool.length === 0 ? (
              <div className="panel p-8 text-center text-xs text-faint">
                当日暂无满足多维辨识度门槛的重点观察股（请确认行情与涨停四池数据就绪）
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                {data.high_recognition_watch_pool.map((item) => (
                  <article key={item.symbol} className="panel overflow-hidden">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface/50 px-3.5 py-2.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => navigate(`/technical/${encodeURIComponent(item.symbol)}`)}
                          className="text-left hover:text-accent"
                        >
                          <span className="text-sm font-semibold text-fg-strong">{item.name}</span>
                          <span className="num ml-1.5 text-2xs text-faint">{item.symbol}</span>
                        </button>
                        <span className="rounded border border-accent bg-accent-deep/30 px-1.5 py-0.5 text-2xs font-semibold text-accent-strong">
                          {item.tactical_role}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            openLinkage({
                              concept: item.theme,
                              symbol: item.symbol,
                              tradeDate: data.trade_date,
                            })
                          }
                          className="tag text-2xs hover:border-accent hover:text-accent"
                          title="点击查看同主线五类角色分时联动对比"
                        >
                          {item.theme} · 联动分时
                        </button>
                      </div>
                      <div className="num flex items-center gap-2 text-xs">
                        <span className="font-semibold text-accent">
                          辨识度 {item.recognition_score.toFixed(1)}
                        </span>
                        <span className={`font-semibold ${trendClass(item.pct_chg)}`}>
                          {formatPrice(item.price)} ({formatPct(item.pct_chg)})
                        </span>
                      </div>
                    </div>

                    <div className="space-y-2.5 p-3">
                      {item.badges.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.badges.map((b, i) => (
                            <span
                              key={i}
                              className="rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg"
                            >
                              {b}
                            </span>
                          ))}
                          <span className="num ml-auto text-2xs text-faint">
                            成交 {item.amount_yi.toFixed(1)}亿 · 主力{" "}
                            <span className={item.main_net_yi !== 0 ? trendClass(item.main_net_yi) : "text-faint"}>
                              {item.main_net_yi !== 0
                                ? `${item.main_net_yi > 0 ? "+" : ""}${item.main_net_yi.toFixed(2)}亿`
                                : "—"}
                            </span>
                          </span>
                        </div>
                      )}

                      <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
                        {(
                          [
                            ["梯队周期", item.dimension_scores.echelon_cycle],
                            ["资金承接", item.dimension_scores.capital_strength],
                            ["龙虎席位", item.dimension_scores.lhb_seat],
                            ["人气基因", item.dimension_scores.popularity_gene],
                            ["板块带动", item.dimension_scores.sector_drive],
                            ["消息催化", item.dimension_scores.catalyst_risk],
                          ] as const
                        ).map(([lbl, val]) => (
                          <div key={lbl} className="rounded-[2px] bg-canvas px-2 py-1">
                            <div className="flex items-center justify-between text-2xs">
                              <span className="text-faint">{lbl}</span>
                              <span className="num font-semibold text-fg">{val.toFixed(0)}</span>
                            </div>
                            <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-panel">
                              <div
                                className="h-full rounded-full"
                                style={{
                                  width: `${Math.max(5, Math.min(100, val))}%`,
                                  backgroundColor:
                                    val >= 75
                                      ? "var(--color-up)"
                                      : val >= 55
                                        ? "var(--color-accent)"
                                        : "var(--color-muted)",
                                }}
                              />
                            </div>
                          </div>
                        ))}
                      </div>

                      {item.news_catalysts.length > 0 && (
                        <div className="text-2xs text-muted">
                          <span className="font-semibold text-accent">催化：</span>
                          {item.news_catalysts.join("；")}
                        </div>
                      )}

                      <div className="space-y-1.5 border-t border-line pt-2 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-1 text-2xs">
                          <span className="font-semibold text-fg-strong">明日三情景条件推演剧本</span>
                          <span className="text-accent">{item.scenarios.position_hint}</span>
                        </div>
                        <div className="rounded-[2px] border-l-2 border-[var(--color-up)] bg-canvas px-2.5 py-1.5">
                          <div className="text-2xs font-semibold text-up">
                            {item.scenarios.strong.label}
                          </div>
                          <div className="mt-0.5 text-2xs text-muted">
                            条件：{item.scenarios.strong.trigger}
                          </div>
                          <div className="mt-0.5 text-2xs text-fg">
                            应对：{item.scenarios.strong.action}
                          </div>
                        </div>
                        <div className="rounded-[2px] border-l-2 border-[var(--color-warn)] bg-canvas px-2.5 py-1.5">
                          <div className="text-2xs font-semibold text-warn">
                            {item.scenarios.divergence.label}
                          </div>
                          <div className="mt-0.5 text-2xs text-muted">
                            条件：{item.scenarios.divergence.trigger}
                          </div>
                          <div className="mt-0.5 text-2xs text-fg">
                            应对：{item.scenarios.divergence.action}
                          </div>
                        </div>
                        <div className="rounded-[2px] border-l-2 border-[var(--color-danger)] bg-canvas px-2.5 py-1.5">
                          <div className="text-2xs font-semibold text-danger">
                            {item.scenarios.weak.label}
                          </div>
                          <div className="mt-0.5 text-2xs text-muted">
                            条件：{item.scenarios.weak.trigger}
                          </div>
                          <div className="mt-0.5 text-2xs text-fg">
                            应对：{item.scenarios.weak.action}
                          </div>
                        </div>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Tab 2：板块全天四时段强弱演进 + 卡位/共振/恐慌反核 + 多股&上证指数同步分时复盘 */}
        {subTab === "replay" && data && (
          <div className="space-y-4">
            <Panel
              title="板块全天四时段强弱演进复盘"
              meta="点击任意板块行切换下方多股+上证指数同步分时复盘画布"
            >
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>主线板块</th>
                      <th>全天演变形态</th>
                      <th>周期定位</th>
                      <th className="text-right">早盘(10:00)</th>
                      <th className="text-right">午收(11:30)</th>
                      <th className="text-right">午后(14:30)</th>
                      <th className="text-right">收盘均涨</th>
                      <th className="text-right">涨停/炸/高标</th>
                      <th className="text-right">主力净流</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.sector_evolution.map((ev) => {
                      const active = ev.theme === (selectedConcept || data.replay_theme);
                      return (
                        <tr
                          key={ev.theme}
                          onClick={() => setSelectedConcept(ev.theme)}
                          className={`cursor-pointer ${active ? "bg-accent-deep/35" : ""}`}
                        >
                          <td className="whitespace-nowrap font-semibold text-fg-strong">
                            {ev.theme}
                          </td>
                          <td className="whitespace-nowrap">
                            <span
                              className="tag text-2xs"
                              style={{
                                borderColor: ev.pattern.includes("主升") || ev.pattern.includes("回流")
                                  ? "var(--color-up)"
                                  : ev.pattern.includes("退潮") || ev.pattern.includes("一日游")
                                    ? "var(--color-down)"
                                    : "var(--color-accent)",
                                color: ev.pattern.includes("主升") || ev.pattern.includes("回流")
                                  ? "var(--color-up)"
                                  : ev.pattern.includes("退潮") || ev.pattern.includes("一日游")
                                    ? "var(--color-down)"
                                    : "var(--color-accent)",
                              }}
                            >
                              {ev.pattern}
                            </span>
                          </td>
                          <td className="whitespace-nowrap text-xs text-muted">{ev.cycle_tag}</td>
                          <td className={`num text-right ${ev.phase_open_pct != null ? trendClass(ev.phase_open_pct) : "text-faint"}`}>
                            {ev.phase_open_pct != null ? formatPct(ev.phase_open_pct) : "—"}
                          </td>
                          <td className={`num text-right ${ev.phase_mid_pct != null ? trendClass(ev.phase_mid_pct) : "text-faint"}`}>
                            {ev.phase_mid_pct != null ? formatPct(ev.phase_mid_pct) : "—"}
                          </td>
                          <td className={`num text-right ${ev.phase_pm_pct != null ? trendClass(ev.phase_pm_pct) : "text-faint"}`}>
                            {ev.phase_pm_pct != null ? formatPct(ev.phase_pm_pct) : "—"}
                          </td>
                          <td className={`num text-right font-semibold ${trendClass(ev.end_pct)}`}>
                            {formatPct(ev.end_pct)}
                          </td>
                          <td className="num whitespace-nowrap text-right text-xs">
                            <span className="up">{ev.limit_up_count}</span>/
                            <span className="text-warn">{ev.broken_count}</span>/
                            <span className="text-accent">{ev.max_board}板</span>
                          </td>
                          <td className={`num text-right ${ev.main_net_yi !== 0 ? trendClass(ev.main_net_yi) : "text-faint"}`}>
                            {ev.main_net_yi !== 0
                              ? `${ev.main_net_yi > 0 ? "+" : ""}${ev.main_net_yi.toFixed(1)}亿`
                              : "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
              <Panel title="个股卡位复盘" meta="旧高标炸板/断板时谁抢先封死夺权">
                <div className="divide-y divide-line">
                  {data.takeover_events.length === 0 ? (
                    <div className="p-5 text-center text-xs text-faint">当日未检出典型同主线卡位事件</div>
                  ) : (
                    data.takeover_events.map((tk, i) => (
                      <div key={i} className="space-y-1 p-2.5 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() =>
                              openLinkage({
                                concept: tk.theme,
                                symbol: tk.challenger_symbol,
                                tradeDate: data.trade_date,
                              })
                            }
                            className="inline-flex items-center gap-1 font-semibold text-fg-strong hover:text-accent"
                          >
                            <Crown className="h-3.5 w-3.5 text-accent" />
                            {tk.challenger_name} ({tk.challenger_boards}板)
                          </button>
                          <span className="tag text-2xs text-accent">{tk.type}</span>
                        </div>
                        <p className="text-2xs leading-relaxed text-muted">{tk.evidence}</p>
                      </div>
                    ))
                  )}
                </div>
              </Panel>

              <Panel title="共振带动复盘" meta="首封后 25 分钟同板块助攻响应度">
                <div className="divide-y divide-line">
                  {data.resonance_events.length === 0 ? (
                    <div className="p-5 text-center text-xs text-faint">暂无多股共振带动样本</div>
                  ) : (
                    data.resonance_events.slice(0, 6).map((rs, i) => (
                      <div key={i} className="space-y-1 p-2.5 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => setSelectedConcept(rs.theme)}
                            className="inline-flex items-center gap-1 font-semibold text-fg-strong hover:text-accent"
                          >
                            <Flame className="h-3.5 w-3.5 text-up" />
                            {rs.name} · {rs.theme}
                          </button>
                          <span className="tag text-2xs text-up">{rs.verdict}</span>
                        </div>
                        <p className="text-2xs leading-relaxed text-muted">{rs.summary}</p>
                      </div>
                    ))
                  )}
                </div>
              </Panel>

              <Panel title="恐慌反核大长腿" meta="深水≤-5%反拉≥8%站回VWAP">
                <div className="divide-y divide-line">
                  {data.panic_reversals.length === 0 ? (
                    <div className="p-5 text-center text-xs text-faint">当日无典型深水反核撬板大长腿</div>
                  ) : (
                    data.panic_reversals.map((pr) => (
                      <div key={pr.symbol} className="flex items-center justify-between gap-2 p-2.5 text-xs">
                        <div>
                          <button
                            type="button"
                            onClick={() =>
                              openLinkage({
                                concept: pr.theme,
                                symbol: pr.symbol,
                                tradeDate: data.trade_date,
                              })
                            }
                            className="inline-flex items-center gap-1 font-semibold text-fg-strong hover:text-accent"
                          >
                            <Zap className="h-3.5 w-3.5 text-accent" />
                            {pr.name}
                          </button>
                          <div className="text-2xs text-faint">
                            {pr.theme} · 最低 {formatPct(pr.low_pct)} → 收 {formatPct(pr.pct_chg)}
                          </div>
                        </div>
                        <div className="text-right">
                          <span className="tag text-2xs text-up">{pr.tag}</span>
                          <div className="num mt-0.5 text-2xs text-accent">
                            振幅 +{pr.rebound_amplitude_pct.toFixed(1)}%
                          </div>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </Panel>
            </div>

            <ErrorBoundary resetKey={`post-replay-cockpit-${data.replay_theme}`}>
              <SectorLinkageCockpit
                data={data.replay_cockpit}
                indexCurve={data.index_benchmark_curve}
                onSelectConcept={(c) => setSelectedConcept(c)}
              />
            </ErrorBoundary>
          </div>
        )}

        {/* Tab 3：三层动态龙虎榜营业部画像（实时胜率同步 + 在线自定义游资/量化席位标签库） */}
        {subTab === "lhb" && data && (
          <div className="space-y-3">
            <Panel
              title={`动态龙虎榜席位画像${data.lhb_trade_date ? ` (${data.lhb_trade_date})` : ""}`}
              meta="融合近一月营业部真实胜率统计 + 做T/量化行为指纹 + 可编辑席位标签库（告别过时硬编码）"
              actions={
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    size="sm"
                    onClick={() => void handleSyncBranchStats()}
                    disabled={syncingStats}
                    title="从东财数据中心同步近一月活跃营业部上榜次数与买后3日胜率"
                  >
                    <RefreshCw className={`h-3 w-3 ${syncingStats ? "animate-spin" : ""}`} />
                    {syncingStats ? "同步胜率库…" : "同步最新营业部胜率库"}
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => setShowLabelMgr((v) => !v)}
                  >
                    <Tag className="h-3 w-3" />
                    {showLabelMgr ? "收起标签管理" : "管理/新增席位标签"}
                  </Button>
                </div>
              }
            >
              {/* 可在线编辑的游资/量化席位标签管理区 */}
              {showLabelMgr && (
                <div className="border-b border-line bg-canvas/70 p-3 space-y-2.5">
                  <div className="text-xs font-semibold text-fg-strong">
                    在线维护游资/量化席位标签（发现新晋游资或换马甲营业部时随时录入，立即全局生效）
                  </div>
                  <form
                    onSubmit={handleSaveBranchLabel}
                    className="grid grid-cols-1 gap-2 sm:grid-cols-12"
                  >
                    <input
                      type="text"
                      value={labelKw}
                      onChange={(e) => setLabelKw(e.target.value)}
                      placeholder="营业部关键词（如 深圳湾科技生态园）"
                      className="input input-sm text-xs sm:col-span-4"
                    />
                    <select
                      value={labelCat}
                      onChange={(e) =>
                        setLabelCat(e.target.value as LhbBranchLabelItem["seat_category"])
                      }
                      className="select select-sm text-xs sm:col-span-3"
                    >
                      {SEAT_CATEGORY_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      value={labelText}
                      onChange={(e) => setLabelText(e.target.value)}
                      placeholder="自定义标签名（如 新晋格局大游资）"
                      className="input input-sm text-xs sm:col-span-3"
                    />
                    <Button
                      type="submit"
                      size="sm"
                      disabled={savingLabel}
                      className="sm:col-span-2"
                    >
                      <Plus className="h-3 w-3" />
                      {savingLabel ? "保存中…" : "保存生效"}
                    </Button>
                  </form>

                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {(labelsQuery.data?.items || []).map((lbl) => (
                      <span
                        key={lbl.id}
                        className="inline-flex items-center gap-1 rounded border border-line-strong bg-panel px-2 py-0.5 text-2xs"
                        title={lbl.note || lbl.branch_keyword}
                      >
                        <span className="font-medium text-fg-strong">{lbl.seat_label}</span>
                        <span className="text-faint">({lbl.branch_keyword})</span>
                        <button
                          type="button"
                          onClick={() => void handleDeleteBranchLabel(lbl.id)}
                          className="ml-0.5 text-faint hover:text-danger"
                          title="删除此标签"
                        >
                          <Trash2 className="h-2.5 w-2.5" />
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {data.lhb_seat_profiles.length === 0 ? (
                <div className="p-8 text-center text-xs text-faint">
                  今日龙虎榜通常于 17:30 后披露；披露后将自动穿透前五席位动态画像
                </div>
              ) : (
                <div className="divide-y divide-line">
                  {data.lhb_seat_profiles.map((p) => {
                    const isExp = expandedLhb === p.symbol;
                    const cVar = renderLhbBadgeColor(p.profile_level);
                    return (
                      <div key={p.symbol} className="p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => navigate(`/technical/${encodeURIComponent(p.symbol)}`)}
                              className="font-semibold text-fg-strong hover:text-accent"
                            >
                              {p.name}{" "}
                              <span className="num text-2xs text-faint">{p.symbol}</span>
                            </button>
                            <span
                              className="rounded border px-1.5 py-0.5 text-2xs font-semibold"
                              style={{ borderColor: cVar, color: cVar }}
                            >
                              {p.profile_tag}
                            </span>
                            {p.reason && (
                              <span className="text-2xs text-faint">{p.reason}</span>
                            )}
                            {p.highlight_seats.map((hs, idx) => (
                              <span key={idx} className="tag text-2xs">
                                {hs}
                              </span>
                            ))}
                          </div>
                          <div className="num flex flex-wrap items-center gap-3 text-xs">
                            <span>
                              机构{" "}
                              <strong className={trendClass(p.inst_net_yi)}>
                                {p.inst_net_yi >= 0 ? "+" : ""}
                                {p.inst_net_yi.toFixed(2)}亿
                              </strong>
                            </span>
                            <span>
                              游资{" "}
                              <strong className={trendClass(p.hot_money_net_yi)}>
                                {p.hot_money_net_yi >= 0 ? "+" : ""}
                                {p.hot_money_net_yi.toFixed(2)}亿
                              </strong>
                            </span>
                            <span
                              className={
                                p.quant_buy_ratio_pct >= 30 ? "font-semibold text-warn" : "text-muted"
                              }
                            >
                              量化/做T占买五 {p.quant_buy_ratio_pct.toFixed(0)}%
                            </span>
                            <span
                              className={
                                p.lhasa_buy_ratio_pct >= 30 ? "font-semibold text-danger" : "text-muted"
                              }
                            >
                              拉萨占买五 {p.lhasa_buy_ratio_pct.toFixed(0)}%
                            </span>
                            <button
                              type="button"
                              onClick={() => setExpandedLhb(isExp ? null : p.symbol)}
                              className="inline-flex items-center gap-0.5 text-2xs text-accent hover:underline"
                            >
                              {isExp ? "收起席位" : "买卖前五"}
                              {isExp ? (
                                <ChevronUp className="h-3 w-3" />
                              ) : (
                                <ChevronDown className="h-3 w-3" />
                              )}
                            </button>
                          </div>
                        </div>

                        {p.risk_flags.length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-2 text-2xs text-warn">
                            {p.risk_flags.map((rf, i) => (
                              <span key={i} className="inline-flex items-center gap-1">
                                <AlertTriangle className="h-3 w-3 shrink-0" />
                                {rf}
                              </span>
                            ))}
                          </div>
                        )}

                        {isExp && (
                          <div className="mt-2.5 grid grid-cols-1 gap-3 md:grid-cols-2">
                            {(
                              [
                                ["买入前五营业部", p.buy_seats, "buy"],
                                ["卖出前五营业部", p.sell_seats, "sell"],
                              ] as const
                            ).map(([title, list, side]) => (
                              <div key={side} className="rounded border border-line bg-canvas p-2">
                                <div
                                  className={`mb-1 text-2xs font-semibold ${
                                    side === "buy" ? "text-up" : "text-down"
                                  }`}
                                >
                                  {title} ({list.length})
                                </div>
                                <table className="dt">
                                  <tbody>
                                    {list.map((s) => (
                                      <tr key={`${side}-${s.rank}-${s.branch_name}`}>
                                        <td className="text-2xs">
                                          <div className="text-fg">{s.branch_name}</div>
                                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                                            <span className="text-accent">{s.seat_label}</span>
                                            {s.classify_source && SOURCE_BADGE[s.classify_source] && (
                                              <span className="rounded bg-panel px-1 text-[10px] text-faint">
                                                {SOURCE_BADGE[s.classify_source]}
                                              </span>
                                            )}
                                            {s.month_buy_count != null && s.month_buy_count > 0 && (
                                              <span className="num text-faint">
                                                近月{s.month_buy_count}次
                                              </span>
                                            )}
                                            {s.win_rate_3d != null && (
                                              <span className="num text-muted">
                                                3日胜率{s.win_rate_3d.toFixed(0)}%
                                              </span>
                                            )}
                                          </div>
                                        </td>
                                        <td className="num whitespace-nowrap text-right text-2xs">
                                          <div className={side === "buy" ? "text-up" : "text-down"}>
                                            {side === "buy"
                                              ? `+${s.buy_wan.toFixed(0)}万`
                                              : `-${s.sell_wan.toFixed(0)}万`}
                                          </div>
                                          <button
                                            type="button"
                                            onClick={() => handleQuickTagBranch(s)}
                                            className="mt-0.5 text-[10px] text-faint hover:text-accent"
                                            title="为此营业部自定义游资/量化标签"
                                          >
                                            打标
                                          </button>
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </Panel>
          </div>
        )}

        {/* Tab 4：3日/10日/30日交易所异动红线与「主动压异动控盘」雷达 */}
        {subTab === "abnormal" && data && (
          <Panel
            title="监管异动红线与「主力主动压异动控盘」雷达"
            meta="对齐交易所基准指数核算 3日常规偏离（主板20%/双创30%）、10日+100%/30日+200%严重异动与压异动控盘特征"
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th>标的 / 题材</th>
                    <th className="text-right">连板 / 涨幅</th>
                    <th className="text-right">换手率</th>
                    <th className="text-right">3日偏离</th>
                    <th className="text-right">10日偏离</th>
                    <th className="text-right">30日偏离</th>
                    <th>监管博弈研判</th>
                  </tr>
                </thead>
                <tbody>
                  {data.abnormal_suppress_radar.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-8 text-center text-xs text-faint">
                        当前高标均处于监管异动安全区内
                      </td>
                    </tr>
                  ) : (
                    data.abnormal_suppress_radar.map((ab) => (
                      <tr
                        key={ab.symbol}
                        onClick={() => openLinkage({ concept: ab.theme, symbol: ab.symbol })}
                        className="cursor-pointer"
                      >
                        <td className="whitespace-nowrap">
                          <span className="font-medium text-fg-strong">{ab.name}</span>
                          <span className="num ml-1.5 text-2xs text-faint">{ab.symbol}</span>
                          <span className="ml-1.5 text-2xs text-muted">{ab.theme}</span>
                        </td>
                        <td className="num whitespace-nowrap text-right">
                          {ab.continuous_boards > 0 && (
                            <span className="mr-1 text-accent">{ab.continuous_boards}板</span>
                          )}
                          <span className={trendClass(ab.pct_chg)}>{formatPct(ab.pct_chg)}</span>
                        </td>
                        <td className="num text-right text-muted">{ab.turnover_rate.toFixed(1)}%</td>
                        <td
                          className={`num text-right ${(ab.dev_3d_pct ?? 0) >= 20 ? "font-semibold text-warn" : "text-fg"}`}
                          title={ab.bench_aligned ? "已扣减对应板块基准指数同期涨跌幅" : "基准指数缺当日切片，暂为裸涨幅估算"}
                        >
                          {ab.dev_3d_pct != null ? formatPct(ab.dev_3d_pct) : "—"}
                        </td>
                        <td className={`num text-right ${(ab.dev_10d_pct ?? 0) >= 85 ? "font-semibold text-danger" : "text-fg"}`}>
                          {ab.dev_10d_pct != null ? formatPct(ab.dev_10d_pct) : "—"}
                        </td>
                        <td className={`num text-right ${(ab.dev_30d_pct ?? 0) >= 175 ? "font-semibold text-danger" : "text-fg"}`}>
                          {ab.dev_30d_pct != null ? formatPct(ab.dev_30d_pct) : "—"}
                        </td>
                        <td className="whitespace-nowrap">
                          <span
                            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-2xs font-medium"
                            style={{
                              borderColor:
                                ab.risk_level === "danger"
                                  ? "var(--color-danger)"
                                  : ab.is_suppressing
                                    ? "var(--color-accent)"
                                    : "var(--color-warn)",
                              color:
                                ab.risk_level === "danger"
                                  ? "var(--color-danger)"
                                  : ab.is_suppressing
                                    ? "var(--color-accent)"
                                    : "var(--color-warn)",
                            }}
                          >
                            {ab.risk_level === "danger" ? (
                              <ShieldAlert className="h-3 w-3" />
                            ) : (
                              <Layers className="h-3 w-3" />
                            )}
                            {ab.status_tag}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
      </DataState>
    </section>
  );
}
