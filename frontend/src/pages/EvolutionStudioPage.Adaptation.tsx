import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { SlidersHorizontal } from "lucide-react";
import { Button, Panel } from "../components/ui/primitives";
import { api } from "../lib/api";
import { formatPct, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import type { EvolutionAdaptation, EvolutionOverviewResponse } from "../types/evolution";

const GROUPS: Array<{ title: string; hint: string; names: Array<keyof EvolutionAdaptation>; budget?: boolean }> = [
  {
    title: "盘中大盘修正",
    hint: "至少三只指数同向超出忽略区间才调整。反弹不会解除防守，Lv1 仅展示建议。",
    names: ["live_enabled", "max_quote_age_seconds", "min_live_indices", "neutral_move_pct",
      "full_move_pct", "max_gate_adjustment", "max_risk_shift_pct"],
  },
  {
    title: "兑现反馈与快环",
    hint: "每个策略最多取最近 30 笔。仅对配到基准的样本扣除部分同期涨跌，冷却也受单次步长约束。",
    names: ["lookback_days", "min_samples", "learning_rate", "mean_reversion",
      "max_multiplier_step", "market_return_weight"],
  },
  {
    title: "研报校准与慢环",
    budget: true,
    hint: "仅用大模型终审且配到宽基的看多研报。均收触线且跑输宽基，才提议提高风控权重，仍需审核。",
    names: ["bull_miss_pct", "ai_min_samples", "ai_mean_floor_pct", "ai_risk_step_pct"],
  },
];

function signed(value: number, digits: number) {
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}`;
}

function AdaptationEditor({ governance, onClose }: {
  governance: EvolutionOverviewResponse["governance"];
  onClose: () => void;
}) {
  const client = useQueryClient();
  const { adaptation, adaptation_fields: fields } = governance;
  const [draft, setDraft] = useState<Partial<Record<keyof EvolutionAdaptation, string | boolean>>>({});
  const [budget, setBudget] = useState(String(governance.daily_token_budget));
  const value = (name: keyof EvolutionAdaptation) => draft[name] ?? adaptation[name];
  const patch = Object.fromEntries(fields.flatMap(({ name }) => {
    const raw = value(name);
    const next = typeof raw === "boolean" ? raw : Number(raw);
    return next === adaptation[name] ? [] : [[name, next]];
  })) as Partial<EvolutionAdaptation>;
  const changes = Object.keys(patch).length + Number(Number(budget) !== governance.daily_token_budget);
  const invalidBand = Number(value("full_move_pct")) - Number(value("neutral_move_pct")) < 0.5 - 1e-9;
  const save = useMutation({
    mutationFn: () => api.updateEvolutionGovernance({
      adaptation: patch,
      ...(Number(budget) !== governance.daily_token_budget && { daily_token_budget: Number(budget) }),
    }),
    onSuccess: async (updated) => {
      client.setQueryData<EvolutionOverviewResponse>(["evolution-overview"], (old) => old && ({
        ...old, governance: { ...old.governance, adaptation: updated.adaptation, daily_token_budget: updated.daily_token_budget },
      }));
      await Promise.all(["evolution-overview", "evolution-regime", "evolution-synergy-report", "intraday-overview"]
        .map((key) => client.invalidateQueries({ queryKey: [key] })));
      toast.ok("自适应参数已保存");
      onClose();
    },
  });
  return (
    <form id="evolution-settings" className="border-t border-line" onSubmit={(event) => {
      event.preventDefault();
      if (!invalidBand && changes && !save.isPending) save.mutate();
    }}>
      <fieldset disabled={save.isPending} className="grid min-w-0 gap-4 px-3.5 py-3 @[800px]/main:grid-cols-2 @[1140px]/main:grid-cols-3">
        {GROUPS.map((group) => (
          <div key={group.title} className="min-w-0">
            <h3 className="text-xs font-semibold text-fg-strong">{group.title}</h3>
            <p className="mt-1 min-h-9 text-2xs leading-relaxed text-muted">{group.hint}</p>
            <div className="mt-2 divide-y divide-line">
              {group.names.map((name) => {
                const field = fields.find((item) => item.name === name);
                if (!field) return null;
                const raw = value(name);
                return (
                  <label key={name} className="flex min-h-10 items-center justify-between gap-2 py-1 text-xs text-fg">
                    <span>
                      {field.description}
                      {field.type !== "boolean" && (
                        <span className="num ml-1.5 text-2xs text-faint">{field.minimum} 至 {field.maximum}</span>
                      )}
                    </span>
                    {typeof raw === "boolean" ? (
                      <input type="checkbox" checked={raw} className="size-4 accent-accent"
                        onChange={(e) => setDraft({ ...draft, [name]: e.target.checked })} />
                    ) : (
                      <input type="number" required min={field.minimum ?? undefined} max={field.maximum ?? undefined}
                        aria-label={field.description} step={field.type === "integer" ? 1 : name === "max_gate_adjustment" ? 0.1 : 0.01}
                        value={raw} onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}
                        title={`当前 ${adaptation[name]}，默认 ${field.default}`}
                        className="input input-sm num w-24 shrink-0 text-right text-xs" />
                    )}
                  </label>
                );
              })}
              {group.budget && (
                <label className="flex min-h-10 items-center justify-between gap-2 py-1 text-xs text-fg">
                  <span>每日反思 Token 预算 <span className="text-2xs text-faint">1 万至 200 万</span></span>
                  <input type="number" required min={10000} max={2000000} step={1}
                    value={budget} onChange={(e) => setBudget(e.target.value)}
                    className="input input-sm num w-24 shrink-0 text-right text-xs" />
                </label>
              )}
            </div>
          </div>
        ))}
      </fieldset>
      <div className="flex flex-wrap items-center gap-2 border-t border-line bg-canvas px-3.5 py-2 text-xs">
        <Button size="sm" disabled={save.isPending} onClick={() => {
          setDraft(Object.fromEntries(fields.map((f) => [f.name, typeof f.default === "boolean" ? f.default : String(f.default)])));
        }}>填入自适应默认值</Button>
        <span role="status" className={invalidBand || save.error ? "text-danger" : "text-muted"}>
          {invalidBand ? "达到上限的涨跌幅需比忽略区间至少高 0.5 个百分点"
            : save.error?.message || (changes ? `已修改 ${changes} 项，保存后生效` : "显示当前生效值")}
        </span>
        <div className="ml-auto flex gap-2">
          <Button size="sm" disabled={save.isPending} onClick={onClose}>取消</Button>
          <Button size="sm" type="submit" variant="primary" disabled={!changes || invalidBand || save.isPending}>
            {save.isPending ? "正在保存…" : "保存参数"}
          </Button>
        </div>
      </div>
    </form>
  );
}

export function EvolutionAdaptationPanel({ overview }: { overview: EvolutionOverviewResponse }) {
  const [editing, setEditing] = useState(false);
  const { governance, regime } = overview;
  const enabled = governance.adaptation.live_enabled;
  const query = useQuery({
    queryKey: ["evolution-regime", enabled],
    queryFn: ({ signal }) => api.getEvolutionRegime(false, { signal }),
    enabled,
    placeholderData: regime,
    staleTime: 8_000,
    refetchInterval: (q) => q.state.data?.market_pulse?.status === "closed" ? 60_000 : 12_000,
    retry: false,
  });
  const pulse = enabled && !query.isError ? query.data?.market_pulse : undefined;
  const message = !enabled ? "已关闭盘中修正" : pulse?.reason ?? "暂时无法核实指数报价，等待刷新";
  return (
    <Panel
      title="大盘联动与自适应"
      meta={<span className={pulse?.status === "active" ? "text-accent" : "text-muted"}>{message}</span>}
      actions={
        <Button size="sm" onClick={() => setEditing(!editing)}
          aria-expanded={editing} aria-controls="evolution-settings">
          <SlidersHorizontal className="size-3.5" />{editing ? "收起设置" : "自适应设置"}
        </Button>
      }
    >
      <div className="flex flex-wrap items-center gap-x-6 gap-y-1.5 px-3.5 py-2.5 text-xs text-muted">
        <span>宽基加权涨跌 <strong className={`num ${trendClass(pulse?.weighted_change_pct)}`}>{formatPct(pulse?.weighted_change_pct)}</strong></span>
        <span title="修正仅在行情和闸门输入有效时使用，实际分值受原有风控约束">闸门修正参考 <strong className="num text-fg-strong">{pulse ? signed(pulse.gate_adjustment, 1) : "—"}</strong> 分</span>
        <span>{pulse?.status === "advisory" ? "建议调整风控权重" : "风控审计权重"} <strong className="num text-fg-strong">{pulse ? signed(pulse.risk_shift_pct, 2) : "—"}</strong> 个百分点</span>
        <span className="ml-auto text-2xs text-faint">{pulse?.as_of ? `${pulse.source} · 最早报价 ${pulse.as_of}` : "盘中修正不改写收盘周期和策略版本"}</span>
      </div>
      {!!pulse?.indices.length && (
        <div className="grid grid-cols-2 gap-3 border-t border-line px-3.5 py-2 @[800px]/main:grid-cols-4">
          {pulse.indices.map((item) => (
            <div key={item.symbol} className="text-2xs" title={`${item.symbol} · ${item.as_of}`}>
              <div className="flex justify-between gap-2">
                <span className="text-muted">{item.name}</span>
                <span className={`num ${trendClass(item.pct_chg)}`}>{formatPct(item.pct_chg)}</span>
              </div>
              <div aria-hidden="true" className="relative mt-1.5 h-1 bg-raised">
                <span className="absolute -top-0.5 left-1/2 h-2 w-px bg-faint" />
                <span className={`absolute h-full ${item.pct_chg < 0 ? "right-1/2 bg-down" : "left-1/2 bg-up"}`}
                  style={{ width: `${Math.min(50, Math.abs(item.pct_chg) * 50 / governance.adaptation.full_move_pct)}%` }} />
              </div>
            </div>
          ))}
        </div>
      )}
      {editing && <AdaptationEditor governance={governance} onClose={() => setEditing(false)} />}
    </Panel>
  );
}
