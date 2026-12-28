/**
 * 盘前作战图（08:45–09:25）四宫格聚合面板与昨日观察池实时兑现核验表（OPT-25）：
 * - 交易日 08:30–09:30 自动展开，其余时段默认折叠并可随时一键切换；
 * - 四宫格覆盖：隔夜全球映射、持仓/自选隔夜公告红黄灯扫描、昨日复盘观察池实时核验、今日开盘策略基调；
 * - 严格遵守系统 CSS 语义变量，零硬编码色值。
 */

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Compass,
  ExternalLink,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { api } from "../../lib/api";
import { useRefreshPolicy } from "../../hooks/useRefreshPolicy";
import { sanitizeExternalUrl } from "../../lib/env";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { Button, QuickSymActions, interactiveRowProps } from "../ui/primitives";
import { BattlePlanSheet } from "./BattlePlanSheet";

interface PreMarketBattlePlanPanelProps {
  /** 可选指定交易日（每日复盘页查看某日时透传）。 */
  tradeDate?: string;
  /** 是否默认强制展开（如未传则在 08:30–09:30 盘前窗口自动展开）。 */
  defaultExpanded?: boolean;
  /** 在复盘页等非盘中盯盘场景禁用高频轮询，避免 2.5s 竞价轮询风暴。 */
  disableAutoRefresh?: boolean;
}

export function PreMarketBattlePlanPanel({
  tradeDate,
  defaultExpanded,
  disableAutoRefresh = false,
}: PreMarketBattlePlanPanelProps) {
  const navigate = useNavigate();
  const [expanded, setExpanded] = useState<boolean>(Boolean(defaultExpanded));
  const [userToggled, setUserToggled] = useState(false);

  const refreshPolicy = useRefreshPolicy("auction");
  const planQuery = useQuery({
    queryKey: ["pre-market-plan", tradeDate || "today"],
    queryFn: ({ signal }) => api.getPreMarketPlan(tradeDate, { signal }),
    staleTime: 15_000,
    refetchInterval: tradeDate || disableAutoRefresh ? false : refreshPolicy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const plan = planQuery.data;

  // 交易日 08:30–09:30 自动置顶展开（用户手动折叠后尊重用户选择）
  useEffect(() => {
    if (!userToggled && defaultExpanded === undefined && plan?.is_pre_market_window) {
      setExpanded(true);
    }
  }, [plan?.is_pre_market_window, defaultExpanded, userToggled]);

  const toneColor =
    plan?.opening_tone.level === "offensive"
      ? "var(--color-up)"
      : plan?.opening_tone.level === "cautious"
        ? "var(--color-down)"
        : "var(--color-warn)";

  const watchPool = plan?.prev_watch_pool;
  const anns = plan?.overnight_announcements;

  return (
    <section className="panel overflow-hidden">
      <div
        className="panel-head flex-wrap gap-2 py-2"
        style={plan ? { borderLeftWidth: 3, borderLeftColor: toneColor } : undefined}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Compass className="h-3.5 w-3.5 text-accent" />
          <span className="panel-title">盘前作战图（08:45–09:25）</span>
          {plan && (
            <>
              <span
                className="tag text-2xs font-medium"
                style={{ borderColor: toneColor, color: toneColor }}
              >
                {plan.opening_tone.label}
              </span>
              {anns && (anns.red_count > 0 || anns.yellow_count > 0) && (
                <span
                  className="tag num text-2xs"
                  style={{
                    borderColor: anns.red_count > 0 ? "var(--color-danger)" : "var(--color-warn)",
                    color: anns.red_count > 0 ? "var(--color-danger)" : "var(--color-warn)",
                  }}
                >
                  隔夜公告：红{anns.red_count} / 黄{anns.yellow_count}
                </span>
              )}
              {watchPool && watchPool.total_count > 0 && (
                <span className="num text-xs text-muted">
                  昨观察池({watchPool.source_trade_date?.slice(5)})：达标 {watchPool.matched_count}/
                  {watchPool.total_count} · 均开{" "}
                  <strong className={trendClass(watchPool.avg_open_pct)}>
                    {formatPct(watchPool.avg_open_pct)}
                  </strong>{" "}
                  · 胜率 {watchPool.win_rate_pct.toFixed(0)}%
                </span>
              )}
            </>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {expanded && (
            <Button
              size="sm"
              onClick={() => void planQuery.refetch()}
              title="刷新盘前作战图"
            >
              <RefreshCw
                className={`h-3 w-3 ${planQuery.isFetching ? "animate-spin text-accent" : ""}`}
              />
              刷新
            </Button>
          )}
          <Button
            size="sm"
            onClick={() => {
              setUserToggled(true);
              setExpanded((v) => !v);
            }}
          >
            {expanded ? "收起作战图" : "展开盘前作战图"}
            {expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </Button>
        </div>
      </div>

      {expanded && (
        <div className="space-y-3 p-3">
          {/* v5.0 可交互盘前/盘中作战计划单（支持行内改价、竞价区间预设与一键同步预警） */}
          <BattlePlanSheet tradeDate={tradeDate} disableAutoRefresh={disableAutoRefresh} />
          {planQuery.isLoading && !plan ? (
            <div className="py-6 text-center text-xs text-faint">正在聚合隔夜外盘、持仓公告与昨日观察池…</div>
          ) : plan ? (
            <>
              {/* P1 机构联席晨报融合条：全球宏观四象限 + 最新 Macro IC 共识 + 72h 高危日历与六层共振 */}
              {plan.institutional_brief && (
                <div className="grid grid-cols-1 gap-2.5 rounded-xs border border-accent/30 bg-accent/5 p-2.5 lg:grid-cols-12">
                  <div className="space-y-1 lg:col-span-5">
                    <div className="flex flex-wrap items-center gap-1.5 text-2xs">
                      <span className="font-semibold text-fg-strong">机构联席晨报 · 全球与事件护栏</span>
                      {plan.institutional_brief.event_risk_guard && (
                        <span
                          className="tag text-2xs"
                          style={{
                            borderColor:
                              plan.institutional_brief.event_risk_guard.level === "high_alert"
                                ? "var(--color-danger)"
                                : plan.institutional_brief.event_risk_guard.level === "elevated"
                                  ? "var(--color-warn)"
                                  : "var(--color-ok)",
                            color:
                              plan.institutional_brief.event_risk_guard.level === "high_alert"
                                ? "var(--color-danger)"
                                : plan.institutional_brief.event_risk_guard.level === "elevated"
                                  ? "var(--color-warn)"
                                  : "var(--color-ok)",
                          }}
                        >
                          {plan.institutional_brief.event_risk_guard.level_label}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-muted">
                      {plan.institutional_brief.global_macro.quadrant && (
                        <span>
                          象限 <strong className="text-fg">{plan.institutional_brief.global_macro.quadrant.split("（")[0]}</strong>
                        </span>
                      )}
                      {plan.institutional_brief.global_macro.real_10y_tips != null && (
                        <span className="num">
                          10Y TIPS <strong className="text-fg">{plan.institutional_brief.global_macro.real_10y_tips.toFixed(2)}%</strong>
                        </span>
                      )}
                      {plan.institutional_brief.global_macro.open_rai_score != null && (
                        <span className="num">
                          Open-RAI <strong className="text-fg">{plan.institutional_brief.global_macro.open_rai_score > 0 ? "+" : ""}{plan.institutional_brief.global_macro.open_rai_score.toFixed(2)}</strong>
                        </span>
                      )}
                      {plan.institutional_brief.global_macro.vix != null && (
                        <span className="num">
                          VIX <strong className="text-fg">{plan.institutional_brief.global_macro.vix.toFixed(1)}</strong>
                        </span>
                      )}
                    </div>
                      {plan.institutional_brief.event_risk_guard &&
                      plan.institutional_brief.event_risk_guard.upcoming_macro_events.length > 0 && (
                        <div className="text-2xs text-warn">
                          近72h重磅日历：
                          {plan.institutional_brief.event_risk_guard.upcoming_macro_events
                            .slice(0, 2)
                            .map((ev) => {
                              const c = (ev.country || "").trim();
                              const n = (ev.event_name || "").trim();
                              const title = !c || n.startsWith(c) ? n || c : `${c} ${n}`;
                              return `${title}(${(ev.event_time || "").slice(5)})`;
                            })
                            .join(" · ")}
                        </div>
                      )}
                  </div>

                  <div className="space-y-1 lg:col-span-4">
                    <div className="flex items-center justify-between text-2xs">
                      <span className="font-semibold text-fg-strong">六层资金共振快览</span>
                      <span className="num text-accent">
                        {plan.institutional_brief.cross_layer_resonance.regime_label || "—"} (
                        {plan.institutional_brief.cross_layer_resonance.composite_score != null
                          ? `${plan.institutional_brief.cross_layer_resonance.composite_score > 0 ? "+" : ""}${plan.institutional_brief.cross_layer_resonance.composite_score.toFixed(1)}`
                          : "—"}
                        )
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {(plan.institutional_brief.cross_layer_resonance.layers || []).map((ly) => {
                        const s = ly.score ?? 0;
                        return (
                          <span
                            key={ly.short_name}
                            className="num rounded-xs border border-line bg-panel px-1.5 py-0.5 text-2xs"
                          >
                            <span className="text-muted">{ly.short_name}</span>{" "}
                            <strong
                              className={
                                !ly.available
                                  ? "text-faint"
                                  : s >= 18
                                    ? "text-up"
                                    : s <= -18
                                      ? "text-down"
                                      : "text-fg"
                              }
                            >
                              {ly.available && ly.score != null ? `${s > 0 ? "+" : ""}${s.toFixed(0)}` : "—"}
                            </strong>
                          </span>
                        );
                      })}
                    </div>
                  </div>

                  <div className="space-y-1 lg:col-span-3">
                    <div className="flex items-center justify-between text-2xs">
                      <span className="font-semibold text-fg-strong">最新全球宏观 IC 共识</span>
                      <button
                        type="button"
                        onClick={() => navigate("/global-macro")}
                        className="text-accent hover:underline"
                      >
                        详情
                      </button>
                    </div>
                    {plan.institutional_brief.latest_macro_ic ? (
                      <p className="line-clamp-2 text-2xs leading-relaxed text-muted">
                        <strong className="text-fg">
                          [{plan.institutional_brief.latest_macro_ic.verdict}]
                        </strong>{" "}
                        {plan.institutional_brief.latest_macro_ic.summary}
                      </p>
                    ) : (
                      <p className="text-2xs text-faint">
                        暂无归档 Macro IC 会议纪要，可在全球宏观页一键召开投委会辩论。
                      </p>
                    )}
                  </div>
                </div>
              )}

              {/* 宫格 1 & 宫格 4：开盘策略基调 + 隔夜全球跨市场映射 */}
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
                <div className="rounded-xs border border-line bg-canvas p-3 lg:col-span-5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-fg-strong">
                      {plan.opening_tone.level === "cautious" ? (
                        <ShieldAlert className="h-3.5 w-3.5 text-danger" />
                      ) : (
                        <ShieldCheck className="h-3.5 w-3.5 text-ok" />
                      )}
                      今日开盘策略基调
                    </span>
                    <span className="num text-2xs text-faint">
                      截至 {plan.as_of.includes("收盘") ? plan.as_of : plan.as_of.slice(11)}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed font-medium text-fg">
                    {plan.opening_tone.headline}
                  </p>
                  <ul className="mt-2 space-y-1 text-2xs text-muted">
                    {plan.opening_tone.bullets.map((b, i) => (
                      <li key={i} className="leading-relaxed">
                        · {b}
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="rounded-xs border border-line bg-canvas p-3 lg:col-span-7">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-fg-strong">
                      隔夜全球跨市场映射（A50 / 金龙 / 半导体 / 汇率 / 商品）
                    </span>
                    {plan.global_mapping.stock_bond_seesaw && (
                      <span className="text-2xs text-muted">
                        跨资产：{plan.global_mapping.stock_bond_seesaw.regime}
                      </span>
                    )}
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {plan.global_mapping.global_anchors.length === 0 ? (
                      <span className="text-2xs text-faint">暂无外盘实时锚点数据</span>
                    ) : (
                      plan.global_mapping.global_anchors.slice(0, 10).map((g) => (
                        <span
                          key={g.code}
                          className="num inline-flex items-center gap-1 rounded-xs border border-line bg-panel px-2 py-0.5 text-2xs"
                        >
                          <span className="text-muted">{g.name}</span>
                          <span className="text-fg">{g.price}</span>
                          <span className={`font-medium ${trendClass(g.pct_chg)}`}>
                            {formatPct(g.pct_chg)}
                          </span>
                        </span>
                      ))
                    )}
                  </div>
                  <div className="mt-2 space-y-0.5 text-2xs text-muted">
                    {plan.global_mapping.mapping_hints.slice(0, 3).map((h, i) => (
                      <div key={i}>· {h}</div>
                    ))}
                  </div>
                </div>
              </div>

              {/* 宫格 2 & 宫格 3：昨日复盘观察池实时兑现表 + 持仓/自选隔夜公告红黄灯扫描 */}
              <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
                <div className="rounded-xs border border-line bg-canvas xl:col-span-7">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2 text-xs">
                    <span className="font-semibold text-fg-strong">
                      昨日复盘观察池实时核验
                      {watchPool?.source_trade_date ? ` (${watchPool.source_trade_date})` : ""}
                    </span>
                    {watchPool && watchPool.total_count > 0 && (
                      <span className="num text-2xs text-muted">
                        均开 <strong className={trendClass(watchPool.avg_open_pct)}>{formatPct(watchPool.avg_open_pct)}</strong> ·
                        均高 <strong className={trendClass(watchPool.avg_high_pct)}>{formatPct(watchPool.avg_high_pct)}</strong> ·
                        现均 <strong className={trendClass(watchPool.avg_current_pct)}>{formatPct(watchPool.avg_current_pct)}</strong> ·
                        胜率 <strong className="text-accent">{watchPool.win_rate_pct.toFixed(0)}%</strong>
                      </span>
                    )}
                  </div>
                  <div className="overflow-x-auto">
                    <table className="dt">
                      <thead>
                        <tr>
                          <th>标的 / 角色</th>
                          <th className="text-right">今开 / 09:25</th>
                          <th className="text-right">最高 / 现涨</th>
                          <th>锚定核验</th>
                        </tr>
                      </thead>
                      <tbody>
                        {!watchPool || watchPool.items.length === 0 ? (
                          <tr>
                            <td colSpan={4} className="py-5 text-center text-2xs text-faint">
                              暂无上一交易日归档的复盘观察池（收盘后进入每日复盘页自动固化）。
                            </td>
                          </tr>
                        ) : (
                          watchPool.items.map((w) => {
                            const digits = priceDigitsOf(w.symbol);
                            // 锚定核验反映竞价与承接强弱，需跟随用户涨跌色配置（--color-up / --color-down），
                            // 避免固定使用系统状态绿/红在红涨绿跌模式下与左侧涨跌幅语义相反
                            const badgeColor =
                              w.rule_matched === true
                                ? "var(--color-up)"
                                : w.rule_matched === false
                                  ? "var(--color-down)"
                                  : "var(--color-muted)";
                            return (
                              <tr
                                key={w.symbol}
                                {...interactiveRowProps(() =>
                                  navigate(`/technical/${encodeURIComponent(w.symbol)}`)
                                )}
                                className="group cursor-pointer"
                              >
                                <td className="whitespace-nowrap">
                                  <div className="relative flex items-center gap-1.5">
                                    <span className="font-medium text-fg-strong">{w.name}</span>
                                    <span className="num text-2xs text-faint">{w.symbol}</span>
                                    <QuickSymActions symbol={w.symbol} overlay />
                                  </div>
                                  <div
                                    className="max-w-[200px] truncate text-2xs text-muted"
                                    title={w.anchor_rule}
                                  >
                                    {w.role} · {w.theme}
                                  </div>
                                </td>
                                <td className="num whitespace-nowrap text-right text-xs">
                                  <span className={trendClass(w.open_pct)}>
                                    {formatPct(w.open_pct)}
                                  </span>
                                  {w.auction_0925_pct != null && (
                                    <div className="text-2xs text-faint">
                                      09:25 {formatPct(w.auction_0925_pct)}
                                    </div>
                                  )}
                                </td>
                                <td className="num whitespace-nowrap text-right text-xs">
                                  <div className={trendClass(w.high_pct)}>
                                    高 {formatPct(w.high_pct)}
                                  </div>
                                  <div className={trendClass(w.current_pct)}>
                                    {w.current_price != null
                                      ? `${formatPrice(w.current_price, digits)} (${formatPct(w.current_pct)})`
                                      : "—"}
                                  </div>
                                </td>
                                <td className="whitespace-nowrap">
                                  <span
                                    className="tag text-2xs"
                                    style={{ borderColor: badgeColor, color: badgeColor }}
                                    title={w.anchor_rule}
                                  >
                                    {w.verdict_tag}
                                  </span>
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="rounded-xs border border-line bg-canvas xl:col-span-5">
                  <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2 text-xs">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-fg-strong">
                      <AlertTriangle className="h-3.5 w-3.5 text-warn" />
                      持仓 & 自选隔夜公告红黄灯
                    </span>
                    <span className="num text-2xs text-faint">
                      扫描 {anns?.scanned_symbols ?? 0} 标的 · 红 {anns?.red_count ?? 0} / 黄{" "}
                      {anns?.yellow_count ?? 0}
                    </span>
                  </div>
                  <div className="max-h-[240px] divide-y divide-line overflow-y-auto">
                    {!anns || anns.items.length === 0 ? (
                      <div className="px-3 py-6 text-center text-2xs text-faint">
                        近 3 个自然日持仓与自选股未检出新增正式公告，盘前排雷绿灯。
                      </div>
                    ) : (
                      anns.items.map((a) => {
                        const lvColor =
                          a.risk_level === "red"
                            ? "var(--color-danger)"
                            : a.risk_level === "yellow"
                              ? "var(--color-warn)"
                              : "var(--color-ok)";
                        return (
                          <div key={a.ann_id} className="px-3 py-2 text-xs hover:bg-raised/60">
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5">
                                <span
                                  className="tag text-2xs"
                                  style={{ borderColor: lvColor, color: lvColor }}
                                >
                                  {a.category}
                                </span>
                                <button
                                  type="button"
                                  onClick={() =>
                                    navigate(`/technical/${encodeURIComponent(a.symbol)}`)
                                  }
                                  className="font-medium text-fg-strong hover:underline"
                                >
                                  {a.name}
                                </button>
                                <span className="tag text-2xs text-faint">{a.source_tag}</span>
                              </div>
                              <span className="num text-2xs text-faint">{a.publish_date}</span>
                            </div>
                            <div className="mt-1 flex items-start justify-between gap-2 text-2xs text-muted">
                              <span className="line-clamp-2 leading-relaxed">{a.title}</span>
                              {(() => {
                                const safeUrl = sanitizeExternalUrl(a.url);
                                return safeUrl ? (
                                  <a
                                    href={safeUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="shrink-0 text-accent hover:underline"
                                    title="查看正式公告原文"
                                  >
                                    <ExternalLink className="h-3 w-3" />
                                  </a>
                                ) : null;
                              })()}
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              </div>
            </>
          ) : (
            <div className="py-4 text-center text-xs text-faint">盘前作战图暂不可用</div>
          )}
        </div>
      )}
    </section>
  );
}
