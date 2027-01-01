import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { operations } from "../lib/operations.generated";
import { useCopilotContext } from "../stores/copilotContext";

export function MacroHistory() {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState("");
  const catalog = useQuery({ queryKey: ["macro", "catalog"], enabled: open,
    queryFn: () => operations.macro_catalog({}) });
  const series = selected || catalog.data?.items[0]?.series_id || "";
  const history = useQuery({ queryKey: ["macro", "history", series], enabled: open && !!series,
    queryFn: () => operations.macro_history({ series_id: series, limit: 100 }) });
  const data = history.data;
  useEffect(() => {
    if (!open || !data) return;
    const store = useCopilotContext.getState();
    store.setPageExtras("/macro", { series_id: series, limit: 100,
      sample_count: data.sample_count, coverage: data.coverage, latest: data.points.at(-1) });
    return () => store.clearPageExtras("/macro");
  }, [open, data, series]);

  return <details className="panel p-3 text-xs" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold">指标历史与发布日期</summary>
    {open && <div className="mt-3 space-y-2">
      <select className="input max-w-full" aria-label="宏观指标" value={series} onChange={e => setSelected(e.target.value)}>
        {catalog.data?.items.map(i => <option key={i.series_id} value={i.series_id}>{i.name} · {i.series_id}</option>)}
      </select>
      {catalog.isError || history.isError ? <p role="alert">无法读取指标，请检查连接与权限。</p>
        : !data ? <p>正在加载指标…</p> : !data.points.length ? <p>本地尚无该指标数据，请先同步宏观数据。</p>
        : <><p>{data.frequency} · {data.unit} · 最近 {data.sample_count} 条{data.coverage === "partial" && "（不足 100 条）"}</p>
          <div className="max-h-60 overflow-auto">
            <table className="w-full text-left tabular-nums">
              <thead><tr><th>观测日期</th><th>发布日期</th><th>数值</th><th>来源</th></tr></thead>
              <tbody>{[...data.points].reverse().map((point, i) => <tr key={i}>
                <td>{point.obs_date}</td><td>{point.release_date ?? "未知"}</td>
                <td>{point.value ?? "—"}</td><td>{point.source ?? "—"}</td>
              </tr>)}</tbody>
            </table>
          </div></>}
    </div>}
  </details>;
}
