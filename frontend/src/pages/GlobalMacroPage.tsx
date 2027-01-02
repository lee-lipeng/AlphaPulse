/**
 * 全球宏观经济分析、资金流向与股市传导驾驶舱（/global-macro · 快捷键 G W）：
 * - 华尔街五层架构：L1 全球流动性管道 → L2 央行与美中利率三因子 → L3 桥水增长-通胀四象限与衰退雷达
 *   → L4 美元微笑与跨资产锚点 → L5 两级全球股市传导剧本（全球10大资产客观打分 + A股风格/全天候ETF/五维共振）；
 * - 严格优先国内无代理直连，同时提供可选独立的海外宏观代理与免费 FRED Key 加密配置面板；
 * - 集成独立 7 节点「华尔街全球宏观 AI 投委会」流式辩论与 9 项黑天鹅预警推送联动。
 */

import {
  Activity,
  Bell,
  Calendar,
  Compass,
  DollarSign,
  Droplets,
  Globe,
  RefreshCw,
  Save,
  Settings2,
  ShieldAlert,
} from "lucide-react";
import { MacroICDebatePanel } from "../components/widgets/MacroICDebatePanel";
import {
  Button,
  Field,
  Input,
  Notice,
  PageHeader,
  Panel,
  SecretInput,
  SkeletonMetrics,
  SkeletonTable,
} from "../components/ui/primitives";
import { fmtVal, fmtSigned, riskColorClass } from "./GlobalMacroPage.state";
import { renderMacroSignals } from "./GlobalMacroPage.MacroSignals";
import { useGlobalMacroPageState } from "./GlobalMacroPage.state";

import { MacroHistory } from "./MacroHistory";

export function GlobalMacroPage() {
  const state = useGlobalMacroPageState();
  const { activeTab, showNetworkPanel, setShowNetworkPanel, proxyDraft, setProxyDraft, fredKeyDraft,
    setFredKeyDraft, busyAction, overviewQuery, data, handleSync, handleSaveNetwork, handleClearProxy,
    handleClearFredKey, handleBlackSwanCheck,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <Globe className="h-4 w-4 text-accent" />
            全球宏观经济与资金流向分析
          </span>
        }
        meta={
          data
            ? `${data.data_mode_label}${data.sync_in_progress ? " · 后台同步海外官方源中…" : ""} · 本地入库 ${data.lake_stats.series_count} 项指标 (${data.lake_stats.row_count} 行) · 截至 ${data.as_of}`
            : "华尔街五层全球宏观框架：流动性管道 → 央行与利率曲线 → 经济周期与衰退雷达 → 美元微笑与股市传导"
        }
      >
        <Button
          size="sm"
          loading={busyAction === "sync-domestic"}
          disabled={Boolean(busyAction)}
          onClick={() => void handleSync("domestic")}
          title="100% 国内无代理快速同步（中国宏观/中美收益率曲线/日欧英利率/全球日历）"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          国内快刷
        </Button>
        <Button
          size="sm"
          variant="primary"
          loading={busyAction === "sync-all"}
          disabled={Boolean(busyAction)}
          onClick={() => void handleSync("all")}
          title="全量同步国内底座 + FRED / NY Fed / 美国财政部 / BIS 海外官方源"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          全量同步
        </Button>
        <Button
          size="sm"
          loading={busyAction === "alert-push"}
          disabled={Boolean(busyAction)}
          onClick={() => void handleBlackSwanCheck(true)}
          title="立即执行 9 项全球宏观黑天鹅红线检测并推送至已启用的社交频道"
        >
          <Bell className="h-3.5 w-3.5" />
          黑天鹅巡检
        </Button>
        <Button
          size="sm"
          onClick={() => setShowNetworkPanel((v) => !v)}
          title="配置可选独立海外宏观代理或免费 FRED API Key（绝不影响国内行情池）"
        >
          <Settings2 className="h-3.5 w-3.5" />
          海外通道
        </Button>
      </PageHeader>
      <MacroHistory />

      {/* 可选独立海外代理与 FRED Key 抽屉面板 */}
      {showNetworkPanel && (
        <Panel
          title="海外官方宏观源独立通道配置（默认无代理直连优先）"
          meta="仅当 FRED / NY Fed / US Treasury / BIS 直连超时被阻断时才需填写，绝不污染国内 A 股与东财/新浪行情池"
        >
          <div className="grid grid-cols-1 gap-3 p-3 md:grid-cols-3">
            <Field
              label="可选独立海外代理地址"
              hint={
                data?.network.has_proxy
                  ? `当前已加密配置：${data.network.proxy_url_masked}`
                  : "留空即纯无代理直连（示例：http://127.0.0.1:7890）"
              }
            >
              <Input
                value={proxyDraft}
                onChange={(e) => setProxyDraft(e.target.value)}
                placeholder={data?.network.proxy_url_masked || "http://127.0.0.1:7890"}
              />
            </Field>
            <Field
              label="可选免费 FRED API Key"
              hint={
                data?.network.has_fred_api_key
                  ? `已配置：${data.network.fred_api_key_masked}`
                  : "非必填，留空默认使用免密 fredgraph.csv 通道"
              }
            >
              <SecretInput
                value={fredKeyDraft}
                onChange={(e) => setFredKeyDraft(e.target.value)}
                placeholder={data?.network.fred_api_key_masked || "留空自动免密抓取"}
              />
            </Field>
            <div className="flex flex-wrap items-end gap-2">
              <Button
                variant="primary"
                size="sm"
                loading={busyAction === "save-net"}
                disabled={Boolean(busyAction)}
                onClick={() => void handleSaveNetwork()}
              >
                <Save className="h-3.5 w-3.5" />
                加密保存
              </Button>
              {data?.network.has_proxy && (
                <Button
                  size="sm"
                  loading={busyAction === "clear-proxy"}
                  disabled={Boolean(busyAction)}
                  onClick={() => void handleClearProxy()}
                >
                  清除代理
                </Button>
              )}
              {data?.network.has_fred_api_key && (
                <Button
                  size="sm"
                  loading={busyAction === "clear-fred"}
                  disabled={Boolean(busyAction)}
                  onClick={() => void handleClearFredKey()}
                >
                  清除 Key
                </Button>
              )}
            </div>
          </div>
        </Panel>
      )}

      {overviewQuery.isLoading && !data ? (
        <div className="space-y-4">
          <SkeletonMetrics cols={4} />
          <div className="panel">
            <SkeletonTable rows={6} cols={5} />
          </div>
        </div>
      ) : !data ? (
        <Notice tone="error">
          暂无法加载全球宏观经济数据，请确认后端服务正常运行后点击右上角「国内快刷」或「全量同步」。
        </Notice>
      ) : (
        <>
          {/* 顶部 5 枚核心宏观总控仪表 */}
          <div className="grid grid-cols-1 gap-3 @[460px]/main:grid-cols-2 @[610px]/main:grid-cols-6 @[1100px]/main:grid-cols-5">
            <div className="panel p-3 @[460px]/main:col-span-2 @[1100px]/main:col-span-1">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <Droplets className="h-3.5 w-3.5 text-accent" />
                  L1 全球流动性
                </span>
                <span className="num">
                  扩表 {data.liquidity.cb_expanding_count}/{data.liquidity.cb_tracked_count}
                </span>
              </div>
              <div className="mt-1.5 text-sm font-semibold text-fg-strong">
                {data.banner.liquidity_signal}
              </div>
              <div className="mt-1 text-2xs text-muted">
                {data.liquidity.usd_net_liquidity.available
                  ? `USD 净流动性 ${fmtVal(data.liquidity.usd_net_liquidity.net_liquidity_b, "B", 0)} (13W ${fmtSigned(data.liquidity.usd_net_liquidity.delta_13w_b, "B", 0)})`
                  : `中国 M2 ${fmtVal(data.liquidity.china_credit_pulse.m2_yoy, "%", 1)} · M1-M2 ${fmtSigned(data.liquidity.china_credit_pulse.m1_m2_scissors, "%", 1)}`}
              </div>
            </div>

            <div className="panel p-3 @[610px]/main:col-span-2 @[1100px]/main:col-span-1">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <Compass className="h-3.5 w-3.5 text-ok" />
                  L3 增长-通胀象限
                </span>
                <span className="num">
                  G {fmtSigned(data.cycle_risk.quadrant.growth_score, "", 0)} / I{" "}
                  {fmtSigned(data.cycle_risk.quadrant.inflation_score, "", 0)}
                </span>
              </div>
              <div className="mt-1.5 text-sm font-semibold text-fg-strong">
                {data.banner.cycle_quadrant_label.split("（")[0]}
              </div>
              <div className="mt-1 line-clamp-1 text-2xs text-muted" title={data.cycle_risk.quadrant.description}>
                占优：{data.cycle_risk.quadrant.favored_assets.join(" · ")}
              </div>
            </div>

            <div className="panel p-3 @[610px]/main:col-span-2 @[1100px]/main:col-span-1">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <DollarSign className="h-3.5 w-3.5 text-warn" />
                  L4 美元微笑锚
                </span>
                <span className="num">
                  DXY {fmtVal(data.cycle_risk.dollar_smile.dxy_price, "", 2)}
                </span>
              </div>
              <div className="mt-1.5 text-sm font-semibold text-fg-strong">
                {data.banner.dollar_smile_label}
              </div>
              <div className="mt-1 text-2xs text-muted">
                中美 10Y {fmtSigned(data.rates.spreads.cn_us_10y_spread_bp, "bp", 0)} · 2s10s{" "}
                {fmtSigned(data.rates.spreads.us_2s10s_bp, "bp", 0)}
              </div>
            </div>

            <div className="panel p-3 @[610px]/main:col-span-3 @[1100px]/main:col-span-1">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <Activity className="h-3.5 w-3.5 text-accent" />
                  Open-RAI 风险偏好
                </span>
                <span className="num">VIX {fmtVal(data.cycle_risk.recession_credit_radar.vix, "", 1)}</span>
              </div>
              <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span
                  className={`num text-lg font-bold leading-none ${
                    (data.banner.open_rai_score ?? 0) <= -1.5
                      ? "text-ok"
                      : (data.banner.open_rai_score ?? 0) >= 1.2
                        ? "text-warn"
                        : "text-fg-strong"
                  }`}
                >
                  {data.banner.open_rai_score != null ? fmtSigned(data.banner.open_rai_score, "", 2) : "—"}
                </span>
                <span className="text-xs font-medium text-fg-strong">
                  {(data.banner.open_rai_label || "待同步").split(" (")[0]}
                </span>
              </div>
              <div className="mt-1 text-2xs text-muted">
                FedWatch 12M {fmtSigned(data.banner.fedwatch_12m_bp, "bp", 0)} · 日元套息{" "}
                {fmtVal(data.banner.yen_carry_score, "", 0)}/100
              </div>
            </div>

            <div className="panel p-3 @[610px]/main:col-span-3 @[1100px]/main:col-span-1">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <ShieldAlert className="h-3.5 w-3.5 text-danger" />
                  L5 风险温度 & 黑天鹅
                </span>
                <span className="num">预警 {data.black_swan_alerts.length} 项</span>
              </div>
              {(() => {
                const l5Inputs = [
                  data.cycle_risk.recession_credit_radar.hy_oas_pct,
                  data.cycle_risk.recession_credit_radar.sahm_rule,
                  data.rates.us10y_decomposition.real_10y_tips,
                  data.cycle_risk.recession_credit_radar.vix,
                  data.banner.yen_carry_score,
                  data.banner.open_rai_score,
                  data.cycle_risk.dollar_smile.dxy_price,
                  data.banner.fedwatch_12m_bp,
                ];
                const presentCnt = l5Inputs.filter((v) => v != null && Number.isFinite(v)).length;
                const partial = presentCnt < l5Inputs.length - 1;
                return (
                  <>
                    <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-1">
                      <span className={`num text-lg font-bold leading-none ${riskColorClass(data.banner.risk_temperature)}`}>
                        {data.banner.risk_temperature.toFixed(0)}
                      </span>
                      <span className="text-2xs whitespace-nowrap text-faint">/ 100</span>
                      <span className="text-xs font-medium text-fg-strong">
                        {data.banner.risk_regime_label.split("（")[0]}
                      </span>
                      {partial && (
                        <span
                          className="shrink-0 rounded-xs border border-warn/50 bg-warn/10 px-1 py-0.2 text-2xs text-warn"
                          title={`部分海外 FRED 信用/衰退因子暂缺（当前覆盖 ${presentCnt}/${l5Inputs.length} 项），风险温度可能偏低，请结合 TIPS 与象限综合研判`}
                        >
                          覆盖 {presentCnt}/{l5Inputs.length}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 text-2xs text-muted">
                      TIPS {fmtVal(data.rates.us10y_decomposition.real_10y_tips, "%")} · HY OAS{" "}
                      {fmtVal(data.cycle_risk.recession_credit_radar.hy_oas_pct, "%")}
                    </div>
                  </>
                );
              })()}
            </div>
          </div>{renderMacroSignals(state)}{activeTab === "ic_calendar" && (
            <div className="space-y-4">
              <MacroICDebatePanel />

              <Panel
                title={
                  <span className="inline-flex items-center gap-1.5">
                    <Calendar className="h-3.5 w-3.5 text-accent" />
                    全球重磅宏观财经日历（前 2 日至未来 7 日 · 预期差监控）
                  </span>
                }
                meta={`共 ${data.calendar.length} 条 S/A/B 级重点事件 · 100% 国内无代理直连`}
              >
                <div className="overflow-x-auto p-3">
                  {data.calendar.length === 0 ? (
                    <div className="p-4 text-center text-xs text-faint">
                      暂无近期待公布宏观事件，请点击右上角「国内快刷」同步全球财经日历。
                    </div>
                  ) : (
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-line text-2xs text-faint">
                        <tr>
                          <th className="py-1.5 pr-2">北京时间</th>
                          <th className="py-1.5 pr-2">级别</th>
                          <th className="py-1.5 pr-2">国家/地区</th>
                          <th className="py-1.5 pr-2">重磅指标/事件</th>
                          <th className="py-1.5 pr-2 text-right">前值</th>
                          <th className="py-1.5 pr-2 text-right">预期</th>
                          <th className="py-1.5 pr-2 text-right">公布值</th>
                          <th className="py-1.5 text-right">预期差</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line/60">
                        {(() => {
                          // 过滤非宏观产品噪音并按「时间+核心事件名」去重（修复同一美联储讲话重复标错国家）
                          const seenCal = new Set<string>();
                          const cleanCal = data.calendar.filter((ev) => {
                            const nm = (ev.event_name || "").trim();
                            if (!nm || /停止运营|停服|上线公测|版本更新/.test(nm)) return false;
                            const normNm = nm.replace(/[\s，。,:：()（）]/g, "").slice(0, 24);
                            const key = `${ev.event_time}|${normNm}`;
                            if (seenCal.has(key)) return false;
                            seenCal.add(key);
                            return true;
                          });
                          return cleanCal.map((ev) => (
                          <tr key={ev.event_id} className="hover:bg-raised/40">
                            <td className="num whitespace-nowrap py-1.5 pr-2 text-2xs text-faint">
                              {ev.event_time}
                            </td>
                            <td className="py-1.5 pr-2">
                              <span
                                className={`rounded-xs px-1.5 py-0.5 text-2xs font-semibold ${
                                  ev.importance === "S"
                                    ? "bg-danger/15 text-danger"
                                    : ev.importance === "A"
                                      ? "bg-warn/15 text-warn"
                                      : "bg-surface text-muted"
                                }`}
                              >
                                {ev.importance}
                              </span>
                            </td>
                            <td className="whitespace-nowrap py-1.5 pr-2 text-fg">{ev.country}</td>
                            <td className="py-1.5 pr-2 font-medium text-fg-strong">{ev.event_name}</td>
                            <td className="num py-1.5 pr-2 text-right text-muted">
                              {ev.previous != null ? ev.previous : "—"}
                            </td>
                            <td className="num py-1.5 pr-2 text-right text-muted">
                              {ev.consensus != null ? ev.consensus : "—"}
                            </td>
                            <td className="num py-1.5 pr-2 text-right font-semibold text-fg-strong">
                              {ev.actual != null ? ev.actual : "待公布"}
                            </td>
                            <td
                              className={`num py-1.5 text-right text-2xs ${
                                ev.surprise_z == null
                                  ? "text-faint"
                                  : Math.abs(ev.surprise_z) >= 0.15
                                    ? "font-semibold text-warn"
                                    : "text-muted"
                              }`}
                            >
                              {ev.surprise_z != null ? fmtSigned(ev.surprise_z * 100, "%", 1) : "—"}
                            </td>
                          </tr>
                          ));
                        })()}
                      </tbody>
                    </table>
                  )}
                </div>
              </Panel>
            </div>
          )}
        </>
      )}
    </div>
  );
}
