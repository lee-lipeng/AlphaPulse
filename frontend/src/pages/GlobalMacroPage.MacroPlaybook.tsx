import { Activity, TrendingDown, TrendingUp } from "lucide-react";
import { Panel } from "../components/ui/primitives";
import { scoreColorClass, pctClass } from "./GlobalMacroPage.state";
import type { useGlobalMacroPageState } from "./GlobalMacroPage.state";

export function renderMacroPlaybook(state: NonNullable<ReturnType<typeof useGlobalMacroPageState>>) {
  const { navigate, activeTab, data, tier1ChartRef } = state;
  if (!data || activeTab !== "playbook") return null;

  return (
    <div className="space-y-4">
      {/* 全球跨资产实时锚点带 */}
      {data.cross_asset_anchors.length > 0 && (
        <Panel
          title={
            <span className="inline-flex items-center gap-1.5">
              <Activity className="h-3.5 w-3.5 text-accent" />
              全球跨市场实时定价锚（股指 · 汇率 · 铜金比 · 能源）
            </span>
          }
          meta="100% 国内免代理毫秒级直连"
        >
          <div className="grid grid-cols-2 gap-2 p-3 @[540px]/main:grid-cols-3 @[720px]/main:grid-cols-4 @[1080px]/main:grid-cols-6">
            {data.cross_asset_anchors.map((a) => (
              <div key={a.code} className="rounded-sm border border-line bg-canvas px-2.5 py-2">
                <div className="flex items-center justify-between gap-1 text-2xs text-faint">
                  <span className="truncate">{a.name}</span>
                  <span className="shrink-0">{a.category}</span>
                </div>
                <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-2">
                  <span className="num text-sm font-semibold text-fg-strong">{a.price}</span>
                  <span className={`num text-xs font-medium ${pctClass(a.pct_chg)}`}>
                    {a.pct_chg > 0 ? "+" : ""}
                    {a.pct_chg.toFixed(2)}%
                  </span>
                </div>
              </div>
            ))}
          </div>
        </Panel>
      )}

      {/* Tier 1 全球 10 大资产传导矩阵 + Tier 2 A股与全天候落地 */}
      <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
        <Panel
          className="@[1200px]/main:col-span-7"
          title="Tier 1 · 全球 10 大资产与股市顺逆风评分（核心定价层）"
          meta="融合流动性、TIPS 实际利率、增长-通胀象限与美元微笑（透明可审计因子打分）"
        >
          <div className="p-3">
            <div ref={tier1ChartRef} className="h-[320px] w-full" />
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-line text-2xs text-faint">
                  <tr>
                    <th className="py-1.5 pr-2">资产 / 市场</th>
                    <th className="py-1.5 pr-2">分组</th>
                    <th className="py-1.5 pr-2 text-right">顺逆风分</th>
                    <th className="py-1.5 pr-2">定调</th>
                    <th className="py-1.5 pr-2">核心传导逻辑</th>
                    <th className="py-1.5 text-right">场内ETF</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/60">
                  {data.playbook.tier1_global_matrix.map((row) => (
                    <tr key={row.asset_id} className="hover:bg-raised/40">
                      <td className="whitespace-nowrap py-1.5 pr-2 font-medium text-fg-strong">{row.name}</td>
                      <td className="whitespace-nowrap py-1.5 pr-2 text-2xs text-faint">{row.group}</td>
                      <td className={`num whitespace-nowrap py-1.5 pr-2 text-right font-semibold ${scoreColorClass(row.score)}`}>
                        {row.score > 0 ? "+" : ""}
                        {row.score.toFixed(0)}
                      </td>
                      <td className={`whitespace-nowrap py-1.5 pr-2 text-2xs font-medium ${scoreColorClass(row.score)}`}>
                        {row.stance}
                      </td>
                      <td className="py-1.5 pr-2 text-2xs text-muted">{row.driver}</td>
                      <td className="py-1.5 text-right">
                        {row.etf_proxy ? (
                          <button
                            type="button"
                            onClick={() => navigate(`/technical/${encodeURIComponent(row.etf_proxy)}`)}
                            className="num text-2xs text-accent hover:underline"
                          >
                            {row.etf_proxy}
                          </button>
                        ) : (
                          <span className="text-2xs text-faint">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </Panel>

        <div className="space-y-4 @[1200px]/main:col-span-5">
          {/* Tier 2: A股与国内全天候落地映射 */}
          <Panel
            title="Tier 2 · 港A股风格倾斜与内外共振诊断"
            meta="将全球宏观资金流映射至 A 股主线与国内场内全天候 ETF"
          >
            <div className="space-y-3 p-3">
              <div className="rounded-sm border border-accent/35 bg-canvas p-2.5 text-xs leading-relaxed text-fg">
                <div className="text-2xs font-semibold text-accent">
                  全球宏观 × A股五维晴雨表 交叉诊断
                </div>
                <div className="mt-1">{data.playbook.a_share_cross_verification.diagnosis}</div>
              </div>

              <div className="space-y-2">
                {data.playbook.tier2_a_share_styles.map((st, idx) => (
                  <div key={idx} className="rounded-sm border border-line bg-canvas p-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-fg-strong">{st.style}</span>
                      <span className="rounded-xs border border-accent/35 bg-accent/10 px-1.5 py-0.5 text-2xs font-medium text-accent">
                        {st.bias}
                      </span>
                    </div>
                    <div className="mt-1 text-2xs text-muted">{st.rationale}</div>
                    <div className="num mt-1 text-2xs text-faint">参考标尺：{st.etf}</div>
                  </div>
                ))}
              </div>
            </div>
          </Panel>

          {/* Top 3 机会 vs Top 3 尾部风险 */}
          <Panel title="前瞻机会与尾部风险（附量化证伪红线）">
            <div className="space-y-3 p-3">
              <div>
                <div className="mb-1.5 inline-flex items-center gap-1 text-xs font-semibold text-up">
                  <TrendingUp className="h-3.5 w-3.5" />
                  Top 3 潜在顺风机会
                </div>
                <div className="space-y-1.5">
                  {data.playbook.opportunities.map((o, i) => (
                    <div key={i} className="rounded-sm border border-up/25 bg-canvas p-2 text-2xs">
                      <div className="font-semibold text-fg-strong">{o.title}</div>
                      <div className="mt-0.5 text-muted">{o.logic}</div>
                      <div className="mt-0.5 text-faint">证伪线：{o.falsification}</div>
                    </div>
                  ))}
                </div>
              </div>

              <div>
                <div className="mb-1.5 inline-flex items-center gap-1 text-xs font-semibold text-down">
                  <TrendingDown className="h-3.5 w-3.5" />
                  Top 3 核心尾部风险
                </div>
                <div className="space-y-1.5">
                  {data.playbook.risks.map((r, i) => (
                    <div key={i} className="rounded-sm border border-down/25 bg-canvas p-2 text-2xs">
                      <div className="font-semibold text-fg-strong">{r.title}</div>
                      <div className="mt-0.5 text-muted">{r.logic}</div>
                      <div className="mt-0.5 text-faint">解除条件：{r.falsification}</div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </Panel>
        </div>
      </div>
    </div>
  );
}
