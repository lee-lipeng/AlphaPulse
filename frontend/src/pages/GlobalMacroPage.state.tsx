import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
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

export { type MacroTab, fmtVal, fmtSigned, scoreColorClass, riskColorClass, pctClass };

export function useGlobalMacroPageState() {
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
      const written = `写入 ${res.written_series_rows} 条宏观序列、${res.written_cot_rows ?? 0} 条 COT 持仓、${res.written_calendar_events} 条财经日历`;
      if (res.ok) {
        toast.ok(`同步完成，${written}`);
      } else {
        toast.warn(`部分同步，${written}。未完整更新的来源有 ${res.unavailable_sources.join("、")}`);
      }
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
  return { navigate, activeTab, setActiveTab, showNetworkPanel, setShowNetworkPanel, proxyDraft,
    setProxyDraft, fredKeyDraft, setFredKeyDraft, busyAction, overviewQuery, data, tier1ChartRef,
    usdLiqChartRef, cnMoneyChartRef, yieldCurveChartRef, decompChartRef, quadrantChartRef,
    handleSync, handleSaveNetwork, handleClearProxy, handleClearFredKey, handleBlackSwanCheck,
  } as const;
}
