import { AlertTriangle, Search } from "lucide-react";
import { toast } from "../stores/toast";
import { Button, DataState, Panel, SecuritySearchInput } from "../components/ui/primitives";
import { RELATION_LABEL, TRAJECTORY_ACTION_BADGE, REGIME_SHORT_LABEL, FiveStateBar } from "./EvolutionStudioPage.state";
import type { useEvolutionStudioPageState } from "./EvolutionStudioPage.state";

export function renderSeatDynamics(state: NonNullable<ReturnType<typeof useEvolutionStudioPageState>>) {
  const { navigate, tab, seatKeyword, setSeatKeyword, onlyDrifted, setOnlyDrifted, selectedBranch,
    setSelectedBranch, forecastSymInput, setForecastSymInput, forecastRes, setForecastRes,
    stockForecast, lhbProfilesQuery, branchDeepQuery, adoptDarkhorseMut, forecastMut, ov,
  } = state;
  if (!ov) return null;
  return (<>

            {/* ================= Tab 4: 龙虎榜席位五态动力学与协同图谱雷达 ================= */}
            {tab === "lhb" && (
              <div className="space-y-4">
                <Panel
                  title="单股龙虎榜多席位次日博弈推演器"
                  meta="基于买五席位历史跨日操作轨迹、贝叶斯五态概率与协同/毒药图谱实时预测次日砸盘、兑现、格局、加仓与做T概率"
                >
                  <div className="space-y-3 p-3.5">
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        const target = (forecastRes?.symbol || forecastSymInput).trim();
                        if (!target || (forecastRes && !forecastRes.canSubmit)) {
                          toast.error("请先通过代码 / 名称 / 拼音选择有效证券");
                          return;
                        }
                        forecastMut.mutate(target);
                      }}
                      className="flex flex-wrap items-center gap-2"
                    >
                      <SecuritySearchInput
                        controlSize="sm"
                        showSearchIcon
                        value={forecastSymInput}
                        onChange={(nextSym) => setForecastSymInput(nextSym)}
                        onSelect={(item) => forecastMut.mutate(item.symbol)}
                        onResolutionChange={setForecastRes}
                        placeholder="输入代码 / 名称 / 拼音（如 gzmt / 中信证券 / 000001）查询龙虎榜次日席位博弈…"
                        ariaLabel="龙虎榜次日席位博弈证券搜索"
                        className="min-w-[280px] flex-1"
                      />
                      <Button
                        type="submit"
                        size="sm"
                        variant="primary"
                        disabled={
                          !(forecastRes ? forecastRes.canSubmit : Boolean(forecastSymInput.trim())) ||
                          forecastMut.isPending
                        }
                      >
                        <Search className="h-3.5 w-3.5" />
                        {forecastMut.isPending ? "推演中…" : "次日博弈推演"}
                      </Button>
                    </form>

                    {stockForecast && stockForecast.has_lhb_data && stockForecast.action_probs && (
                      <div className="space-y-2.5 rounded-sm border border-accent/35 bg-canvas p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() =>
                                navigate(`/technical/${encodeURIComponent(stockForecast.symbol)}`)
                              }
                              className="text-sm font-semibold text-fg-strong hover:text-accent"
                            >
                              {stockForecast.symbol}
                            </button>
                            <span className="tag text-2xs text-accent">
                              主导预测：{stockForecast.dominant_label}
                            </span>
                            <span className="num text-2xs text-faint">
                              上榜日 {stockForecast.trade_date} · 动态分修正{" "}
                              {stockForecast.dynamics_score_adj >= 0 ? "+" : ""}
                              {stockForecast.dynamics_score_adj}
                            </span>
                          </div>
                          <div className="num flex items-center gap-3 text-2xs">
                            {stockForecast.expected_t1_open_pct != null && (
                              <span>
                                预期竞价{" "}
                                <strong
                                  className={
                                    stockForecast.expected_t1_open_pct >= 0
                                      ? "text-up"
                                      : "text-down"
                                  }
                                >
                                  {stockForecast.expected_t1_open_pct >= 0 ? "+" : ""}
                                  {stockForecast.expected_t1_open_pct}%
                                </strong>
                              </span>
                            )}
                            {stockForecast.expected_t1_high_pct != null && (
                              <span>
                                预期冲高{" "}
                                <strong className="text-up">
                                  +{stockForecast.expected_t1_high_pct}%
                                </strong>
                              </span>
                            )}
                          </div>
                        </div>

                        <FiveStateBar probs={stockForecast.action_probs} />
                        <p className="leading-relaxed text-muted">
                          {stockForecast.tactical_counterplay}
                        </p>

                        {stockForecast.seat_breakdowns.length > 0 && (
                          <div className="grid grid-cols-1 gap-2 pt-1 md:grid-cols-2">
                            {stockForecast.seat_breakdowns.map((sb) => (
                              <div
                                key={sb.branch_name}
                                className="rounded-xs border border-line bg-panel p-2"
                              >
                                <div className="flex items-center justify-between gap-1.5">
                                  <button
                                    type="button"
                                    onClick={() => setSelectedBranch(sb.branch_name)}
                                    className="truncate text-left font-medium text-fg-strong hover:text-accent"
                                  >
                                    {sb.branch_name}
                                  </button>
                                  <span className="num shrink-0 text-2xs text-up">
                                    净买 {sb.net_wan >= 0 ? "+" : ""}
                                    {sb.net_wan}万
                                  </span>
                                </div>
                                <div className="mt-0.5 flex items-center justify-between text-2xs text-faint">
                                  <span>{sb.archetype}</span>
                                  <span>置信度 {(sb.confidence * 100).toFixed(0)}%</span>
                                </div>
                                <div className="mt-1">
                                  <FiveStateBar probs={sb.action_probs} compact />
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </Panel>

                <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
                  <Panel
                    title={`风格漂移告警 (${ov.lhb_radar.drift_alerts.length})`}
                    meta="近15日 vs 近90日行为分布 JS 散度异动"
                  >
                    {ov.lhb_radar.drift_alerts.length === 0 ? (
                      <div className="p-4 text-xs text-faint">近期未侦测到显著席位风格漂移。</div>
                    ) : (
                      <div className="divide-y divide-line text-xs">
                        {ov.lhb_radar.drift_alerts.slice(0, 6).map((d) => (
                          <div key={d.branch_name} className="space-y-1 p-3">
                            <div className="flex items-center justify-between gap-2">
                              <button
                                type="button"
                                onClick={() => setSelectedBranch(d.branch_name)}
                                className="truncate font-medium text-fg-strong hover:text-accent"
                              >
                                {d.branch_name}
                              </button>
                              <span className="num shrink-0 text-2xs text-warn">
                                JS {d.drift_js_divergence.toFixed(2)}
                              </span>
                            </div>
                            <div className="text-2xs text-muted">
                              当前原型：{d.inferred_archetype}
                            </div>
                            <FiveStateBar probs={d.action_probs} compact />
                          </div>
                        ))}
                      </div>
                    )}
                  </Panel>

                  <Panel
                    title={`新晋黑马席位 (${ov.lhb_radar.darkhorse_branches.length})`}
                    meta="高体量/高格局但尚未人工打标，可一键入库"
                  >
                    {ov.lhb_radar.darkhorse_branches.length === 0 ? (
                      <div className="p-4 text-xs text-faint">
                        暂无未打标新晋黑马，点击右上角「龙虎榜五态重算」扩充历史样本。
                      </div>
                    ) : (
                      <div className="divide-y divide-line text-xs">
                        {ov.lhb_radar.darkhorse_branches.slice(0, 6).map((dh) => (
                          <div key={dh.branch_name} className="space-y-1.5 p-3">
                            <div className="flex items-center justify-between gap-2">
                              <button
                                type="button"
                                onClick={() => setSelectedBranch(dh.branch_name)}
                                className="truncate font-medium text-fg-strong hover:text-accent"
                              >
                                {dh.branch_name}
                              </button>
                              <Button
                                size="sm"
                                disabled={adoptDarkhorseMut.isPending}
                                onClick={() => adoptDarkhorseMut.mutate(dh)}
                              >
                                采纳入库
                              </Button>
                            </div>
                            <div className="num text-2xs text-faint">
                              均买 {dh.avg_buy_wan}万 · 有效样本 {dh.effective_samples} · 预期竞价{" "}
                              {dh.exp_t1_open_pct != null
                                ? `${dh.exp_t1_open_pct >= 0 ? "+" : ""}${dh.exp_t1_open_pct}%`
                                : "-"}
                            </div>
                            <FiveStateBar probs={dh.action_probs} compact />
                          </div>
                        ))}
                      </div>
                    )}
                  </Panel>

                  <Panel
                    title={`协同马甲与毒药图谱 (${ov.lhb_radar.graph_highlights.length})`}
                    meta="基于近60日 PMI 与次日同步卖出率识别"
                  >
                    {ov.lhb_radar.graph_highlights.length === 0 ? (
                      <div className="p-4 text-xs text-faint">
                        随着龙虎榜历史轨迹累积，此处将自动浮现同进同出马甲军团与毒药同车预警。
                      </div>
                    ) : (
                      <div className="divide-y divide-line text-xs">
                        {ov.lhb_radar.graph_highlights.slice(0, 6).map((g, i) => {
                          const rl = RELATION_LABEL[g.relation_tag] || RELATION_LABEL.normal_co;
                          return (
                            <div
                              key={`${g.branch_a}-${g.branch_b}-${i}`}
                              className="space-y-1 p-3"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span
                                  className={`rounded border px-1.5 py-0.5 text-2xs ${rl.cls}`}
                                >
                                  {rl.label}
                                </span>
                                <span className="num text-2xs text-faint">
                                  共买 {g.co_buy_count}次 · PMI {g.pmi_score}
                                </span>
                              </div>
                              <div className="truncate text-2xs text-fg-strong">
                                {g.branch_a} ⇄ {g.branch_b}
                              </div>
                              <div className="num text-2xs text-muted">
                                同步卖出 {g.same_exit_ratio}% · 协同超额{" "}
                                {g.synergy_alpha_pct != null
                                  ? `${g.synergy_alpha_pct >= 0 ? "+" : ""}${g.synergy_alpha_pct}%`
                                  : "-"}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </Panel>
                </div>

                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  <Panel
                    className={selectedBranch ? "xl:col-span-7" : "xl:col-span-12"}
                    title="全市场活跃席位五态概率排行榜"
                    meta="点击任意营业部穿透查看跨日战役历史、分周期习惯与协同伙伴"
                    actions={
                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="text"
                          value={seatKeyword}
                          onChange={(e) => setSeatKeyword(e.target.value)}
                          placeholder="搜索营业部关键词…"
                          className="input input-sm w-44 text-xs"
                        />
                        <label className="inline-flex cursor-pointer items-center gap-1 text-2xs text-muted">
                          <input
                            type="checkbox"
                            checked={onlyDrifted}
                            onChange={(e) => setOnlyDrifted(e.target.checked)}
                          />
                          仅看漂移
                        </label>
                      </div>
                    }
                  >
                    <DataState
                      loading={lhbProfilesQuery.isLoading}
                      empty={(lhbProfilesQuery.data?.items.length ?? 0) === 0}
                      emptyText="暂无已建模席位数据，请点击右上角「龙虎榜五态重算」启动同步与建模"
                    >
                      <div className="max-h-[460px] overflow-auto">
                        <table className="w-full border-collapse text-left text-xs">
                          <thead className="sticky top-0 bg-panel">
                            <tr className="border-b border-line text-2xs text-faint">
                              <th className="px-3 py-2 font-medium">营业部席位 / 原型</th>
                              <th className="px-2 py-2 text-right font-medium">均买 / 置信</th>
                              <th className="px-2 py-2 font-medium">
                                次日五态概率 (加仓/格局/兑现/做T/核砸)
                              </th>
                              <th className="px-2 py-2 text-right font-medium">预期竞价 / 回撤</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-line">
                            {(lhbProfilesQuery.data?.items ?? []).map((item) => (
                              <tr
                                key={item.branch_name}
                                onClick={() => setSelectedBranch(item.branch_name)}
                                className={`cursor-pointer hover:bg-raised/50 ${
                                  selectedBranch === item.branch_name ? "bg-accent/10" : ""
                                }`}
                              >
                                <td className="max-w-[240px] px-3 py-2">
                                  <div className="flex items-center gap-1.5">
                                    <span className="truncate font-medium text-fg-strong">
                                      {item.branch_name}
                                    </span>
                                    {item.drift_alert_flag && (
                                      <AlertTriangle
                                        className="h-3.5 w-3.5 shrink-0 text-warn"
                                        aria-label="风格漂移告警"
                                      />
                                    )}
                                  </div>
                                  <div className="text-2xs text-faint">
                                    {item.inferred_archetype}
                                  </div>
                                </td>
                                <td className="num px-2 py-2 text-right text-2xs">
                                  <div className="text-fg-strong">{item.avg_buy_wan}万</div>
                                  <div className="text-faint">
                                    置信 {(item.confidence * 100).toFixed(0)}%
                                  </div>
                                </td>
                                <td className="min-w-[200px] px-2 py-2">
                                  <FiveStateBar probs={item.action_probs} />
                                </td>
                                <td className="num px-2 py-2 text-right text-2xs">
                                  <div
                                    className={
                                      (item.exp_t1_open_pct ?? 0) >= 0 ? "text-up" : "text-down"
                                    }
                                  >
                                    {item.exp_t1_open_pct != null
                                      ? `${item.exp_t1_open_pct >= 0 ? "+" : ""}${item.exp_t1_open_pct}%`
                                      : "-"}
                                  </div>
                                  <div className="text-faint">
                                    {item.exp_t1_fade_pct != null
                                      ? `回落 ${item.exp_t1_fade_pct}%`
                                      : "-"}
                                  </div>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </DataState>
                  </Panel>

                  {selectedBranch && (
                    <Panel
                      className="xl:col-span-5"
                      title="席位深度穿透档案"
                      meta={selectedBranch}
                      actions={
                        <Button size="sm" onClick={() => setSelectedBranch("")}>
                          关闭
                        </Button>
                      }
                    >
                      <DataState loading={branchDeepQuery.isLoading} empty={!branchDeepQuery.data}>
                        {branchDeepQuery.data && (
                          <div className="space-y-3 p-3.5 text-xs">
                            <div className="rounded-sm border border-line bg-canvas p-2.5">
                              <div className="flex items-center justify-between">
                                <span className="font-semibold text-fg-strong">
                                  {branchDeepQuery.data.profile.inferred_archetype}
                                </span>
                                <span className="num text-2xs text-faint">
                                  有效样本 {branchDeepQuery.data.profile.effective_samples} · 20cm占比{" "}
                                  {branchDeepQuery.data.profile.pref_20cm_ratio}%
                                </span>
                              </div>
                              <div className="mt-2">
                                <FiveStateBar probs={branchDeepQuery.data.profile.action_probs} />
                              </div>
                            </div>

                            {(() => {
                              const regimeEntries = Object.entries(
                                branchDeepQuery.data.by_regime || {}
                              ).filter(([k]) => k !== "ALL");
                              if (regimeEntries.length === 0) return null;
                              return (
                                <div>
                                  <div className="mb-1 text-2xs font-medium text-faint">
                                    分市场周期习惯拆解
                                  </div>
                                  <div className="space-y-1.5">
                                    {regimeEntries.map(([regKey, rp]) => (
                                      <div
                                        key={regKey}
                                        className="rounded-xs border border-line bg-canvas px-2.5 py-1.5 text-2xs"
                                      >
                                        <div className="mb-1 flex items-center justify-between gap-2">
                                          <span className="font-medium text-fg-strong">
                                            {REGIME_SHORT_LABEL[regKey] || regKey}
                                          </span>
                                          <span className="num text-faint">
                                            有效样本 {rp.effective_samples} · {rp.inferred_archetype}
                                          </span>
                                        </div>
                                        <FiveStateBar probs={rp.action_probs} compact />
                                      </div>
                                    ))}
                                  </div>
                                </div>
                              );
                            })()}

                            {branchDeepQuery.data.partners.length > 0 && (
                              <div>
                                <div className="mb-1 text-2xs font-medium text-faint">
                                  高频协同 / 关联席位
                                </div>
                                <div className="space-y-1">
                                  {branchDeepQuery.data.partners.slice(0, 4).map((pt) => {
                                    const rl =
                                      RELATION_LABEL[pt.relation_tag] || RELATION_LABEL.normal_co;
                                    return (
                                      <div
                                        key={pt.partner_branch}
                                        className="flex items-center justify-between gap-2 rounded-xs border border-line bg-canvas px-2 py-1 text-2xs"
                                      >
                                        <span className="truncate text-fg">
                                          {pt.partner_branch}
                                        </span>
                                        <span
                                          className={`shrink-0 rounded border px-1 py-0.5 ${rl.cls}`}
                                        >
                                          {rl.label} ({pt.co_buy_count}次)
                                        </span>
                                      </div>
                                    );
                                  })}
                                </div>
                              </div>
                            )}

                            <div>
                              <div className="mb-1 text-2xs font-medium text-faint">
                                近期真实跨日战役轨迹
                              </div>
                              <div className="max-h-56 space-y-1 overflow-auto">
                                {branchDeepQuery.data.recent_trajectories.map((tr, i) => {
                                  const ab =
                                    TRAJECTORY_ACTION_BADGE[tr.observed_action] || {
                                      label: tr.observed_action,
                                      cls: "border-line text-faint",
                                    };
                                  return (
                                    <div
                                      key={`${tr.entry_date}-${tr.symbol}-${i}`}
                                      className="flex items-center justify-between gap-2 rounded-xs border border-line bg-canvas px-2 py-1.5 text-2xs"
                                    >
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <span className="num text-faint">{tr.entry_date}</span>
                                        <button
                                          type="button"
                                          onClick={() =>
                                            navigate(`/technical/${encodeURIComponent(tr.symbol)}`)
                                          }
                                          className="font-medium text-fg-strong hover:text-accent"
                                        >
                                          {tr.symbol}
                                        </button>
                                        <span className={`rounded border px-1 py-0.5 ${ab.cls}`}>
                                          {ab.label}
                                        </span>
                                      </div>
                                      <div className="num shrink-0 text-right">
                                        <span className="text-muted">买{tr.entry_buy_wan}万</span>{" "}
                                        {tr.t1_close_ret_pct != null && (
                                          <span
                                            className={
                                              tr.t1_close_ret_pct >= 0 ? "text-up" : "text-down"
                                            }
                                          >
                                            次日 {tr.t1_close_ret_pct >= 0 ? "+" : ""}
                                            {tr.t1_close_ret_pct}%
                                          </span>
                                        )}
                                      </div>
                                    </div>
                                  );
                                })}
                              </div>
                            </div>
                          </div>
                        )}
                      </DataState>
                    </Panel>
                  )}
                </div>
              </div>
            )}
          </>);
}
