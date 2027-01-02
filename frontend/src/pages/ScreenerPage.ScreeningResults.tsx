import { DataTable } from "../components/ui/DataTable";
import { Download, Zap } from "lucide-react";
import { Button, MicroBar, QuickSymActions, SortableTh, interactiveRowProps } from "../components/ui/primitives";
import { api } from "../lib/api";
import { refreshWatchlistAfterWrite } from "../lib/queryClient";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import type { useScreenerPageState } from "./ScreenerPage.state";

export function renderScreeningResults(state: NonNullable<ReturnType<typeof useScreenerPageState>>) {
  const {
    navigate,
    queryClient,
    activeStrategy,
    dynamicGroupByStrategy,
    subscribingSid,
    handleSubscribeDynamicGroup,
    result,
    running,
    selectedSyms,
    setSelectedSyms,
    batchBusy,
    setBatchBusy,
    handleAddToWatchlist,
    handleExportCsv,
    matchSort,
  } = state;
  const activeDynGroup = activeStrategy
    ? dynamicGroupByStrategy.get(activeStrategy.strategy_id)
    : undefined;
  return (
    <section className="panel">
      <div className="panel-head flex-wrap">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="panel-title">策略命中标的池</span>
          <span className="num panel-meta">
            扫描 {result?.scanned_count ?? 0} 只 · 命中 {result?.matched_count ?? 0} 只
          </span>
          {result?.as_of && (
            <span className="num panel-meta" title="仅对同一交易日的有效行情排名，停牌或行情滞后的标的不参与当日筛选">
              行情日 {result.as_of}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {selectedSyms.size > 0 && (
            <>
              <Button
                size="sm"
                variant="primary"
                loading={batchBusy}
                onClick={async () => {
                  const targets = (result?.matches || []).filter((m) =>
                    selectedSyms.has(m.symbol)
                  );
                  if (targets.length === 0) return;
                  setBatchBusy(true);
                  let ok = 0;
                  try {
                    for (const m of targets) {
                      const abovePx = Number(
                        (m.price * 1.03).toFixed(priceDigitsOf(m.symbol))
                      );
                      const belowPx = Number(
                        (m.price * 0.95).toFixed(priceDigitsOf(m.symbol))
                      );
                      await api.addWatchlist({
                        symbol: m.symbol,
                        name: m.name,
                        group_name: "策略精选",
                        alert_above: abovePx,
                        alert_below: belowPx,
                      });
                      ok += 1;
                    }
                    await refreshWatchlistAfterWrite(queryClient);
                    toast.ok(
                      `已为勾选的 ${ok} 只标的批量设预警（上破+3% / 下穿-5%）并加入「策略精选」`
                    );
                    setSelectedSyms(new Set());
                  } catch (err) {
                    toast.error((err as Error).message || "批量设预警失败");
                  } finally {
                    setBatchBusy(false);
                  }
                }}
                title="为已勾选的命中标的批量加入「策略精选」并设置 +3% 上破 / -5% 下穿预警"
              >
                批量设突破预警 ({selectedSyms.size})
              </Button>
              <Button
                size="sm"
                disabled={batchBusy}
                onClick={async () => {
                  const targets = (result?.matches || []).filter((m) =>
                    selectedSyms.has(m.symbol)
                  );
                  setBatchBusy(true);
                  let ok = 0;
                  try {
                    for (const m of targets) {
                      await api.addWatchlist({
                        symbol: m.symbol,
                        name: m.name,
                        group_name: "策略精选",
                      });
                      ok += 1;
                    }
                    await refreshWatchlistAfterWrite(queryClient);
                    toast.ok(`已批量加入勾选的 ${ok} 只标的至「策略精选」`);
                    setSelectedSyms(new Set());
                  } catch (err) {
                    toast.error((err as Error).message || "批量加自选失败");
                  } finally {
                    setBatchBusy(false);
                  }
                }}
              >
                勾选+自选 ({selectedSyms.size})
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant={activeDynGroup ? "primary" : "default"}
            loading={Boolean(activeStrategy && subscribingSid === activeStrategy.strategy_id)}
            onClick={() => void handleSubscribeDynamicGroup(activeStrategy)}
            title={
              activeDynGroup
                ? `已绑定至自选动态分组「${activeDynGroup.name}」，点击前往行情首页查看实时个股`
                : "将当前选股策略添加为自选股「动态策略分组」，自动按策略实时刷新满足条件的个股"
            }
          >
            <Zap className="h-3 w-3 text-info" />
            {activeDynGroup ? "查看自选动态分组" : "添加策略为自选动态分组"}
          </Button>
          <Button
            size="sm"
            disabled={!result || result.matches.length === 0 || batchBusy}
            onClick={async () => {
              if (!result || result.matches.length === 0) return;
              const batch = result.matches.slice(0, 20);
              let ok = 0;
              for (const m of batch) {
                try {
                  await api.addWatchlist({
                    symbol: m.symbol,
                    name: m.name,
                    group_name: "策略精选",
                  });
                  ok += 1;
                } catch {
                  // ignore duplicates
                }
              }
              await refreshWatchlistAfterWrite(queryClient);
              toast.ok(`已批量加入 ${ok} 只命中股至「策略精选」自选组`);
            }}
            title="将当前命中列表前 20 只一键加入自选分组「策略精选」"
          >
            全部+自选
          </Button>
          <Button
            size="sm"
            disabled={!result || result.matches.length === 0}
            onClick={handleExportCsv}
          >
            <Download className="h-3 w-3" />
            导出 CSV
          </Button>
        </div>
      </div>
      <DataTable rows={matchSort.sortedRows} columns={9} rowHeight={52}
          header={
            <tr>
              <th className="w-7 text-center">
                <input
                  type="checkbox"
                  aria-label="全选命中标的"
                  checked={
                    matchSort.sortedRows.length > 0 &&
                    matchSort.sortedRows.every((m) => selectedSyms.has(m.symbol))
                  }
                  onChange={(e) => {
                    if (e.target.checked) {
                      setSelectedSyms(new Set(matchSort.sortedRows.map((m) => m.symbol)));
                    } else {
                      setSelectedSyms(new Set());
                    }
                  }}
                />
              </th>
              <th>标的 / 命中依据</th>
              <SortableTh
                label="最新价"
                field="price"
                activeKey={matchSort.sortKey}
                direction={matchSort.sortDir}
                onToggle={matchSort.toggleSort}
              />
              <SortableTh
                label="当日%"
                field="pct_chg"
                activeKey={matchSort.sortKey}
                direction={matchSort.sortDir}
                onToggle={matchSort.toggleSort}
              />
              <SortableTh
                label="20日%"
                field="ret_20d"
                activeKey={matchSort.sortKey}
                direction={matchSort.sortDir}
                onToggle={matchSort.toggleSort}
              />
              <SortableTh
                label="量比"
                field="vol_ratio"
                activeKey={matchSort.sortKey}
                direction={matchSort.sortDir}
                onToggle={matchSort.toggleSort}
              />
              <th className="text-right">RSI / BIAS</th>
              <SortableTh
                label="评分"
                field="score"
                activeKey={matchSort.sortKey}
                direction={matchSort.sortDir}
                onToggle={matchSort.toggleSort}
              />
              <th className="text-right">联动</th>
            </tr>
          }
          empty={
              <tr>
                <td colSpan={9} className="py-8 text-center text-faint">
                  {running
                    ? "正在扫描全池因子并执行历史回测…"
                    : "当前股票池与策略条件下无命中标的，可切换股票池或适当放宽阈值重新扫描。"}
                </td>
              </tr>
          }
          renderRow={(m, index) => (
                <tr
                  key={m.symbol}
                  aria-rowindex={index + 2}
                  style={{ height: 52 }}
                  {...interactiveRowProps(() =>
                    navigate(`/technical/${encodeURIComponent(m.symbol)}`)
                  )}
                  className={`group cursor-pointer ${
                    selectedSyms.has(m.symbol) ? "bg-accent-deep/20" : ""
                  }`}
                >
                  <td
                    className="w-7 text-center"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <input
                      type="checkbox"
                      aria-label={`选择 ${m.name}`}
                      checked={selectedSyms.has(m.symbol)}
                      onChange={(e) => {
                        setSelectedSyms((prev) => {
                          const next = new Set(prev);
                          if (e.target.checked) next.add(m.symbol);
                          else next.delete(m.symbol);
                          return next;
                        });
                      }}
                    />
                  </td>
                  <td className="max-w-[215px]">
                    <div className="flex items-baseline gap-1.5 whitespace-nowrap">
                      <span className="font-medium text-fg-strong">{m.name}</span>
                      <span className="num text-xs text-faint">{m.symbol}</span>
                      <span className="text-2xs text-muted">· {m.theme}</span>
                    </div>
                    <div
                      className="truncate text-2xs text-faint"
                      title={m.reasons.join(" · ")}
                    >
                      {m.reasons.slice(0, 2).join(" · ")}
                    </div>
                  </td>
                  <td className="num whitespace-nowrap text-right text-fg">
                    {formatPrice(m.price, priceDigitsOf(m.symbol))}
                  </td>
                  <td
                    className={`num whitespace-nowrap text-right font-medium ${trendClass(
                      m.pct_chg
                    )}`}
                  >
                    {formatPct(m.pct_chg)}
                  </td>
                  <td className={`num whitespace-nowrap text-right ${trendClass(m.ret_20d)}`}>
                    {formatPct(m.ret_20d)}
                  </td>
                  <td className="num whitespace-nowrap text-right text-fg">
                    {m.volume_ratio.toFixed(2)}x
                  </td>
                  <td className="num whitespace-nowrap text-right text-xs text-muted">
                    {m.rsi14.toFixed(0)} / {m.bias20 > 0 ? "+" : ""}
                    {m.bias20.toFixed(1)}%
                  </td>
                  <td className="num whitespace-nowrap text-right font-semibold text-accent">
                    <MicroBar value={m.score} max={100} tone="accent">
                      {m.score.toFixed(1)}
                    </MicroBar>
                  </td>
                  <td
                    className="whitespace-nowrap text-right"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="inline-flex items-center justify-end gap-1">
                      <QuickSymActions symbol={m.symbol} alwaysVisible />
                      <button
                        type="button"
                        onClick={() => void handleAddToWatchlist(m.symbol, m.name)}
                        className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs leading-tight text-accent transition-colors hover:border-accent"
                        title="加入自选分组「策略精选」"
                      >
                        +自选
                      </button>
                    </div>
                  </td>
                </tr>
          )}
      />
    </section>
  );
}
