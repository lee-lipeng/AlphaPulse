import type { PolicyFieldMeta, StrategyHealthCard } from "../types/evolution";
import { labelPolicyField } from "./EvolutionStudioPage.state";

type Props = {
  field: PolicyFieldMeta;
  draft: unknown;
  strategies: StrategyHealthCard[];
  onChange: (value: unknown) => void;
};

export function PolicyFieldEditor({ field, draft, strategies, onChange }: Props) {
  const { name, description, current } = field;
  const value = draft ?? current;
  const numberClass = "input input-sm num w-24 text-right text-xs";

  if (field.type === "number" || field.type === "integer") {
    return (
      <div className="mt-2 flex items-center gap-2">
        <input
          type="number"
          aria-label={description}
          step={field.type === "integer" ? 1 : name === "cooled_confidence_cap" ? 0.1 : 0.01}
          min={field.minimum ?? undefined}
          max={field.maximum ?? undefined}
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value === "" ? "" : e.target.valueAsNumber)}
          className={numberClass}
        />
        <span className="num text-2xs text-faint">默认 {String(field.default)}</span>
      </div>
    );
  }

  if (name === "multipliers") {
    // 健康卡只提供策略名称。基线必须取正在编辑的周期，提交时按策略逐项合并。
    const base = current as Record<string, number>;
    const changes = (draft ?? {}) as Record<string, number | "">;
    return (
      <div className="mt-2 space-y-1.5">
        {strategies.map(({ strategy_id: id, strategy_name: label }) => (
          <label key={id} className="flex min-h-8 items-center justify-between gap-1" title={id}>
            <span>{label}</span>
            <input
              className={numberClass}
              type="number"
              aria-label={label + "倍率"}
              min={0.3}
              max={1.35}
              step={0.001}
              value={changes[id] ?? base[id]}
              onChange={(e) => {
                const next = { ...changes };
                next[id] = e.target.value === "" ? "" : e.target.valueAsNumber;
                if (next[id] === base[id]) delete next[id];
                onChange(Object.keys(next).length ? next : undefined);
              }}
            />
          </label>
        ))}
        <p className="text-2xs text-muted">每次最多调整 0.25，提交后等待审批。</p>
      </div>
    );
  }

  if (name === "cooled_strategies" || name === "preferred_strategies") {
    const cooling = name === "cooled_strategies";
    const ids = value as string[];
    const initial = current as string[];
    return (
      <div className="mt-2 space-y-1.5">
        {strategies.map(({ strategy_id: id, strategy_name: label }) => (
          <label key={id} className="flex min-h-8 cursor-pointer items-center gap-2" title={id}>
            <input
              type="checkbox"
              className="accent-accent"
              aria-label={(cooling ? "冷却" : "优先") + label}
              checked={ids.includes(id)}
              onChange={(e) => {
                const next = e.target.checked ? [...ids, id] : ids.filter((s) => s !== id);
                const original = next.length === initial.length && initial.every((s) => next.includes(s));
                onChange(original ? undefined : next);
              }}
            />
            <span>{label}</span>
            {ids.includes(id) && (
              <span className={cooling ? "text-warn" : "text-accent"}>{cooling ? "冷却" : "优先"}</span>
            )}
          </label>
        ))}
        <p className="text-2xs text-muted">
          {cooling ? "取消勾选可申请恢复。若冷却上限低于展示门槛，可能无法积累新信号。" : "供辩论和 AI 助手核验策略适用性，不改变盘中评分与入选。"}
        </p>
      </div>
    );
  }

  if (name === "evolution_guidelines" || name === "regime_playbook_hint" || name === "preferred_style") {
    const rules = name === "evolution_guidelines";
    const text = rules ? (value as string[]).join("\n") : String(value ?? "");
    const count = rules ? text.split("\n").filter((s) => s.trim()).length : text.length;
    return (
      <div className="mt-2 space-y-1">
        <textarea
          aria-label={labelPolicyField(name)}
          className="w-full resize-y rounded-sm border border-line bg-panel p-2 text-xs leading-relaxed text-fg focus:border-accent focus:outline-none"
          rows={rules ? 6 : name === "preferred_style" ? 2 : 4}
          maxLength={name === "regime_playbook_hint" ? 500 : undefined}
          value={text}
          onChange={(e) => onChange(rules ? e.target.value.split("\n") : e.target.value)}
        />
        {rules ? (
          <p className={count > 12 ? "text-2xs text-danger" : "text-2xs text-muted"}>
            每行一条，已填 {count}/12 条。辩论取末 6 条，助手取末 5 条。
          </p>
        ) : name === "regime_playbook_hint" ? (
          <p className="num text-right text-2xs text-muted">{count}/500 字</p>
        ) : null}
      </div>
    );
  }
  return (
    <pre className="num mt-1.5 max-h-24 overflow-auto whitespace-pre-wrap rounded-xs border border-line bg-panel p-1.5 text-2xs text-muted">
      {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
    </pre>
  );
}
