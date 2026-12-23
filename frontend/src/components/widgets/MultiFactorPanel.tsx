/**
 * 横截面多因子加权复合打分选股组件（P1-3 · MultiFactorPanel）：
 * 突破传统 AND/OR 硬阈值一票否决局限，支持 Rank 百分位 / 去极值 Z-Score 标准化、
 * 行业中性化与自定义权重编排，输出 TOP N 领跑标的与逐因子贡献度分解。
 */

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Compass, Plus, SlidersHorizontal, Sparkles, Trash2 } from "lucide-react";
import { api } from "../../lib/api";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
import type {
  MultiFactorPreset,
  MultiFactorScoreResponse,
  MultiFactorWeightItem,
  ScreenerStrategiesResponse,
} from "../../types/market";
import { Button, NumberInput, Segmented, Select, Switch, interactiveRowProps } from "../ui/primitives";

const DEFAULT_PRESETS: MultiFactorPreset[] = [
  {
    preset_id: "mf_trend_balanced",
    name: "全天候趋势成长均衡",
    description: "RPS60 + 超额收益 + VCP 蓄势 + 主力净流 + 低上方套牢",
    standardize: "rank",
    industry_neutral: true,
    factors: [
      { field: "rps60", weight: 30, direction: "desc" },
      { field: "rs_excess_20d", weight: 20, direction: "desc" },
      { field: "vcp_score", weight: 20, direction: "desc" },
      { field: "main_net_5d_wan", weight: 15, direction: "desc" },
      { field: "overhead_supply_pct", weight: 15, direction: "asc" },
    ],
  },
  {
    preset_id: "mf_rs_low_resistance",
    name: "强势动量轻阻力领跑",
    description: "RPS20 + 超额收益 + 低上方套牢 + 高获利盘 + 量比",
    standardize: "rank",
    industry_neutral: false,
    factors: [
      { field: "rps20", weight: 35, direction: "desc" },
      { field: "rs_excess_20d", weight: 25, direction: "desc" },
      { field: "overhead_supply_pct", weight: 20, direction: "asc" },
      { field: "profit_ratio", weight: 10, direction: "desc" },
      { field: "volume_ratio", weight: 10, direction: "desc" },
    ],
  },
  {
    preset_id: "mf_left_value_margin",
    name: "低估安全边际左侧潜伏",
    description: "低 PE/PB + 充分回撤 + 筹码集中 + 缩量企稳",
    standardize: "rank",
    industry_neutral: true,
    factors: [
      { field: "pe_ttm", weight: 30, direction: "asc" },
      { field: "pb", weight: 20, direction: "asc" },
      { field: "drawdown_60d", weight: 20, direction: "asc" },
      { field: "chip_conc90", weight: 15, direction: "asc" },
      { field: "volume_ratio", weight: 15, direction: "asc" },
    ],
  },
];

export function MultiFactorPanel({
  fieldCatalog,
  presets,
  universeScope,
  excludeSt,
  excludeBse,
}: {
  fieldCatalog: ScreenerStrategiesResponse["field_catalog"];
  presets?: MultiFactorPreset[];
  universeScope: "core" | "watchlist" | "lake";
  excludeSt: boolean;
  excludeBse: boolean;
}) {
  const navigate = useNavigate();
  const presetList = presets && presets.length > 0 ? presets : DEFAULT_PRESETS;
  const [presetName, setPresetName] = useState(presetList[0].name);
  const [factors, setFactors] = useState<MultiFactorWeightItem[]>(presetList[0].factors);
  const [standardize, setStandardize] = useState<"rank" | "zscore">(presetList[0].standardize);
  const [industryNeutral, setIndustryNeutral] = useState<boolean>(presetList[0].industry_neutral);
  const [minAmountYi, setMinAmountYi] = useState("1");
  const [topN, setTopN] = useState("25");
  const [excludeRedRisk, setExcludeRedRisk] = useState(true);
  const [onlyRrgStrong, setOnlyRrgStrong] = useState(false);
  const [macroTailwindBoost, setMacroTailwindBoost] = useState(true);
  const [result, setResult] = useState<MultiFactorScoreResponse | null>(null);

  const adaptiveQuery = useQuery({
    queryKey: ["macro-adaptive-screener-profile"],
    queryFn: ({ signal }) => api.getMacroAdaptiveScreenerProfile({ signal }),
    staleTime: 60_000,
  });

  const mutation = useMutation({
    mutationFn: () =>
      api.runMultiFactorScreen({
        preset_name: presetName,
        factors,
        standardize,
        industry_neutral: industryNeutral,
        universe_scope: universeScope,
        exclude_st: excludeSt,
        exclude_bse: excludeBse,
        min_amount_yi: Number(minAmountYi) || 0,
        top_n: Number(topN) || 25,
        exclude_red_risk: excludeRedRisk,
        only_rrg_strong: onlyRrgStrong,
        macro_tailwind_boost: macroTailwindBoost,
      }),
    onSuccess: (res) => {
      setResult(res);
      toast.ok(`多因子打分完成：扫描 ${res.scanned_count} 股，输出 TOP ${res.matched_count}`);
    },
    onError: (err: Error) => {
      toast.error(err.message || "多因子打分执行失败");
    },
  });

  const applyAdaptiveProfile = () => {
    const prof = adaptiveQuery.data;
    if (!prof) return;
    setPresetName(prof.preset_name);
    setFactors(prof.factors.map((x) => ({ ...x })));
    setStandardize(prof.standardize);
    setIndustryNeutral(prof.industry_neutral);
    setExcludeRedRisk(prof.recommended_filters.exclude_red_risk);
    setOnlyRrgStrong(prof.recommended_filters.only_rrg_strong);
    setMacroTailwindBoost(prof.recommended_filters.macro_tailwind_boost);
    toast.ok(`已装载「${prof.preset_name}」因子权重与跨模块过滤模板`);
  };

  const applyPreset = (p: MultiFactorPreset) => {
    setPresetName(p.name);
    setFactors(p.factors.map((x) => ({ ...x })));
    setStandardize(p.standardize);
    setIndustryNeutral(p.industry_neutral);
  };

  const totalWeight = factors.reduce((acc, f) => acc + (Number(f.weight) || 0), 0);

  return (
    <div className="panel">
      <div className="panel-head flex-wrap gap-2">
        <span className="panel-title inline-flex items-center gap-1.5">
          <SlidersHorizontal className="h-3.5 w-3.5 text-accent" />
          多因子加权复合打分选股（Rank / Z-Score · 行业中性化）
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          {adaptiveQuery.data && (
            <button
              type="button"
              onClick={applyAdaptiveProfile}
              title={adaptiveQuery.data.rationale}
              className="inline-flex items-center gap-1 rounded-[3px] border border-ok/60 bg-ok/10 px-2 py-0.5 text-2xs font-medium text-ok transition-colors hover:bg-ok/20"
            >
              <Compass className="h-3 w-3" />
              一键装载宏观自适应模板
            </button>
          )}
          {presetList.map((p) => (
            <button
              key={p.preset_id}
              type="button"
              onClick={() => applyPreset(p)}
              title={p.description}
              className={`rounded-[3px] border px-2 py-0.5 text-2xs transition-colors ${
                presetName === p.name
                  ? "border-accent bg-accent-deep text-accent"
                  : "border-line bg-canvas text-muted hover:border-line-strong hover:text-fg"
              }`}
            >
              {p.name}
            </button>
          ))}
        </div>
      </div>

      <div className="space-y-3 p-3 text-xs">
        <div className="grid grid-cols-1 gap-2 @[760px]/main:grid-cols-12">
          <div className="space-y-1.5 @[760px]/main:col-span-8">
            {factors.map((f, idx) => (
              <div
                key={`${f.field}-${idx}`}
                className="flex flex-wrap items-center gap-1.5 rounded-[3px] border border-line bg-canvas px-2 py-1"
              >
                <Select
                  aria-label="因子字段"
                  value={f.field}
                  onChange={(e) =>
                    setFactors((prev) =>
                      prev.map((it, i) => (i === idx ? { ...it, field: e.target.value } : it))
                    )
                  }
                  className="min-w-[170px] flex-1"
                >
                  {fieldCatalog.map((opt) => (
                    <option key={opt.field} value={opt.field}>
                      {opt.label}
                    </option>
                  ))}
                </Select>
                <Select
                  aria-label="因子方向"
                  value={f.direction}
                  onChange={(e) =>
                    setFactors((prev) =>
                      prev.map((it, i) =>
                        i === idx
                          ? { ...it, direction: e.target.value as "asc" | "desc" }
                          : it
                      )
                    )
                  }
                  className="w-28"
                >
                  <option value="desc">越大越好 ↓</option>
                  <option value="asc">越小越好 ↑</option>
                </Select>
                <div className="flex items-center gap-1">
                  <span className="text-2xs text-faint">权重</span>
                  <NumberInput
                    controlSize="sm"
                    value={String(f.weight)}
                    onChange={(v) =>
                      setFactors((prev) =>
                        prev.map((it, i) =>
                          i === idx ? { ...it, weight: Math.max(1, Number(v) || 0) } : it
                        )
                      )
                    }
                    className="w-16"
                  />
                  <span className="num text-2xs text-muted">
                    ({totalWeight > 0 ? ((f.weight / totalWeight) * 100).toFixed(0) : 0}%)
                  </span>
                </div>
                {factors.length > 1 && (
                  <button
                    type="button"
                    onClick={() => setFactors((prev) => prev.filter((_, i) => i !== idx))}
                    className="p-1 text-faint hover:text-danger"
                    title="移除该因子"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                )}
              </div>
            ))}
            <Button
              size="sm"
              onClick={() =>
                setFactors((prev) => [
                  ...prev,
                  { field: "volume_ratio", weight: 10, direction: "desc" },
                ])
              }
            >
              <Plus className="h-3 w-3" />
              添加因子
            </Button>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-[3px] border border-line bg-canvas p-2.5 @[760px]/main:col-span-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-2xs text-muted">横截面标准化</span>
                <Segmented<"rank" | "zscore">
                  size="sm"
                  ariaLabel="标准化算法"
                  value={standardize}
                  onChange={setStandardize}
                  options={[
                    { value: "rank", label: "百分位 Rank" },
                    { value: "zscore", label: "Z-Score" },
                  ]}
                />
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-2xs text-muted" title="行业内部独立标准化，避免单一热门板块霸榜">
                  行业中性化
                </span>
                <Switch
                  on={industryNeutral}
                  onChange={() => setIndustryNeutral((v) => !v)}
                  ariaLabel="开启行业中性化"
                />
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-2xs text-muted" title="自动剔除近30日巨潮红灯高危公告标的">
                  剔除排雷红灯
                </span>
                <Switch
                  on={excludeRedRisk}
                  onChange={() => setExcludeRedRisk((v) => !v)}
                  ariaLabel="剔除排雷红灯"
                />
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-2xs text-muted" title="结合行业 RRG 轮动，仅保留领先/改善象限行业">
                  仅 RRG 强行业
                </span>
                <Switch
                  on={onlyRrgStrong}
                  onChange={() => setOnlyRrgStrong((v) => !v)}
                  ariaLabel="仅保留 RRG 领先与改善行业"
                />
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-2xs text-muted" title="按当前全球宏观象限与10Y TIPS对顺风/逆风风格评分校准">
                  宏观顺风校准
                </span>
                <Switch
                  on={macroTailwindBoost}
                  onChange={() => setMacroTailwindBoost((v) => !v)}
                  ariaLabel="开启全球宏观顺风校准"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-0.5">
                  <span className="text-2xs text-faint">最小成交额(亿)</span>
                  <NumberInput value={minAmountYi} onChange={setMinAmountYi} controlSize="sm" />
                </label>
                <label className="space-y-0.5">
                  <span className="text-2xs text-faint">输出 TOP N</span>
                  <NumberInput value={topN} onChange={setTopN} controlSize="sm" />
                </label>
              </div>
            </div>
            <Button
              size="sm"
              variant="primary"
              loading={mutation.isPending}
              onClick={() => mutation.mutate()}
            >
              <Sparkles className="h-3.5 w-3.5" />
              运行多因子综合打分
            </Button>
          </div>
        </div>

        {result && (
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-2xs text-muted">
              <span>
                已扫描 <strong className="num text-fg-strong">{result.scanned_count}</strong> 只标的 ·
                模型「{result.preset_name}」· {result.standardize === "rank" ? "百分位 Rank" : "去极值 Z-Score"}
                {result.industry_neutral ? " · 行业中性化" : ""}
              </span>
              <span className="num text-faint">数据口径：{result.as_of}</span>
            </div>
            <div className="max-h-[340px] overflow-auto rounded-[3px] border border-line">
              <table className="dt">
                <thead>
                  <tr>
                    <th className="w-10">#</th>
                    <th>标的</th>
                    <th>板块 / RRG / 宏观</th>
                    <th className="text-right">综合分</th>
                    <th className="text-right">现价 / 涨跌</th>
                    <th className="text-right">RPS20 / 60</th>
                    <th className="text-right">成交额(亿)</th>
                    <th className="text-right">PE</th>
                    <th>核心得分贡献</th>
                  </tr>
                </thead>
                <tbody>
                  {result.matches.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="py-6 text-center text-faint">
                        当前条件下无符合流动性门槛的标的
                      </td>
                    </tr>
                  ) : (
                    result.matches.map((m, idx) => (
                      <tr
                        key={m.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(m.symbol)}`)
                        )}
                        className="cursor-pointer"
                      >
                        <td className="num text-faint">{idx + 1}</td>
                        <td className="whitespace-nowrap">
                          <span className="font-medium text-fg-strong">{m.name}</span>{" "}
                          <span className="num text-2xs text-faint">{m.symbol}</span>
                        </td>
                        <td className="whitespace-nowrap text-xs text-muted">
                          <span>{m.theme || "—"}</span>
                          {m.rrg_quadrant && (() => {
                            const rq = m.rrg_quadrant.toLowerCase();
                            return (
                              <span
                                className={`ml-1 rounded-[2px] border px-1 py-0.5 text-[10px] ${
                                  rq === "leading" || rq === "improving"
                                    ? "border-up/40 text-up"
                                    : "border-line text-faint"
                                }`}
                              >
                                {rq === "leading"
                                  ? "领先"
                                  : rq === "improving"
                                    ? "改善"
                                    : rq === "weakening"
                                      ? "转弱"
                                      : "落后"}
                              </span>
                            );
                          })()}
                          {m.macro_alignment && m.macro_alignment !== "宏观中性" && (
                            <span
                              className={`ml-1 rounded-[2px] border px-1 py-0.5 text-[10px] ${
                                m.macro_alignment.includes("逆风")
                                  ? "border-warn/40 text-warn"
                                  : "border-accent/40 text-accent"
                              }`}
                            >
                              {m.macro_alignment}
                            </span>
                          )}
                        </td>
                        <td className="num text-right font-semibold text-accent">
                          {m.score.toFixed(1)}
                        </td>
                        <td className="num whitespace-nowrap text-right">
                          <span className="text-fg">
                            {formatPrice(m.price, priceDigitsOf(m.symbol))}
                          </span>{" "}
                          <span className={trendClass(m.pct_chg)}>{formatPct(m.pct_chg)}</span>
                        </td>
                        <td className="num whitespace-nowrap text-right text-muted">
                          {m.rps20.toFixed(0)} / {m.rps60.toFixed(0)}
                        </td>
                        <td className="num text-right text-muted">{m.amount_yi.toFixed(1)}</td>
                        <td className="num text-right text-muted">
                          {m.pe_ttm != null ? m.pe_ttm.toFixed(1) : "—"}
                        </td>
                        <td className="text-2xs text-muted">
                          {m.reasons.join(" · ")}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
