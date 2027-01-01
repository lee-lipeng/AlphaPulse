import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { operations } from "../lib/operations.generated";

const segments = [
  ["auction", "竞价成交"],
  ["after_hours", "盘后定价"],
  ["block", "大宗交易"],
  ["daily_total", "全天合计"],
] as const;
const publishers: Record<string, string> = {
  sse: "上交所", szse: "深交所", bse: "北交所", tencent: "腾讯", sina: "新浪",
};
const amount = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

/** 按需读取独立归档，避免换股时展示上一标的或上一交易日的分项。 */
export function EquityTurnovers({ symbol }: { symbol: string }) {
  const [date, setDate] = useState("");
  const query = useQuery({
    queryKey: ["equity-turnovers", symbol, date],
    queryFn: () => operations.market_equity_turnovers({ symbols: symbol, trade_date: date || undefined }),
    retry: false,
    staleTime: 0,
  });
  const data = query.data;
  const rows = data?.items.filter((r) => r.symbol === symbol && r.trade_date === data.trade_date) ?? [];
  return (
    <section id="equity-turnovers" aria-label="盘后成交分项" className="px-4 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">盘后归档</span>
        <input
          type="date"
          className="num rounded border border-line bg-surface px-1.5 py-0.5"
          aria-label="成交分项交易日"
          value={date || data?.trade_date || ""}
          onChange={(e) => setDate(e.target.value)}
        />
        {date && <button type="button" className="text-accent" onClick={() => setDate("")}>最近收盘日</button>}
        <span className="text-muted">全天合计已含分项，缺项不能按零计算。汇总数据不含成交笔数</span>
        <button type="button" className="ml-auto text-accent" disabled={query.isFetching} onClick={() => void query.refetch()}>
          {query.isFetching ? "读取中…" : "刷新分项"}
        </button>
      </div>
      {query.isError ? (
        <p role="alert" className="mt-2 text-muted">分项读取失败，请检查所选交易日后重试。</p>
      ) : data && !rows.length ? (
        <p className="mt-2 text-muted">该日暂无成交分项，可在收盘后同步全市场行情。</p>
      ) : data && (
        <dl className="mt-2 grid grid-cols-1 gap-2 @[430px]/main:grid-cols-2 @[880px]/main:grid-cols-4">
          {segments.map(([key, label]) => {
            const row = rows.find((r) => r.segment === key);
            return (
              <div key={key} className="rounded bg-canvas/50 px-2.5 py-2">
                <dt className="flex flex-wrap justify-between gap-1 text-muted">
                  <span>{label}</span>
                  {row && <span>{row.source.split("+").map((s) => publishers[s] ?? s).join(" + ")}</span>}
                </dt>
                {row ? (
                  <dd className="num mt-1 space-y-0.5">
                    <div className="font-semibold">{amount.format(row.amount)} 元</div>
                    <div>
                      {row.volume === 0 && row.amount > 0 ? `不足 ${row.volume_step}` : amount.format(row.volume)} 股
                    </div>
                    <div className="text-2xs text-muted">
                      披露精度 {row.volume_step} 股 / {row.amount_step} 元
                    </div>
                    {key === "block" && row.source === "bse" && (
                      <span className="text-2xs text-muted">金额按逐笔成交价与股数汇总</span>
                    )}
                  </dd>
                ) : <dd className="mt-1 text-faint">无独立披露记录</dd>}
              </div>
            );
          })}
        </dl>
      )}
    </section>
  );
}
