import { Segmented, interactiveRowProps } from "../components/ui/primitives";
import { formatAmount, formatPct, trendClass } from "../lib/format";
import type { useIntradayStrategyPageState } from "./IntradayStrategyPage.state";

export function renderStrategySidebar(state: NonNullable<ReturnType<typeof useIntradayStrategyPageState>>) {
  const { navigate, openLinkage, openPeek, rightTab, setRightTab, data } = state;
  return (
    <div className="min-w-0 space-y-4 @[1360px]/main:col-span-3 @[1560px]/main:col-span-4">
      {/* 主线题材五维共振作战矩阵（OPT-23） */}
      <section className="panel">
        <div className="panel-head">
          <span className="panel-title">主线题材五维共振矩阵</span>
          <span className="panel-meta">热度 · 高标 · 前排 · 20cm · 中军</span>
        </div>
        <div className="divide-y divide-line">
          {(() => {
            // 同义概念归并去重：若两个题材指向完全相同的空间龙头且名称存在包含关系（如 稀土 vs 稀土永磁），保留热度更高的一条
            const rawThemes = data?.theme_matrix || [];
            const dedupedThemes = rawThemes.filter((tm, idx) => {
              const sym = tm.space_leader.symbol;
              const earlier = rawThemes.findIndex(
                (other, j) =>
                  j < idx &&
                  other.space_leader.symbol === sym &&
                  (other.theme.includes(tm.theme) || tm.theme.includes(other.theme))
              );
              return earlier === -1;
            });
            if (dedupedThemes.length === 0) {
              return (
                <div className="px-3.5 py-8 text-center text-xs text-faint">
                  暂无形成 2 家以上涨停共振的主线题材
                </div>
              );
            }
            const leaderPeekList = dedupedThemes.map((t) => ({
              symbol: t.fast_leader.symbol,
              name: t.fast_leader.name,
            }));
            return dedupedThemes.map((tm) => (
              <div key={tm.theme} className="space-y-1.5 px-3 py-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() =>
                        openLinkage({
                          concept: tm.theme,
                          symbol: tm.space_leader.symbol,
                        })
                      }
                      className="font-semibold text-fg-strong hover:text-accent hover:underline"
                      title="点击展开该主线五类角色同屏分时对比与防诱多诊断"
                    >
                      {tm.theme}
                    </button>
                    <span className="tag num text-2xs">涨停 {tm.limit_up_count}</span>
                    <span className="tag num text-2xs text-accent">{tm.max_board}板高度</span>
                    {tm.lifecycle_stage && (
                      <span
                        className={`tag text-2xs ${
                          tm.lifecycle_tone === "danger"
                            ? "border-[var(--color-danger)] text-danger"
                            : tm.lifecycle_tone === "warn"
                              ? "border-[var(--color-warn)] text-warn"
                              : tm.lifecycle_tone === "up"
                                ? "border-[var(--color-up)] up"
                                : "border-accent text-accent"
                        }`}
                        title={tm.lifecycle_action || ""}
                      >
                        {tm.lifecycle_stage}
                      </span>
                    )}
                  </div>
                  <span className="num text-2xs text-muted">
                    热度 <strong className="text-accent">{tm.heat_score.toFixed(0)}</strong>
                    {tm.main_net_inflow !== 0 && (
                      <span className={`ml-1.5 ${trendClass(tm.main_net_inflow)}`}>
                        {formatAmount(tm.main_net_inflow)}
                      </span>
                    )}
                  </span>
                </div>
                {tm.lifecycle_action && (
                  <div className="text-2xs leading-snug text-faint">
                    战术：{tm.lifecycle_action}
                  </div>
                )}
                <div className="flex flex-wrap items-center gap-1.5 text-2xs">
                  <button
                    type="button"
                    onClick={() =>
                      openPeek(tm.fast_leader.symbol, tm.fast_leader.name, leaderPeekList)
                    }
                    className="rounded-xs border border-[var(--color-up)] bg-canvas px-1.5 py-0.5 text-fg hover:border-accent"
                    title="点击速览前排分时与日K（Enter 可进完整K线）"
                  >
                    前排 {tm.fast_leader.name} ({tm.space_leader.boards}板·封
                    {tm.fast_leader.seal_amount_yi.toFixed(1)}亿)
                  </button>
                  {tm.pioneer_20cm && (
                    <button
                      type="button"
                      onClick={() =>
                        openPeek(tm.pioneer_20cm!.symbol, tm.pioneer_20cm!.name, leaderPeekList)
                      }
                      className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-fg hover:border-accent"
                    >
                      20cm {tm.pioneer_20cm.name}{" "}
                      <span className={trendClass(tm.pioneer_20cm.pct_chg)}>
                        {formatPct(tm.pioneer_20cm.pct_chg)}
                      </span>
                    </button>
                  )}
                  {tm.capacity_core && (
                    <button
                      type="button"
                      onClick={() =>
                        openPeek(tm.capacity_core!.symbol, tm.capacity_core!.name, leaderPeekList)
                      }
                      className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-fg hover:border-accent"
                    >
                      中军 {tm.capacity_core.name}{" "}
                      <span className={trendClass(tm.capacity_core.pct_chg)}>
                        {formatPct(tm.capacity_core.pct_chg)}
                      </span>
                    </button>
                  )}
                </div>
              </div>
            ));
          })()}
        </div>
      </section>

      {/* 防炸撤单雷达 & 本地持仓做 T 提醒（STRAT-06 / STRAT-07） */}
      <section className="panel">
        <div className="panel-head flex-wrap gap-2 py-1.5">
          <span className="panel-title">防炸与持仓做 T</span>
          <Segmented<"decay" | "t0">
            size="sm"
            ariaLabel="盘中风控辅助视图"
            value={rightTab}
            onChange={setRightTab}
            options={[
              { value: "decay", label: `封单防炸 (${data?.seal_decay_radar.length ?? 0})` },
              { value: "t0", label: `持仓做T (${data?.holding_t_signals.length ?? 0})` },
            ]}
          />
        </div>
        {rightTab === "decay" ? (
          <div className="divide-y divide-line">
            {(data?.seal_decay_radar || []).length === 0 ? (
              <div className="px-3.5 py-7 text-center text-xs text-faint">
                当前已封死涨停标的封单稳定，暂无 1 分钟骤降 ≥45% 或薄封单预警。
              </div>
            ) : (
              (data?.seal_decay_radar || []).map((al) => (
                <div
                  key={al.symbol}
                  {...interactiveRowProps(() =>
                    navigate(`/technical/${encodeURIComponent(al.symbol)}`)
                  )}
                  className="cursor-pointer px-3 py-2 text-xs hover:bg-raised"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <span className="font-semibold text-fg-strong">{al.name}</span>
                      <span className="num text-2xs text-faint">{al.symbol}</span>
                      {(al.is_held || al.is_watched) && (
                        <span
                          className="tag text-2xs"
                          style={{
                            borderColor: "var(--color-danger)",
                            color: "var(--color-danger)",
                          }}
                        >
                          {al.is_held ? "持仓" : "自选"}
                        </span>
                      )}
                    </div>
                    <span className="num text-2xs text-faint">{al.triggered_at}</span>
                  </div>
                  <div
                    className="mt-1 text-2xs font-medium"
                    style={{
                      color:
                        al.severity === "critical"
                          ? "var(--color-danger)"
                          : "var(--color-warn)",
                    }}
                  >
                    {al.alert_label}
                  </div>
                  <div className="num mt-0.5 flex items-center justify-between text-2xs text-muted">
                    <span>封单 {formatAmount(al.seal_amount)}</span>
                    <span>封流 {al.seal_to_circ_pct.toFixed(2)}%</span>
                    <span className={trendClass(al.seal_delta_1m_pct)}>
                      1m变化 {formatPct(al.seal_delta_1m_pct)}
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        ) : (
          <div className="divide-y divide-line">
            {(data?.holding_t_signals || []).length === 0 ? (
              <div className="px-3.5 py-7 text-center text-xs text-faint">
                本地模拟持仓暂无偏离 VWAP 扣除摩擦后净空间 ≥1.2% 的正 T / 倒 T 机会。
              </div>
            ) : (
              (data?.holding_t_signals || []).map((sig) => (
                <div
                  key={sig.signal_id}
                  {...interactiveRowProps(() =>
                    navigate(`/technical/${encodeURIComponent(sig.symbol)}`)
                  )}
                  className="cursor-pointer px-3 py-2 text-xs hover:bg-raised"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <span className="font-semibold text-fg-strong">{sig.name}</span>
                      <span className="tag text-2xs text-accent">{sig.sub_tag}</span>
                    </div>
                    <span className={`num font-medium ${trendClass(sig.dist_vwap_pct)}`}>
                      偏离VWAP {formatPct(sig.dist_vwap_pct)}
                    </span>
                  </div>
                  <p className="mt-1 text-2xs leading-relaxed text-muted">{sig.stop_rule}</p>
                </div>
              ))
            )}
          </div>
        )}
      </section>
    </div>
  );
}
