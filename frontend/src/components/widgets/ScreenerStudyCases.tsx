import { useState } from "react";
import cases from "../../lib/screenerStudy.json";
import type { DslRule, ScreenerStrategiesResponse } from "../../types/market";
import { Button, Select } from "../ui/primitives";

interface Props {
  fields: ScreenerStrategiesResponse["field_catalog"];
  busy: boolean;
  onLoad: (name: string, rules: DslRule[]) => void;
}

function percent(n: number | null, signed = false) {
  if (n === null) return "—";
  return `${signed && n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

/** 历史结果固定随版本发布，仅将选股条件送入草稿，不写个人策略或回测快照。 */
export function ScreenerStudyCases({ fields, busy, onLoad }: Props) {
  const [selected, setSelected] = useState(cases[0].id);
  const [period, setPeriod] = useState("pit_holdout");
  const item = cases.find((row) => row.id === selected) ?? cases[0];
  const stats = item.periods.find((p) => p.period === period) ?? item.periods[0];
  const supported = item.rules.every((r) => fields.some((f) => f.field === r.field));
  return (
    <details className="rounded-md border border-line bg-raised/40 text-xs">
      <summary className="cursor-pointer px-3 py-2 text-muted hover:text-fg">
        历史研究案例 · {cases.length} 组
        <span className="ml-2 text-2xs text-faint">查看不同市况、布林顶底和连板的复核结果</span>
      </summary>
      <div className="space-y-2 border-t border-line p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="选择历史研究案例"
            className="min-w-0 max-w-full sm:w-64"
            value={item.id}
            onChange={(e) => setSelected(e.target.value)}
          >
            {cases.map((row) => <option value={row.id} key={row.id}>{row.name}</option>)}
          </Select>
          <Select
            aria-label="研究数据时段"
            className="min-w-0 max-w-full sm:w-72"
            value={stats.period}
            onChange={(e) => setPeriod(e.target.value)}
          >
            {item.periods.map((p) => <option value={p.period} key={p.period}>{p.label}</option>)}
          </Select>
          <span className="text-2xs text-muted">沪深主板 · 买入后 {item.hold} 个交易日收盘退出</span>
        </div>
        <dl className="grid grid-cols-2 gap-x-3 gap-y-2 sm:grid-cols-3 xl:grid-cols-6">
          {[
            ["平仓事件", `${stats.events.toLocaleString("zh-CN")} 笔`],
            ["事件胜率", percent(stats.eventWin)],
            ["单笔平均净收益", percent(stats.avgNet, true)],
            [`组合胜率 · ${stats.trades} 笔`, percent(stats.portfolioWin)],
            ["组合累计收益", percent(stats.total, true)],
            ["组合最大回撤", percent(stats.drawdown)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-2xs text-muted">{label}</dt>
              <dd className="mt-0.5 font-mono tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        {stats.events ? (
          <p className="text-2xs text-muted">
            所选时段 {stats.wins}/{stats.events} 笔事件盈利，开盘涨停跳过 {stats.blocked} 笔，缺席 {stats.absent} 笔，延期未平 {stats.pending} 笔。
          </p>
        ) : <p className="text-muted">所选时段没有平仓事件，无法评估胜率。</p>}
        {(stats.tail > 0 || stats.unclosed > 0 || stats.delisted > 0) && (
          <p className="text-2xs text-muted">
            另有 {stats.tail} 个信号距期末不足完整持有期，只进入组合撮合。期末持仓 {stats.unclosed} 只
            {stats.unclosed > 0 && `，全部按零计价时累计收益 ${percent(stats.writeoff, true)}`}
            {stats.delisted > 0 && `，另有 ${stats.delisted} 笔退市仓位按零回收核销`}。
          </p>
        )}
        {period === "early_early" && (
          <p className="text-muted">早期样本缺少完整的风险警示状态和涨跌停价，仅用于压力测试。</p>
        )}
        {period.startsWith("ths_") && (
          <p className="text-muted">
            同花顺样本有存续偏差，风险警示沿用主样本当时已知的记录。
            {period === "ths_recent" ? "9 月 24 日后缺少新增和撤销标记。" : "与主样本重叠的日期只能用于核对。"}
          </p>
        )}
        <p className="text-warn">{item.note}</p>
        <p className="text-2xs leading-relaxed text-muted">
          这些案例均未通过全部检验。收盘选前 10 只，次日开盘涨停或停牌跳过，收盘跌停顺延卖出。
          事件允许重叠，组合按 50 万元、最多 10 只、单边滑点 10 基点并计税费模拟。历史表现不代表未来。
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" disabled={busy || !supported} onClick={() => onLoad(item.name, item.rules as DslRule[])}>
            载入条件到草稿
          </Button>
          <span className="text-2xs text-faint">
            {supported
              ? `仅替换条件，不自动保存。扫描沿用当前股票池。可在单次回测中试算含买入日 ${item.hold + 1} 日的固定持有结果。`
              : "当前因子目录不完整，暂时无法载入。"}
          </span>
        </div>
      </div>
    </details>
  );
}
