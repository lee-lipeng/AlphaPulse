/**
 * 全球宏观经济分析、资金流向与股市传导驾驶舱（/global-macro · 快捷键 G W）：
 * - 华尔街五层架构：L1 全球流动性管道 → L2 央行与美中利率三因子 → L3 桥水增长-通胀四象限与衰退雷达
 *   → L4 美元微笑与跨资产锚点 → L5 两级全球股市传导剧本（全球10大资产客观打分 + A股风格/全天候ETF/五维共振）；
 * - 严格优先国内无代理直连，同时提供可选独立的海外宏观代理与免费 FRED Key 加密配置面板；
 * - 集成独立 7 节点「华尔街全球宏观 AI 投委会」流式辩论与 9 项黑天鹅预警推送联动。
 */

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  Bell,
  Calendar,
  CheckCircle2,
  Compass,
  DollarSign,
  Droplets,
  Globe,
  Landmark,
  RefreshCw,
  Save,
  Settings2,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { MacroAnaloguesCard } from "../components/widgets/MacroAnaloguesCard";
import { MacroICDebatePanel } from "../components/widgets/MacroICDebatePanel";
import { GlobalMacroFlowsTab } from "../components/widgets/GlobalMacroFlowsTab";
import {
  BisCrossBorderLiquidityCard,
  FedWatchPathPanel,
  OecdImfBisPanel,
} from "../components/widgets/GlobalMacroPhase2Panels";
import {
  Button,
  Field,
  Input,
  Notice,
  PageHeader,
  Panel,
  SecretInput,
  Segmented,
  SkeletonMetrics,
  SkeletonTable,
} from "../components/ui/primitives";
import { useEChart } from "../hooks/useEChart";
import { api } from "../lib/api";
import { getDynamicChartPalette } from "../lib/chartTokens";
import { buildChartTooltip } from "../lib/echartsRegistry";
import { toast } from "../stores/toast";
import type { GlobalMacroOverviewResponse } from "../types/globalMacro";

type MacroTab = "playbook" | "liquidity" | "rates" | "cycle" | "flows" | "ic_calendar";

function fmtVal(val: number | null | undefined, suffix = "", digits = 2): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

function fmtSigned(val: number | null | undefined, suffix = "", digits = 1): string {
  if (val == null || Number.isNaN(val)) return "—";
  return `${val > 0 ? "+" : ""}${val.toFixed(digits)}${suffix}`;
}

function scoreColorClass(score: number): string {
  if (score >= 25) return "text-up";
  if (score >= 8) return "text-accent";
  if (score <= -25) return "text-down";
  if (score <= -8) return "text-warn";
  return "text-muted";
}

function riskColorClass(temp: number): string {
  if (temp <= 32) return "text-ok";
  if (temp <= 55) return "text-accent";
  if (temp <= 75) return "text-warn";
  return "text-danger";
}

function pctClass(pct: number): string {
  if (pct > 0.05) return "text-up";
  if (pct < -0.05) return "text-down";
  return "text-muted";
}

export function GlobalMacroPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<MacroTab>("playbook");
  const [showNetworkPanel, setShowNetworkPanel] = useState(false);
  const [proxyDraft, setProxyDraft] = useState("");
  const [fredKeyDraft, setFredKeyDraft] = useState("");
  const [busyAction, setBusyAction] = useState<string>("");

  const overviewQuery = useQuery({
    queryKey: ["global-macro-overview"],
    queryFn: ({ signal }) => api.getGlobalMacroOverview(true, { signal }),
    staleTime: 60_000,
    refetchInterval: (q) => (q.state.data?.sync_in_progress ? 5_000 : false),
    retry: 0,
  });

  const data: GlobalMacroOverviewResponse | undefined = overviewQuery.data;

  // === ECharts 1: Tier 1 全球 10 大资产顺逆风评分条形图 ===
  const tier1ChartRef = useEChart(
    (tokens) => {
      const items = data?.playbook.tier1_global_matrix ?? [];
      if (activeTab !== "playbook" || items.length === 0) return null;
      const sorted = [...items].sort((a, b) => a.score - b.score);
      return {
        tooltip: buildChartTooltip({
          trigger: "axis",
          axisPointer: { type: "shadow" },
        }),
        grid: { left: 12, right: 36, top: 12, bottom: 24, containLabel: true },
        xAxis: {
          type: "value",
          min: -100,
          max: 100,
          splitLine: { lineStyle: { color: tokens.line } },
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
        },
        yAxis: {
          type: "category",
          data: sorted.map((x) => x.name),
          axisLine: { lineStyle: { color: tokens.line } },
          axisLabel: { color: tokens.fg, fontSize: 11 },
        },
        series: [
          {
            name: "宏观顺逆风分",
            type: "bar",
            barWidth: 14,
            data: sorted.map((x) => ({
              value: x.score,
              itemStyle: {
                color:
                  x.score >= 25
                    ? tokens.up
                    : x.score >= 8
                      ? tokens.accent
                      : x.score <= -25
                        ? tokens.down
                        : x.score <= -8
                          ? tokens.warn
                          : tokens.muted,
                borderRadius: x.score >= 0 ? [0, 2, 2, 0] : [2, 0, 0, 2],
              },
            })),
            label: {
              show: true,
              position: "outside",
              color: tokens.fgStrong,
              fontSize: 10,
              fontFamily: tokens.fontMono,
              formatter: (p: { value?: number }) => {
                const v = Number(p.value ?? 0);
                return `${v > 0 ? "+" : ""}${v.toFixed(0)}`;
              },
            },
          },
        ],
      };
    },
    [data, activeTab]
  );

  // === ECharts 2: USD 净流动性管道历史曲线 (WALCL - TGA - RRP) ===
  const usdLiqChartRef = useEChart(
    (tokens) => {
      const hist = data?.liquidity.usd_net_liquidity.history ?? [];
      if (activeTab !== "liquidity" || hist.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        legend: {
          top: 4,
          textStyle: { color: tokens.muted, fontSize: 11 },
        },
        grid: { left: 56, right: 56, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((p) => p.date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: [
          {
            type: "value",
            name: "净流动性(B)",
            scale: true,
            nameTextStyle: { color: tokens.faint, fontSize: 10 },
            axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
            splitLine: { lineStyle: { color: tokens.line } },
          },
          {
            type: "value",
            name: "TGA/RRP(B)",
            scale: true,
            nameTextStyle: { color: tokens.faint, fontSize: 10 },
            axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
            splitLine: { show: false },
          },
        ],
        series: [
          {
            name: "美元净流动性",
            type: "line",
            yAxisIndex: 0,
            showSymbol: false,
            smooth: true,
            lineStyle: { width: 2.2, color: tokens.accent },
            data: hist.map((p) => p.net_liquidity_b),
          },
          {
            name: "财政部 TGA",
            type: "line",
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.4, color: tokens.warn, type: "dashed" },
            data: hist.map((p) => p.tga_b),
          },
          {
            name: "隔夜逆回购 RRP",
            type: "line",
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 1.4, color: tokens.ok },
            data: hist.map((p) => p.rrp_b),
          },
        ],
      };
    },
    [data, activeTab]
  );

  // === ECharts 3: 中国 M1/M2 与剪刀差组合图（100% 国内无代理可用） ===
  const cnMoneyChartRef = useEChart(
    (tokens) => {
      const hist = data?.liquidity.china_credit_pulse.history ?? [];
      if (activeTab !== "liquidity" || hist.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 44, right: 44, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((p) => p.date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono, formatter: "{value}%" },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: "M1-M2 剪刀差",
            type: "bar",
            barWidth: 8,
            data: hist.map((p) => {
              const pal = getDynamicChartPalette(tokens);
              return {
                value: p.scissors,
                itemStyle: { color: (p.scissors ?? 0) >= 0 ? pal.upBarSoft : pal.downBarSoft },
              };
            }),
          },
          {
            name: "M2 同比%",
            type: "line",
            showSymbol: false,
            lineStyle: { width: 2, color: tokens.warn },
            data: hist.map((p) => p.m2_yoy),
          },
          {
            name: "M1 同比%",
            type: "line",
            showSymbol: false,
            lineStyle: { width: 2, color: tokens.ok },
            data: hist.map((p) => p.m1_yoy),
          },
        ],
      };
    },
    [data, activeTab]
  );

  // === ECharts 4: 美中收益率曲线截面对比 (3M/2Y/5Y/10Y/30Y) ===
  const yieldCurveChartRef = useEChart(
    (tokens) => {
      if (activeTab !== "rates" || !data) return null;
      const us = data.rates.us_curve;
      const cn = data.rates.cn_curve;
      const tenors = ["3M", "2Y", "5Y", "10Y", "30Y"] as const;
      const usVals = [us["3M"], us["2Y"], us["5Y"], us["10Y"], us["30Y"]];
      const cnVals = [null, cn["2Y"], cn["5Y"], cn["10Y"], cn["30Y"]];
      if (usVals.every((v) => v == null) && cnVals.every((v) => v == null)) return null;
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 46, right: 20, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: [...tenors],
          axisLabel: { color: tokens.fg, fontSize: 11, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono, formatter: "{value}%" },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: "美国国债收益率%",
            type: "line",
            connectNulls: true,
            symbolSize: 7,
            lineStyle: { width: 2.2, color: tokens.danger },
            itemStyle: { color: tokens.danger },
            data: usVals,
          },
          {
            name: "中国国债收益率%",
            type: "line",
            connectNulls: true,
            symbolSize: 7,
            lineStyle: { width: 2.2, color: tokens.accent },
            itemStyle: { color: tokens.accent },
            data: cnVals,
          },
        ],
      };
    },
    [data, activeTab]
  );

  // === ECharts 5: 美债 10Y 三因子与中债 10Y 历史对比 ===
  const decompChartRef = useEChart(
    (tokens) => {
      const hist = data?.rates.us10y_decomposition.history ?? [];
      if (activeTab !== "rates" || hist.length === 0) return null;
      return {
        tooltip: buildChartTooltip(),
        legend: { top: 4, textStyle: { color: tokens.muted, fontSize: 11 } },
        grid: { left: 46, right: 20, top: 34, bottom: 26 },
        xAxis: {
          type: "category",
          data: hist.map((p) => p.date),
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          axisLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono, formatter: "{value}%" },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        series: [
          {
            name: "美债10Y名义",
            type: "line",
            showSymbol: false,
            lineStyle: { width: 2, color: tokens.danger },
            data: hist.map((p) => p.us10y),
          },
          {
            name: "10Y TIPS实际利率",
            type: "line",
            showSymbol: false,
            connectNulls: true,
            lineStyle: { width: 1.8, color: tokens.warn },
            data: hist.map((p) => p.real_tips),
          },
          {
            name: "10Y盈亏平衡通胀",
            type: "line",
            showSymbol: false,
            connectNulls: true,
            lineStyle: { width: 1.5, color: tokens.ok, type: "dashed" },
            data: hist.map((p) => p.breakeven),
          },
          {
            name: "中债10Y",
            type: "line",
            showSymbol: false,
            connectNulls: true,
            lineStyle: { width: 1.8, color: tokens.accent },
            data: hist.map((p) => p.cn10y),
          },
        ],
      };
    },
    [data, activeTab]
  );

  // === ECharts 6: 桥水增长-通胀四象限动态轨迹时钟 ===
  const quadrantChartRef = useEChart(
    (tokens) => {
      if (activeTab !== "cycle" || !data) return null;
      const q = data.cycle_risk.quadrant;
      const trail = q.trajectory.map((pt) => [pt.growth, pt.inflation, pt.month]);
      return {
        tooltip: buildChartTooltip({
          trigger: "item",
          formatter: (p: { value?: unknown[] }) => {
            const arr = Array.isArray(p.value) ? p.value : [];
            const g = Number(arr[0] ?? 0).toFixed(1);
            const inf = Number(arr[1] ?? 0).toFixed(1);
            const m = arr[2] ? String(arr[2]) : "当前实时定位";
            return `${m}<br/>增长动量：${g}<br/>通胀动量：${inf}`;
          },
        }),
        grid: { left: 48, right: 24, top: 28, bottom: 32 },
        xAxis: {
          type: "value",
          name: "增长动量 →",
          nameLocation: "middle",
          nameGap: 20,
          min: -100,
          max: 100,
          nameTextStyle: { color: tokens.faint, fontSize: 10 },
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        yAxis: {
          type: "value",
          name: "通胀动量 ↑",
          min: -100,
          max: 100,
          nameTextStyle: { color: tokens.faint, fontSize: 10 },
          axisLabel: { color: tokens.faint, fontSize: 10, fontFamily: tokens.fontMono },
          splitLine: { lineStyle: { color: tokens.line } },
        },
        graphic: [
          { type: "text", right: 32, top: 34, style: { text: "过热 / 再通胀", fill: tokens.warn, fontSize: 11 } },
          { type: "text", left: 56, top: 34, style: { text: "滞胀警戒", fill: tokens.down, fontSize: 11 } },
          { type: "text", right: 32, bottom: 40, style: { text: "复苏 / 金发姑娘", fill: tokens.up, fontSize: 11 } },
          { type: "text", left: 56, bottom: 40, style: { text: "衰退 / 通缩", fill: tokens.accent, fontSize: 11 } },
        ],
        series: [
          {
            name: "12M周期轨迹",
            type: "line",
            smooth: true,
            symbolSize: 5,
            lineStyle: { width: 1.5, color: tokens.muted, type: "dashed" },
            itemStyle: { color: tokens.muted },
            data: trail,
          },
          {
            name: "当前定位",
            type: "scatter",
            symbolSize: 16,
            itemStyle: { color: tokens.accent, borderColor: tokens.fgStrong, borderWidth: 2 },
            data: [[q.growth_score, q.inflation_score, "当前定位"]],
          },
        ],
      };
    },
    [data, activeTab]
  );

  const handleSync = async (scope: "all" | "domestic" | "overseas") => {
    setBusyAction(`sync-${scope}`);
    try {
      const res = await api.syncGlobalMacro({ scope });
      toast.ok(
        `同步完成：写入 ${res.written_series_rows} 条宏观序列、${res.written_cot_rows ?? 0} 条 COT 持仓、${res.written_calendar_events} 条财经日历`
      );
      await queryClient.invalidateQueries({ queryKey: ["global-macro-overview"] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "同步全球宏观数据失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleSaveNetwork = async () => {
    const pTrim = proxyDraft.trim();
    const kTrim = fredKeyDraft.trim();
    if (!pTrim && !kTrim) {
      toast.warn("请填写需要更新的代理地址或 FRED API Key；如需清除请点击对应清除按钮");
      return;
    }
    setBusyAction("save-net");
    try {
      const payload: { proxy_url?: string; fred_api_key?: string } = {};
      if (pTrim) payload.proxy_url = pTrim;
      if (kTrim) payload.fred_api_key = kTrim;
      await api.updateGlobalMacroNetworkConfig(payload);
      toast.ok("已加密保存海外宏观独立网络配置（仅作用于海外官方源，不影响国内行情）");
      setProxyDraft("");
      setFredKeyDraft("");
      await queryClient.invalidateQueries({ queryKey: ["global-macro-overview"] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存网络配置失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleClearProxy = async () => {
    setBusyAction("clear-proxy");
    try {
      await api.updateGlobalMacroNetworkConfig({ proxy_url: "" });
      toast.ok("已清除独立代理，恢复纯无代理直连模式");
      await queryClient.invalidateQueries({ queryKey: ["global-macro-overview"] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "清除代理失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleClearFredKey = async () => {
    setBusyAction("clear-fred");
    try {
      await api.updateGlobalMacroNetworkConfig({ fred_api_key: "" });
      toast.ok("已清除 FRED API Key，恢复免密 CSV 通道");
      await queryClient.invalidateQueries({ queryKey: ["global-macro-overview"] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "清除 FRED Key 失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleBlackSwanCheck = async (push: boolean) => {
    setBusyAction(push ? "alert-push" : "alert-check");
    try {
      const res = await api.checkGlobalMacroAlerts({ push, force: push });
      if (res.skipped) {
        toast.info(res.reason || "全球宏观黑天鹅推送当前处于关闭状态");
      } else if ((res.alert_count ?? 0) === 0) {
        toast.ok("全球宏观黑天鹅巡检通过：9 项风控红线均处于安全区间");
      } else {
        toast.warn(
          `检测到 ${res.alert_count ?? 0} 项全球宏观黑天鹅预警${
            push ? `，已触发 ${res.pushed_count ?? 0} 次通道推送` : ""
          }`
        );
      }
      await queryClient.invalidateQueries({ queryKey: ["global-macro-overview"] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "黑天鹅预警巡检失败");
    } finally {
      setBusyAction("");
    }
  };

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
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="panel p-3">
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

            <div className="panel p-3">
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

            <div className="panel p-3">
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

            <div className="panel p-3">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <Activity className="h-3.5 w-3.5 text-accent" />
                  Open-RAI 风险偏好
                </span>
                <span className="num">VIX {fmtVal(data.cycle_risk.recession_credit_radar.vix, "", 1)}</span>
              </div>
              <div className="mt-1.5 flex items-baseline gap-2">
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
                <span className="truncate text-xs font-medium text-fg-strong">
                  {(data.banner.open_rai_label || "待同步").split(" (")[0]}
                </span>
              </div>
              <div className="mt-1 text-2xs text-muted">
                FedWatch 12M {fmtSigned(data.banner.fedwatch_12m_bp, "bp", 0)} · 日元套息{" "}
                {fmtVal(data.banner.yen_carry_score, "", 0)}/100
              </div>
            </div>

            <div className="panel p-3">
              <div className="flex items-center justify-between text-2xs text-faint">
                <span className="inline-flex items-center gap-1">
                  <ShieldAlert className="h-3.5 w-3.5 text-danger" />
                  L5 风险温度 & 黑天鹅
                </span>
                <span className="num">预警 {data.black_swan_alerts.length} 项</span>
              </div>
              <div className="mt-1.5 flex items-baseline gap-2">
                <span className={`num text-lg font-bold leading-none ${riskColorClass(data.banner.risk_temperature)}`}>
                  {data.banner.risk_temperature.toFixed(0)}
                </span>
                <span className="text-2xs text-faint">/ 100</span>
                <span className="truncate text-xs font-medium text-fg-strong">
                  {data.banner.risk_regime_label.split("（")[0]}
                </span>
              </div>
              <div className="mt-1 text-2xs text-muted">
                TIPS {fmtVal(data.rates.us10y_decomposition.real_10y_tips, "%")} · HY OAS{" "}
                {fmtVal(data.cycle_risk.recession_credit_radar.hy_oas_pct, "%")}
              </div>
            </div>
          </div>

          {/* CIO 一句话总定调 + 黑天鹅风险提示条 */}
          <Notice tone={data.black_swan_alerts.length > 0 ? "warn" : "info"}>
            <div className="flex flex-col gap-1">
              <div className="text-xs font-medium text-fg-strong">
                CIO 宏观总定调：{data.banner.cio_headline}
              </div>
              {data.black_swan_alerts.length > 0 ? (
                <div className="flex flex-wrap gap-2 pt-0.5 text-2xs">
                  {data.black_swan_alerts.map((a) => (
                    <span
                      key={a.rule_type}
                      className="inline-flex items-center gap-1 rounded-[2px] border border-danger/40 bg-danger/10 px-2 py-0.5 text-danger"
                    >
                      <AlertTriangle className="h-3 w-3" />
                      [{a.severity}] {a.title}（{a.metric}）
                    </span>
                  ))}
                </div>
              ) : (
                <div className="inline-flex items-center gap-1 text-2xs text-ok">
                  <CheckCircle2 className="h-3 w-3" />
                  9 项全球宏观黑天鹅风控红线（HY OAS / 萨姆 / TIPS实际利率 / 美元抽水 / VIX / 离岸汇率 / 日元套息 / FedWatch再定价 / Open-RAI）当前均未触发。
                </div>
              )}
            </div>
          </Notice>

          {/* 6 大华尔街专业视图切换 */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="max-w-full overflow-x-auto pb-0.5">
              <Segmented
                value={activeTab}
                onChange={(v) => setActiveTab(v as MacroTab)}
                options={[
                  { value: "playbook", label: "全景与股市传导" },
                  { value: "liquidity", label: "流动性管道" },
                  { value: "rates", label: "央行与利率路径" },
                  { value: "cycle", label: "周期与衰退雷达" },
                  { value: "flows", label: "资金流与聪明钱" },
                  { value: "ic_calendar", label: "AI 投委会与日历" },
                ]}
              />
            </div>
            {(data.data_mode === "domestic_direct" || data.data_mode === "hybrid_direct") && (
              <span className="text-2xs text-warn">
                {data.data_mode === "hybrid_direct"
                  ? "已全维免代理直连国内 + NY Fed / 财政部TIPS / CBOE / ECB / BIS / OECD / IMF / CFTC；仅 FRED 信用利差/萨姆需可选海外通道"
                  : "当前为无代理国内直连底座；点「全量同步」或配置「海外通道」解锁联储管道与信用利差"}
              </span>
            )}
          </div>

          {/* ================================================================= */}
          {/* Tab 1: 全景与全球股市传导剧本                                       */}
          {/* ================================================================= */}
          {activeTab === "playbook" && (
            <div className="space-y-4">
              {/* 全球跨资产实时锚点带 */}
              {data.cross_asset_anchors.length > 0 && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-1.5">
                      <Activity className="h-3.5 w-3.5 text-accent" />
                      全球跨市场实时定价锚（股指 · 汇率 · 铜金比 · 能源）
                    </span>
                  }
                  meta="100% 国内免代理毫秒级直连"
                >
                  <div className="grid grid-cols-2 gap-2 p-3 sm:grid-cols-3 lg:grid-cols-6">
                    {data.cross_asset_anchors.map((a) => (
                      <div key={a.code} className="rounded-[3px] border border-line bg-canvas px-2.5 py-2">
                        <div className="flex items-center justify-between gap-1 text-2xs text-faint">
                          <span className="truncate">{a.name}</span>
                          <span className="shrink-0">{a.category}</span>
                        </div>
                        <div className="mt-1 flex items-baseline justify-between gap-2">
                          <span className="num text-sm font-semibold text-fg-strong">{a.price}</span>
                          <span className={`num text-xs font-medium ${pctClass(a.pct_chg)}`}>
                            {a.pct_chg > 0 ? "+" : ""}
                            {a.pct_chg.toFixed(2)}%
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </Panel>
              )}

              {/* Tier 1 全球 10 大资产传导矩阵 + Tier 2 A股与全天候落地 */}
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <Panel
                  className="xl:col-span-7"
                  title="Tier 1 · 全球 10 大资产与股市顺逆风评分（核心定价层）"
                  meta="融合流动性、TIPS 实际利率、增长-通胀象限与美元微笑（透明可审计因子打分）"
                >
                  <div className="p-3">
                    <div ref={tier1ChartRef} className="h-[320px] w-full" />
                    <div className="mt-3 overflow-x-auto">
                      <table className="w-full text-left text-xs">
                        <thead className="border-b border-line text-2xs text-faint">
                          <tr>
                            <th className="py-1.5 pr-2">资产 / 市场</th>
                            <th className="py-1.5 pr-2">分组</th>
                            <th className="py-1.5 pr-2 text-right">顺逆风分</th>
                            <th className="py-1.5 pr-2">定调</th>
                            <th className="py-1.5 pr-2">核心传导逻辑</th>
                            <th className="py-1.5 text-right">场内ETF</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-line/60">
                          {data.playbook.tier1_global_matrix.map((row) => (
                            <tr key={row.asset_id} className="hover:bg-raised/40">
                              <td className="py-1.5 pr-2 font-medium text-fg-strong">{row.name}</td>
                              <td className="py-1.5 pr-2 text-2xs text-faint">{row.group}</td>
                              <td className={`num py-1.5 pr-2 text-right font-semibold ${scoreColorClass(row.score)}`}>
                                {row.score > 0 ? "+" : ""}
                                {row.score.toFixed(0)}
                              </td>
                              <td className={`py-1.5 pr-2 text-2xs font-medium ${scoreColorClass(row.score)}`}>
                                {row.stance}
                              </td>
                              <td className="py-1.5 pr-2 text-2xs text-muted">{row.driver}</td>
                              <td className="py-1.5 text-right">
                                {row.etf_proxy ? (
                                  <button
                                    type="button"
                                    onClick={() => navigate(`/technical/${encodeURIComponent(row.etf_proxy)}`)}
                                    className="num text-2xs text-accent hover:underline"
                                  >
                                    {row.etf_proxy}
                                  </button>
                                ) : (
                                  <span className="text-2xs text-faint">—</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </Panel>

                <div className="space-y-4 xl:col-span-5">
                  {/* Tier 2: A股与国内全天候落地映射 */}
                  <Panel
                    title="Tier 2 · 港A股风格倾斜与内外共振诊断"
                    meta="将全球宏观资金流映射至 A 股主线与国内场内全天候 ETF"
                  >
                    <div className="space-y-3 p-3">
                      <div className="rounded-[3px] border border-accent/35 bg-canvas p-2.5 text-xs leading-relaxed text-fg">
                        <div className="text-2xs font-semibold text-accent">
                          全球宏观 × A股五维晴雨表 交叉诊断
                        </div>
                        <div className="mt-1">{data.playbook.a_share_cross_verification.diagnosis}</div>
                      </div>

                      <div className="space-y-2">
                        {data.playbook.tier2_a_share_styles.map((st, idx) => (
                          <div key={idx} className="rounded-[3px] border border-line bg-canvas p-2.5">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-semibold text-fg-strong">{st.style}</span>
                              <span className="rounded-[2px] border border-accent/35 bg-accent/10 px-1.5 py-0.5 text-2xs font-medium text-accent">
                                {st.bias}
                              </span>
                            </div>
                            <div className="mt-1 text-2xs text-muted">{st.rationale}</div>
                            <div className="num mt-1 text-2xs text-faint">参考标尺：{st.etf}</div>
                          </div>
                        ))}
                      </div>
                    </div>
                  </Panel>

                  {/* Top 3 机会 vs Top 3 尾部风险 */}
                  <Panel title="前瞻机会与尾部风险（附量化证伪红线）">
                    <div className="space-y-3 p-3">
                      <div>
                        <div className="mb-1.5 inline-flex items-center gap-1 text-xs font-semibold text-up">
                          <TrendingUp className="h-3.5 w-3.5" />
                          Top 3 潜在顺风机会
                        </div>
                        <div className="space-y-1.5">
                          {data.playbook.opportunities.map((o, i) => (
                            <div key={i} className="rounded-[3px] border border-up/25 bg-canvas p-2 text-2xs">
                              <div className="font-semibold text-fg-strong">{o.title}</div>
                              <div className="mt-0.5 text-muted">{o.logic}</div>
                              <div className="mt-0.5 text-faint">证伪线：{o.falsification}</div>
                            </div>
                          ))}
                        </div>
                      </div>

                      <div>
                        <div className="mb-1.5 inline-flex items-center gap-1 text-xs font-semibold text-down">
                          <TrendingDown className="h-3.5 w-3.5" />
                          Top 3 核心尾部风险
                        </div>
                        <div className="space-y-1.5">
                          {data.playbook.risks.map((r, i) => (
                            <div key={i} className="rounded-[3px] border border-down/25 bg-canvas p-2 text-2xs">
                              <div className="font-semibold text-fg-strong">{r.title}</div>
                              <div className="mt-0.5 text-muted">{r.logic}</div>
                              <div className="mt-0.5 text-faint">解除条件：{r.falsification}</div>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  </Panel>
                </div>
              </div>
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 2: 全球流动性与资金管道                                         */}
          {/* ================================================================= */}
          {activeTab === "liquidity" && (
            <div className="space-y-4">
              {/* 美联储美元净流动性精准管道 */}
              <Panel
                title="美联储美元净流动性管道（USD Net Liquidity = WALCL − WDTGAL − ON RRP）"
                meta={
                  data.liquidity.usd_net_liquidity.available
                    ? `截至 ${data.liquidity.usd_net_liquidity.as_of} · 单位：十亿美元 (USD Billions)`
                    : "需同步 FRED / NY Fed / US Treasury 官方源"
                }
              >
                <div className="space-y-3 p-3">
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
                    {[
                      { label: "USD 净流动性", val: fmtVal(data.liquidity.usd_net_liquidity.net_liquidity_b, "B", 1), sub: `13W ${fmtSigned(data.liquidity.usd_net_liquidity.delta_13w_b, "B", 0)}` },
                      {
                        label:
                          data.liquidity.usd_net_liquidity.fed_assets_source === "nyfed_soma"
                            ? "联储 SOMA 持仓"
                            : "美联储总资产 WALCL",
                        val: fmtVal(data.liquidity.usd_net_liquidity.fed_assets_b, "B", 1),
                        sub:
                          data.liquidity.usd_net_liquidity.fed_assets_source === "nyfed_soma"
                            ? "NY Fed SOMA（免代理直连）"
                            : "H.4.1 周三存量",
                      },
                      { label: "财政部账户 TGA", val: fmtVal(data.liquidity.usd_net_liquidity.tga_b, "B", 1), sub: "回补=抽水 / 释放=注水" },
                      { label: "隔夜逆回购 ON RRP", val: fmtVal(data.liquidity.usd_net_liquidity.rrp_b, "B", 1), sub: "货基缓冲垫余量" },
                      { label: "银行准备金 WRBWFRBL", val: fmtVal(data.liquidity.usd_net_liquidity.bank_reserves_b, "B", 1), sub: "红线 < 2900B" },
                      {
                        label: "紧急管道 (SRF/贴现)",
                        val: `${fmtVal(data.liquidity.usd_net_liquidity.srf_usage_b, "B", 1)} / ${fmtVal(data.liquidity.usd_net_liquidity.discount_window_b, "B", 1)}`,
                        sub: `状态：${data.liquidity.usd_net_liquidity.plumbing_stress_level}`,
                      },
                    ].map((card, i) => (
                      <div key={i} className="rounded-[3px] border border-line bg-canvas p-2.5">
                        <div className="text-2xs text-faint">{card.label}</div>
                        <div className="num mt-1 text-sm font-semibold text-fg-strong">{card.val}</div>
                        <div className="mt-0.5 text-2xs text-muted">{card.sub}</div>
                      </div>
                    ))}
                  </div>

                  {data.liquidity.usd_net_liquidity.plumbing_flags.length > 0 && (
                    <Notice tone="warn">
                      {data.liquidity.usd_net_liquidity.plumbing_flags.join("；")}
                    </Notice>
                  )}

                  {data.liquidity.usd_net_liquidity.history.length > 0 ? (
                    <div ref={usdLiqChartRef} className="h-[300px] w-full" />
                  ) : (
                    <div className="rounded-[3px] border border-dashed border-line bg-canvas p-6 text-center text-xs text-muted">
                      {data.liquidity.usd_net_liquidity.tga_b != null || data.liquidity.usd_net_liquidity.rrp_b != null
                        ? "已直连获取财政部 TGA 与纽约联储 ON RRP，点击右上角「全量同步」补充联储周度资产持仓后即可绘制美元净流动性曲线。"
                        : "美联储周度资产负债表与 TGA/RRP 尚未同步，请点击右上角「全量同步」。"}
                    </div>
                  )}
                </div>
              </Panel>

              {/* 中国内生信用脉冲（100% 无代理可用）+ G4 央行扩表脉冲 */}
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <Panel
                  className="xl:col-span-7"
                  title="中国货币供应（M1 / M2 剪刀差）与内生信用脉冲"
                  meta={`100% 国内无代理直连 · 截至 ${data.liquidity.china_credit_pulse.as_of || "待同步"}`}
                >
                  <div className="space-y-3 p-3">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                      <div className="rounded-[3px] border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">M2 / M1 同比</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.m2_yoy, "%", 1)} /{" "}
                          {fmtVal(data.liquidity.china_credit_pulse.m1_yoy, "%", 1)}
                        </div>
                        <div className="num text-2xs text-accent">
                          剪刀差 {fmtSigned(data.liquidity.china_credit_pulse.m1_m2_scissors, "%", 1)}
                        </div>
                      </div>
                      <div className="rounded-[3px] border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">社融当月 / 近3月</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.social_fin_latest_yi, "亿", 0)}
                        </div>
                        <div className="num text-2xs text-muted">
                          3M 累计 {fmtVal(data.liquidity.china_credit_pulse.social_fin_3m_yi, "亿", 0)}
                        </div>
                      </div>
                      <div className="rounded-[3px] border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">1Y / 5Y LPR · 存准</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.lpr_1y, "%")} /{" "}
                          {fmtVal(data.liquidity.china_credit_pulse.lpr_5y, "%")}
                        </div>
                        <div className="num text-2xs text-muted">
                          大型存准 {fmtVal(data.liquidity.china_credit_pulse.rrr_large, "%", 2)}
                        </div>
                      </div>
                      <div className="rounded-[3px] border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">外汇 / 黄金储备</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.fx_reserves_usd_yi, "亿$", 0)}
                        </div>
                        <div className="num text-2xs text-warn">
                          黄金 {fmtVal(data.liquidity.china_credit_pulse.gold_reserves_wan_oz, "万盎司", 0)}
                        </div>
                      </div>
                    </div>

                    {data.liquidity.china_credit_pulse.history.length > 0 ? (
                      <div ref={cnMoneyChartRef} className="h-[260px] w-full" />
                    ) : (
                      <div className="p-4 text-center text-xs text-faint">请点击「国内快刷」拉取 M1/M2 序列</div>
                    )}
                  </div>
                </Panel>

                <Panel
                  className="xl:col-span-5"
                  title="G5 主要央行广义流动性脉冲（Fed · ECB · BoJ · PBoC · BoE）"
                  meta="≥3 家同步扩表构成强顺风，≥3 家缩表构成估值逆风"
                >
                  <div className="overflow-x-auto p-3">
                    {data.liquidity.cb_balance_pulses.length === 0 ? (
                      <div className="p-4 text-center text-xs text-faint">暂无央行资产负债表脉冲数据</div>
                    ) : (
                      <table className="w-full min-w-[360px] text-left text-xs">
                        <thead className="border-b border-line text-2xs text-faint">
                          <tr>
                            <th className="py-1.5">央行维度</th>
                            <th className="py-1.5 text-right">最新存量/增速</th>
                            <th className="py-1.5 text-right">3M动量</th>
                            <th className="py-1.5 text-right">状态</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-line/60">
                          {data.liquidity.cb_balance_pulses.map((cb) => (
                            <tr key={cb.series_id}>
                              <td className="py-2">
                                <div className="font-medium text-fg-strong">{cb.label}</div>
                                <div className="text-2xs text-faint">{cb.obs_date || "—"}</div>
                              </td>
                              <td className="num py-2 text-right text-fg">
                                {cb.value} <span className="text-2xs text-faint">{cb.unit}</span>
                              </td>
                              <td
                                className={`num py-2 text-right ${
                                  cb.momentum_3m != null
                                    ? cb.momentum_3m > 0.2
                                      ? "text-up"
                                      : cb.momentum_3m < -0.2
                                        ? "text-down"
                                        : "text-muted"
                                    : "text-muted"
                                }`}
                              >
                                {fmtSigned(cb.momentum_3m, "%", 2)}
                              </td>
                              <td className="py-2 text-right">
                                <span
                                  className={`rounded-[2px] px-1.5 py-0.5 text-2xs font-medium ${
                                    cb.stance.includes("扩表")
                                      ? "bg-up/15 text-up"
                                      : "bg-warn/15 text-warn"
                                  }`}
                                >
                                  {cb.stance}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                </Panel>
              </div>

              <BisCrossBorderLiquidityCard bisUsd={data.liquidity.bis_cross_border_usd} />
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 3: 央行政策利率、自研 FedWatch 与美债三因子曲线                    */}
          {/* ================================================================= */}
          {activeTab === "rates" && (
            <div className="space-y-4">
              <FedWatchPathPanel fedwatch={data.rates.fedwatch} />

              {/* 美中收益率曲线 + 美债10Y三因子拆解 */}
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <Panel
                  className="xl:col-span-5"
                  title="美中主权收益率曲线与 20 日曲线形态"
                  meta={`US ${data.rates.us_curve.as_of || "—"} · CN ${data.rates.cn_curve.as_of || "—"}${data.rates.spreads.eu_10y != null ? ` · 欧元区10Y ${data.rates.spreads.eu_10y.toFixed(2)}%` : ""}`}
                >
                  <div className="space-y-2.5 p-3">
                    <div ref={yieldCurveChartRef} className="h-[230px] w-full" />
                    <div className="rounded-[3px] border border-line bg-canvas p-2.5 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2 font-medium text-fg-strong">
                        <span>{data.rates.curve_regime.label}</span>
                        <span className="num text-2xs text-muted">
                          2Y {fmtSigned(data.rates.curve_regime.us2y_chg_20d_bp, "bp", 0)} · 10Y{" "}
                          {fmtSigned(data.rates.curve_regime.us10y_chg_20d_bp, "bp", 0)}
                        </span>
                      </div>
                      <div className="mt-1 text-2xs text-muted">{data.rates.curve_regime.implication}</div>
                    </div>
                  </div>
                </Panel>

                <Panel
                  className="xl:col-span-7"
                  title="美债 10Y 三因子结构拆解（名义 = TIPS 实际利率 + 盈亏平衡通胀 · 叠加期限溢价）"
                  meta="美国财政部官方每日 TIPS 直连 + Rates Desk 剖析"
                >
                  <div className="space-y-2.5 p-3">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                      {[
                        { label: "美债 10Y 名义", val: fmtVal(data.rates.us10y_decomposition.nominal_10y, "%") },
                        { label: "10Y TIPS 实际", val: fmtVal(data.rates.us10y_decomposition.real_10y_tips, "%") },
                        { label: "10Y 盈亏平衡通胀", val: fmtVal(data.rates.us10y_decomposition.breakeven_10y, "%") },
                        { label: "5Y5Y 远期通胀", val: fmtVal(data.rates.us10y_decomposition.forward_5y5y, "%") },
                        { label: "10Y 期限溢价", val: fmtVal(data.rates.us10y_decomposition.term_premium_10y, "%") },
                      ].map((m, i) => (
                        <div key={i} className="rounded-[3px] border border-line bg-canvas px-2 py-1.5">
                          <div className="text-2xs text-faint">{m.label}</div>
                          <div className="num mt-0.5 text-sm font-semibold text-fg-strong">{m.val}</div>
                        </div>
                      ))}
                    </div>
                    <div ref={decompChartRef} className="h-[225px] w-full" />
                  </div>
                </Panel>
              </div>

              {/* 全球主要央行政策利率矩阵 */}
              <Panel
                title={
                  <span className="inline-flex items-center gap-1.5">
                    <Landmark className="h-3.5 w-3.5 text-accent" />
                    全球主要央行政策利率矩阵与加降息扩散指数
                  </span>
                }
                meta={data.rates.cb_diffusion.label}
              >
                <div className="overflow-x-auto p-3">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-line text-2xs text-faint">
                      <tr>
                        <th className="py-1.5 pr-3">中央银行</th>
                        <th className="py-1.5 pr-3 text-right">最新政策利率</th>
                        <th className="py-1.5 pr-3 text-right">近 6M 变动</th>
                        <th className="py-1.5 pr-3">政策周期</th>
                        <th className="py-1.5 pr-3 text-right">对应 CPI 同比</th>
                        <th className="py-1.5 pr-3 text-right">实际政策利率</th>
                        <th className="py-1.5 text-right">统计期</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line/60">
                      {data.rates.central_banks.map((cb) => (
                        <tr key={cb.series_id} className="hover:bg-raised/40">
                          <td className="py-1.5 pr-3 font-medium text-fg-strong">{cb.name}</td>
                          <td className="num py-1.5 pr-3 text-right font-semibold text-fg-strong">
                            {cb.rate_pct.toFixed(2)}%
                          </td>
                          <td
                            className={`num py-1.5 pr-3 text-right ${
                              cb.chg_6m_bp < 0 ? "text-up" : cb.chg_6m_bp > 0 ? "text-down" : "text-muted"
                            }`}
                          >
                            {fmtSigned(cb.chg_6m_bp, "bp", 0)}
                          </td>
                          <td className="py-1.5 pr-3 text-2xs text-muted">{cb.stance}</td>
                          <td className="num py-1.5 pr-3 text-right text-muted">
                            {fmtVal(cb.cpi_yoy, "%", 1)}
                          </td>
                          <td className="num py-1.5 pr-3 text-right text-fg">
                            {fmtSigned(cb.real_policy_rate, "%", 2)}
                          </td>
                          <td className="num py-1.5 text-right text-2xs text-faint">{cb.obs_date}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 4: 桥水四象限、OECD CLI、IMF WEO 与衰退/债务雷达                   */}
          {/* ================================================================= */}
          {activeTab === "cycle" && (
            <div className="space-y-4">
              {/* 桥水增长-通胀动态轨迹 + 衰退信用雷达 */}
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <Panel
                  className="xl:col-span-6"
                  title="桥水增长-通胀四象限动态周期时钟（近 12 个月轨迹）"
                  meta={data.cycle_risk.quadrant.label}
                >
                  <div className="space-y-2 p-3">
                    <div ref={quadrantChartRef} className="h-[280px] w-full" />
                    <div className="grid grid-cols-2 gap-2 text-2xs">
                      <div className="rounded-[3px] border border-line bg-canvas p-2">
                        <div className="font-semibold text-fg-strong">增长轴可审计因子</div>
                        <div className="mt-1 space-y-0.5 text-muted">
                          {data.cycle_risk.quadrant.growth_signals.map((s) => (
                            <div key={s.name} className="flex justify-between">
                              <span>{s.name}</span>
                              <span className="num">
                                {s.value} ({fmtSigned(s.score, "", 0)})
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                      <div className="rounded-[3px] border border-line bg-canvas p-2">
                        <div className="font-semibold text-fg-strong">通胀轴可审计因子</div>
                        <div className="mt-1 space-y-0.5 text-muted">
                          {data.cycle_risk.quadrant.inflation_signals.map((s) => (
                            <div key={s.name} className="flex justify-between">
                              <span>{s.name}</span>
                              <span className="num">
                                {s.value} ({fmtSigned(s.score, "", 0)})
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  </div>
                </Panel>

                <Panel
                  className="xl:col-span-6"
                  title="华尔街衰退预警、信用利差与财政债务雷达"
                  meta={data.cycle_risk.risk_regime_label}
                >
                  <div className="space-y-3 p-3">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                      {[
                        { label: "CBOE VIX 恐慌指数", val: fmtVal(data.cycle_risk.recession_credit_radar.vix, "", 2), sub: "CBOE 官方日频直连" },
                        { label: "高收益债 HY OAS", val: fmtVal(data.cycle_risk.recession_credit_radar.hy_oas_pct, "%"), sub: `5日 ${fmtSigned(data.cycle_risk.recession_credit_radar.hy_oas_5d_chg_bp, "bp", 0)}` },
                        { label: "萨姆衰退规则", val: fmtVal(data.cycle_risk.recession_credit_radar.sahm_rule, "pp"), sub: "红线 >= 0.50pp" },
                        { label: "SLOOS 贷款收紧", val: fmtVal(data.cycle_risk.recession_credit_radar.sloos_ci_tightening, "%", 1), sub: "领先盈利 2-4 季度" },
                        { label: "芝加哥 NFCI / 圣路易斯 FSI", val: `${fmtVal(data.cycle_risk.recession_credit_radar.nfci)} / ${fmtVal(data.cycle_risk.recession_credit_radar.stlfsi)}`, sub: "<0 宽松 · >0 收紧" },
                        { label: "美国联邦债务 / 付息率", val: `${fmtVal(data.cycle_risk.recession_credit_radar.us_debt_trillions, "T$")} / ${fmtVal(data.cycle_risk.recession_credit_radar.us_debt_avg_rate_pct, "%")}`, sub: "财政主导压力" },
                        { label: "中国 GDP / 制造业 PMI", val: `${fmtVal(data.cycle_risk.recession_credit_radar.cn_gdp_yoy, "%", 1)} / ${fmtVal(data.cycle_risk.recession_credit_radar.cn_pmi_mfg, "", 1)}`, sub: `CPI ${fmtVal(data.cycle_risk.recession_credit_radar.cn_cpi_yoy, "%", 1)} · PPI ${fmtVal(data.cycle_risk.recession_credit_radar.cn_ppi_yoy, "%", 1)}` },
                        { label: "美国 CPI / 核心 PCE", val: `${fmtVal(data.cycle_risk.recession_credit_radar.us_cpi_yoy, "%", 1)} / ${fmtVal(data.cycle_risk.recession_credit_radar.us_core_pce_yoy, "%", 1)}`, sub: `失业率 ${fmtVal(data.cycle_risk.recession_credit_radar.us_unrate, "%", 1)}` },
                        { label: "德国 IFO / 日本 CPI", val: `${fmtVal(data.cycle_risk.recession_credit_radar.de_ifo, "", 1)} / ${fmtVal(data.cycle_risk.recession_credit_radar.jp_cpi_yoy, "%", 1)}`, sub: "欧日实体风向" },
                      ].map((item, idx) => (
                        <div key={idx} className="rounded-[3px] border border-line bg-canvas p-2.5">
                          <div className="text-2xs text-faint">{item.label}</div>
                          <div className="num mt-0.5 text-sm font-semibold text-fg-strong">{item.val}</div>
                          <div className="mt-0.5 text-2xs text-muted">{item.sub}</div>
                        </div>
                      ))}
                    </div>

                    <div className="rounded-[3px] border border-warn/30 bg-canvas p-2.5 text-xs">
                      <div className="font-semibold text-fg-strong">
                        美元微笑定位：{data.cycle_risk.dollar_smile.label}
                      </div>
                      <div className="mt-1 text-2xs text-muted">{data.cycle_risk.dollar_smile.description}</div>
                    </div>
                  </div>
                </Panel>
              </div>

              <OecdImfBisPanel
                oecd={data.cycle_risk.oecd_cli}
                imf={data.cycle_risk.imf_weo}
                bisDebt={data.cycle_risk.bis_debt_radar}
              />

              <MacroAnaloguesCard />
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 5: 华尔街资金流、Open-RAI、日元套息与 CFTC COT 聪明钱             */}
          {/* ================================================================= */}
          {activeTab === "flows" && (
            <GlobalMacroFlowsTab openRai={data.cycle_risk.open_rai} flows={data.flows_positioning} />
          )}

          {/* ================================================================= */}
          {/* Tab 4: 独立华尔街全球宏观 AI 投委会 + 全球重磅财经日历                 */}
          {/* ================================================================= */}
          {activeTab === "ic_calendar" && (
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
                        {data.calendar.map((ev) => (
                          <tr key={ev.event_id} className="hover:bg-raised/40">
                            <td className="num whitespace-nowrap py-1.5 pr-2 text-2xs text-faint">
                              {ev.event_time}
                            </td>
                            <td className="py-1.5 pr-2">
                              <span
                                className={`rounded-[2px] px-1.5 py-0.5 text-2xs font-semibold ${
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
                        ))}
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
