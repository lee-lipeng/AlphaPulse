import { useMemo, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import type { ScreenerStrategiesResponse } from "../../types/market";
import { Input, Select } from "../ui/primitives";

type Field = ScreenerStrategiesResponse["field_catalog"][number];

interface Props {
  fields: Field[];
  label: string;
  value: string;
  onSelect: (field: Field) => void;
}

function normalize(text: string) {
  return text.toLowerCase().replace(/[\s_·-]/g, "");
}

/** 条件编排和加权打分共用分组。过滤时保留原值，仅显式选择或回车才改写策略。 */
export function ScreenerFactorSelect({ fields, label, value, onSelect }: Props) {
  const [query, setQuery] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const keyword = normalize(query ?? "");
  const { groups, matches } = useMemo(() => {
    const groups = new Map<string, Field[]>();
    const matches: Field[] = [];
    for (const item of fields) {
      const group = item.group || "基础因子";
      const searchable = normalize(`${group} ${item.label} ${item.field}`);
      if (!searchable.includes(keyword) && !searchable.replaceAll("2.0", "").includes(keyword)) continue;
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group)!.push(item);
      matches.push(item);
    }
    return { groups, matches };
  }, [fields, keyword]);

  function close() {
    setQuery(null);
    trigger.current?.focus();
  }

  function choose(item?: Field) {
    if (!item) return;
    if (query !== null) close();
    onSelect(item);
  }

  return (
    <div className="flex min-w-[170px] flex-1 flex-wrap items-center gap-1">
      <button
        type="button"
        ref={trigger}
        aria-label={query === null ? `搜索${label}` : "取消因子搜索"}
        aria-expanded={query !== null}
        title={query === null ? "按名称、分组或代码查找因子" : "取消搜索 (Esc)"}
        className="shrink-0 rounded-sm p-1.5 text-muted hover:bg-accent-soft hover:text-accent focus-visible:outline-accent"
        onClick={() => setQuery(query === null ? "" : null)}
      >
        {query === null ? <Search className="h-3.5 w-3.5" /> : <X className="h-3.5 w-3.5" />}
      </button>
      {query !== null && (
        <Input
          autoFocus
          type="search"
          className="min-w-28 flex-1"
          aria-label={`${label}关键词`}
          placeholder="布林、首板、KDJ…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Escape") {
              e.preventDefault();
              close();
            } else if (e.key === "Enter" && keyword) {
              e.preventDefault();
              choose(matches[0]);
            }
          }}
        />
      )}
      <Select
        aria-label={label}
        value={keyword ? "" : value}
        className="min-w-32 flex-[2]"
        onChange={(e) => choose(fields.find((item) => item.field === e.target.value))}
      >
        {keyword && (
          <option value="" disabled>
            {matches.length ? `${matches.length} 项 · 回车选择 ${matches[0].label}` : "没有匹配的因子"}
          </option>
        )}
        {[...groups].map(([group, items]) => (
          <optgroup key={group} label={`${group} (${items.length})`}>
            {items.map((item) => (
              <option key={item.field} value={item.field}>
                {item.label}
              </option>
            ))}
          </optgroup>
        ))}
      </Select>
    </div>
  );
}
