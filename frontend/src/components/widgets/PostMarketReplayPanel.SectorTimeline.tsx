import { Crown, Flame, Zap } from "lucide-react";
import { formatPct, trendClass } from "../../lib/format";
import { IntradaySparkline } from "../charts/IntradaySparkline";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { Panel } from "../ui/primitives";
import { SectorLinkageCockpit } from "./SectorLinkageCockpit";
import type { usePostMarketReplayPanelState } from "./PostMarketReplayPanel.state";

export function renderSectorTimeline(state: NonNullable<ReturnType<typeof usePostMarketReplayPanelState>>) {
  const {
    openLinkage, selectedConcept, setSelectedConcept, subTab, data, tabCurves,
    tabCurvesLoading,
  } = state;
  if (subTab !== "replay" || !data) return null;

  return (
    <div className="space-y-4">
      <Panel
        title="板块全天四时段强弱演进复盘"
        meta="点击任意板块行切换下方多股+上证指数同步分时复盘画布"
      >
        <div className="overflow-x-auto">
          <table className="dt">
            <thead>
              <tr>
                <th>主线板块</th>
                <th>全天演变形态</th>
                <th>周期定位</th>
                <th className="text-right">早盘(10:00)</th>
                <th className="text-right">午收(11:30)</th>
                <th className="text-right">午后(14:30)</th>
                <th className="text-right">收盘均涨</th>
                <th className="text-right">涨停/炸/高标</th>
                <th className="text-right">主力净流</th>
              </tr>
            </thead>
            <tbody>
              {data.sector_evolution.map((ev) => {
                const active = ev.theme === (selectedConcept || data.replay_theme);
                return (
                  <tr
                    key={ev.theme}
                    onClick={() => setSelectedConcept(ev.theme)}
                    className={`cursor-pointer ${active ? "bg-accent-deep/35" : ""}`}
                  >
                    <td className="whitespace-nowrap font-semibold text-fg-strong">
                      {ev.theme}
                    </td>
                    <td className="whitespace-nowrap">
                      <span
                        className="tag text-2xs"
                        style={{
                          borderColor: ev.pattern.includes("主升") || ev.pattern.includes("回流")
                            ? "var(--color-up)"
                            : ev.pattern.includes("退潮") || ev.pattern.includes("一日游")
                              ? "var(--color-down)"
                              : "var(--color-accent)",
                          color: ev.pattern.includes("主升") || ev.pattern.includes("回流")
                            ? "var(--color-up)"
                            : ev.pattern.includes("退潮") || ev.pattern.includes("一日游")
                              ? "var(--color-down)"
                              : "var(--color-accent)",
                        }}
                      >
                        {ev.pattern}
                      </span>
                    </td>
                    <td className="whitespace-nowrap text-xs text-muted">{ev.cycle_tag}</td>
                    <td className={`num text-right ${ev.phase_open_pct != null ? trendClass(ev.phase_open_pct) : "text-faint"}`}>
                      {ev.phase_open_pct != null ? formatPct(ev.phase_open_pct) : "—"}
                    </td>
                    <td className={`num text-right ${ev.phase_mid_pct != null ? trendClass(ev.phase_mid_pct) : "text-faint"}`}>
                      {ev.phase_mid_pct != null ? formatPct(ev.phase_mid_pct) : "—"}
                    </td>
                    <td className={`num text-right ${ev.phase_pm_pct != null ? trendClass(ev.phase_pm_pct) : "text-faint"}`}>
                      {ev.phase_pm_pct != null ? formatPct(ev.phase_pm_pct) : "—"}
                    </td>
                    <td className={`num text-right font-semibold ${trendClass(ev.end_pct)}`}>
                      {formatPct(ev.end_pct)}
                    </td>
                    <td className="num whitespace-nowrap text-right text-xs">
                      <span className="up">{ev.limit_up_count}</span>/
                      <span className="text-warn">{ev.broken_count}</span>/
                      <span className="text-accent">{ev.max_board}板</span>
                    </td>
                    <td className={`num text-right ${ev.main_net_yi !== 0 ? trendClass(ev.main_net_yi) : "text-faint"}`}>
                      {ev.main_net_yi !== 0
                        ? `${ev.main_net_yi > 0 ? "+" : ""}${ev.main_net_yi.toFixed(1)}亿`
                        : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Panel>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Panel title="个股卡位复盘" meta="新卡位龙 vs 旧高标分时同屏直比">
          <div className="divide-y divide-line">
            {data.takeover_events.length === 0 ? (
              <div className="p-5 text-center text-xs text-faint">当日未检出典型同主线卡位事件</div>
            ) : (
              data.takeover_events.map((tk, i) => {
                const newC = tabCurves[tk.challenger_symbol];
                const oldC = tk.old_leader_symbol ? tabCurves[tk.old_leader_symbol] : undefined;
                return (
                  <div key={i} className="space-y-1.5 p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          openLinkage({
                            concept: tk.theme,
                            symbol: tk.challenger_symbol,
                            tradeDate: data.trade_date,
                          })
                        }
                        className="inline-flex items-center gap-1 font-semibold text-fg-strong hover:text-accent"
                      >
                        <Crown className="h-3.5 w-3.5 text-accent" />
                        {tk.challenger_name} ({tk.challenger_boards}板)
                      </button>
                      <span className="tag text-2xs text-accent">{tk.type}</span>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <div>
                        <div className="mb-0.5 flex items-center justify-between text-2xs">
                          <span className="truncate text-up">新·{tk.challenger_name}</span>
                          <span className="num text-up">
                            {newC ? formatPct(newC.pct_chg) : "涨停"}
                          </span>
                        </div>
                        <IntradaySparkline
                          points={newC?.points}
                          events={newC?.events}
                          pctChg={newC?.pct_chg ?? 10}
                          height={42}
                          loading={tabCurvesLoading && !newC}
                        />
                      </div>
                      <div>
                        <div className="mb-0.5 flex items-center justify-between text-2xs">
                          <span className="truncate text-muted">旧·{tk.old_leader_name}</span>
                          <span className={`num ${oldC ? trendClass(oldC.pct_chg) : "text-muted"}`}>
                            {oldC ? formatPct(oldC.pct_chg) : "掉队"}
                          </span>
                        </div>
                        <IntradaySparkline
                          points={oldC?.points}
                          events={oldC?.events}
                          pctChg={oldC?.pct_chg ?? -2}
                          height={42}
                          loading={tabCurvesLoading && Boolean(tk.old_leader_symbol) && !oldC}
                        />
                      </div>
                    </div>
                    <p className="text-2xs leading-relaxed text-muted">{tk.evidence}</p>
                  </div>
                );
              })
            )}
          </div>
        </Panel>

        <Panel title="共振带动复盘" meta="首封后 25 分钟同板块助攻响应度">
          <div className="divide-y divide-line">
            {data.resonance_events.length === 0 ? (
              <div className="p-5 text-center text-xs text-faint">暂无多股共振带动样本</div>
            ) : (
              data.resonance_events.slice(0, 6).map((rs, i) => (
                <div key={i} className="space-y-1 p-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setSelectedConcept(rs.theme)}
                      className="inline-flex items-center gap-1 font-semibold text-fg-strong hover:text-accent"
                    >
                      <Flame className="h-3.5 w-3.5 text-up" />
                      {rs.name} · {rs.theme}
                    </button>
                    <span className="tag text-2xs text-up">{rs.verdict}</span>
                  </div>
                  <p className="text-2xs leading-relaxed text-muted">{rs.summary}</p>
                </div>
              ))
            )}
          </div>
        </Panel>

        <Panel title="恐慌反核大长腿" meta="深水≤-5%反拉≥8%站回VWAP">
          <div className="divide-y divide-line">
            {data.panic_reversals.length === 0 ? (
              <div className="p-5 text-center text-xs text-faint">当日无典型深水反核撬板大长腿</div>
            ) : (
              data.panic_reversals.map((pr) => {
                const prCurve = tabCurves[pr.symbol];
                return (
                  <div key={pr.symbol} className="space-y-1.5 p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <button
                          type="button"
                          onClick={() =>
                            openLinkage({
                              concept: pr.theme,
                              symbol: pr.symbol,
                              tradeDate: data.trade_date,
                            })
                          }
                          className="inline-flex items-center gap-1 font-semibold text-fg-strong hover:text-accent"
                        >
                          <Zap className="h-3.5 w-3.5 text-accent" />
                          {pr.name}
                        </button>
                        <div className="text-2xs text-faint">
                          {pr.theme} · 最低 {formatPct(pr.low_pct)} → 收 {formatPct(pr.pct_chg)}
                        </div>
                      </div>
                      <div className="text-right">
                        <span className="tag text-2xs text-up">{pr.tag}</span>
                        <div className="num mt-0.5 text-2xs text-accent">
                          振幅 +{pr.rebound_amplitude_pct.toFixed(1)}%
                        </div>
                      </div>
                    </div>
                    <IntradaySparkline
                      points={prCurve?.points}
                      events={prCurve?.events}
                      pctChg={pr.pct_chg}
                      height={42}
                      showVolume
                      loading={tabCurvesLoading && !prCurve}
                    />
                  </div>
                );
              })
            )}
          </div>
        </Panel>
      </div>

      <ErrorBoundary resetKey={`post-replay-cockpit-${data.replay_theme}`}>
        <SectorLinkageCockpit
          data={data.replay_cockpit}
          indexCurve={data.index_benchmark_curve}
          onSelectConcept={(c) => setSelectedConcept(c)}
        />
      </ErrorBoundary>
    </div>
  );
}
