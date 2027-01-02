import { AlertTriangle, CheckCircle2, Landmark } from "lucide-react";
import { MacroAnaloguesCard } from "../components/widgets/MacroAnaloguesCard";
import { GlobalMacroFlowsTab } from "../components/widgets/GlobalMacroFlowsTab";
import { BisCrossBorderLiquidityCard, FedWatchPathPanel, OecdImfBisPanel } from "../components/widgets/GlobalMacroPhase2Panels";
import { Notice, Panel, Segmented } from "../components/ui/primitives";
import { type MacroTab, fmtVal, fmtSigned } from "./GlobalMacroPage.state";
import type { useGlobalMacroPageState } from "./GlobalMacroPage.state";
import { renderMacroPlaybook } from "./GlobalMacroPage.MacroPlaybook";

export function renderMacroSignals(state: NonNullable<ReturnType<typeof useGlobalMacroPageState>>) {
  const {
    activeTab, setActiveTab, data, usdLiqChartRef, cnMoneyChartRef, yieldCurveChartRef,
    decompChartRef, quadrantChartRef,
  } = state;
  if (!data) return null;
  return (<>

          {/* CIO 一句话总定调 + 黑天鹅风险提示条 */}
          <Notice tone={data.black_swan_alerts.length > 0 ? "warn" : "info"}>
            <div className="flex flex-col gap-1">
              <div className="text-xs font-medium text-fg-strong">
                CIO 宏观总定调：{data.banner.cio_headline}
              </div>
              {data.black_swan_alerts.length > 0 ? (
                <div className="flex flex-wrap gap-2 pt-0.5 text-2xs">
                  {data.black_swan_alerts.map((a) => (
                    <span
                      key={a.rule_type}
                      className="inline-flex items-center gap-1 rounded-xs border border-danger/40 bg-danger/10 px-2 py-0.5 text-danger"
                    >
                      <AlertTriangle className="h-3 w-3" />
                      [{a.severity}] {a.title}（{a.metric}）
                    </span>
                  ))}
                </div>
              ) : (
                <div className="inline-flex items-center gap-1 text-2xs text-ok">
                  <CheckCircle2 className="h-3 w-3" />
                  9 项全球宏观黑天鹅风控红线（HY OAS / 萨姆 / TIPS实际利率 / 美元抽水 / VIX / 离岸汇率 / 日元套息 / FedWatch再定价 / Open-RAI）当前均未触发。
                </div>
              )}
            </div>
          </Notice>

          {/* 6 大华尔街专业视图切换 */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="max-w-full overflow-x-auto pb-0.5">
              <Segmented
                value={activeTab}
                onChange={(v) => setActiveTab(v as MacroTab)}
                options={[
                  { value: "playbook", label: "全景与股市传导" },
                  { value: "liquidity", label: "流动性管道" },
                  { value: "rates", label: "央行与利率路径" },
                  { value: "cycle", label: "周期与衰退雷达" },
                  { value: "flows", label: "资金流与聪明钱" },
                  { value: "ic_calendar", label: "AI 投委会与日历" },
                ]}
              />
            </div>
            {(data.data_mode === "domestic_direct" || data.data_mode === "hybrid_direct") && (
              <span className="text-2xs text-warn">
                {data.data_mode === "hybrid_direct"
                  ? "已全维免代理直连国内 + NY Fed / 财政部TIPS / CBOE / ECB / BIS / OECD / IMF / CFTC；仅 FRED 信用利差/萨姆需可选海外通道"
                  : "当前为无代理国内直连底座；点「全量同步」或配置「海外通道」解锁联储管道与信用利差"}
              </span>
            )}
          </div>

          {/* ================================================================= */}
          {/* Tab 1: 全景与全球股市传导剧本                                       */}
          {/* ================================================================= */}
          {renderMacroPlaybook(state)}

          {/* ================================================================= */}
          {/* Tab 2: 全球流动性与资金管道                                         */}
          {/* ================================================================= */}
          {activeTab === "liquidity" && (
            <div className="space-y-4">
              {/* 美联储美元净流动性精准管道 */}
              <Panel
                title="美联储美元净流动性管道（USD Net Liquidity = WALCL − WDTGAL − ON RRP）"
                meta={
                  data.liquidity.usd_net_liquidity.available
                    ? `截至 ${data.liquidity.usd_net_liquidity.as_of} · 单位：十亿美元 (USD Billions)`
                    : "需同步 FRED / NY Fed / US Treasury 官方源"
                }
              >
                <div className="space-y-3 p-3">
                  <div className="grid grid-cols-2 gap-2 @[540px]/main:grid-cols-3 @[1080px]/main:grid-cols-6">
                    {[
                      { label: "USD 净流动性", val: fmtVal(data.liquidity.usd_net_liquidity.net_liquidity_b, "B", 1), sub: `13W ${fmtSigned(data.liquidity.usd_net_liquidity.delta_13w_b, "B", 0)}` },
                      {
                        label:
                          data.liquidity.usd_net_liquidity.fed_assets_source === "nyfed_soma"
                            ? "联储 SOMA 持仓"
                            : "美联储总资产 WALCL",
                        val: fmtVal(data.liquidity.usd_net_liquidity.fed_assets_b, "B", 1),
                        sub:
                          data.liquidity.usd_net_liquidity.fed_assets_source === "nyfed_soma"
                            ? "NY Fed SOMA（免代理直连）"
                            : "H.4.1 周三存量",
                      },
                      { label: "财政部账户 TGA", val: fmtVal(data.liquidity.usd_net_liquidity.tga_b, "B", 1), sub: "回补=抽水 / 释放=注水" },
                      { label: "隔夜逆回购 ON RRP", val: fmtVal(data.liquidity.usd_net_liquidity.rrp_b, "B", 1), sub: "货基缓冲垫余量" },
                      { label: "银行准备金 WRBWFRBL", val: fmtVal(data.liquidity.usd_net_liquidity.bank_reserves_b, "B", 1), sub: "红线 < 2900B" },
                      {
                        label: "紧急管道 (SRF/贴现)",
                        val: `${fmtVal(data.liquidity.usd_net_liquidity.srf_usage_b, "B", 1)} / ${fmtVal(data.liquidity.usd_net_liquidity.discount_window_b, "B", 1)}`,
                        sub: `状态：${data.liquidity.usd_net_liquidity.plumbing_stress_level}`,
                      },
                    ].map((card, i) => (
                      <div key={i} className="rounded-sm border border-line bg-canvas p-2.5">
                        <div className="text-2xs text-faint">{card.label}</div>
                        <div className="num mt-1 text-sm font-semibold text-fg-strong">{card.val}</div>
                        <div className="mt-0.5 text-2xs text-muted">{card.sub}</div>
                      </div>
                    ))}
                  </div>

                  {data.liquidity.usd_net_liquidity.plumbing_flags.length > 0 && (
                    <Notice tone="warn">
                      {data.liquidity.usd_net_liquidity.plumbing_flags.join("；")}
                    </Notice>
                  )}

                  {data.liquidity.usd_net_liquidity.history.length > 0 ? (
                    <div ref={usdLiqChartRef} className="h-[300px] w-full" />
                  ) : (
                    <div className="rounded-sm border border-dashed border-line bg-canvas p-6 text-center text-xs text-muted">
                      {data.liquidity.usd_net_liquidity.tga_b != null || data.liquidity.usd_net_liquidity.rrp_b != null
                        ? "已直连获取财政部 TGA 与纽约联储 ON RRP，点击右上角「全量同步」补充联储周度资产持仓后即可绘制美元净流动性曲线。"
                        : "美联储周度资产负债表与 TGA/RRP 尚未同步，请点击右上角「全量同步」。"}
                    </div>
                  )}
                </div>
              </Panel>

              {/* 中国内生信用脉冲（100% 无代理可用）+ G4 央行扩表脉冲 */}
              <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
                <Panel
                  className="@[1200px]/main:col-span-7"
                  title="中国货币供应（M1 / M2 剪刀差）与内生信用脉冲"
                  meta={`100% 国内无代理直连 · 截至 ${data.liquidity.china_credit_pulse.as_of || "待同步"}`}
                >
                  <div className="space-y-3 p-3">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                      <div className="rounded-sm border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">M2 / M1 同比</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.m2_yoy, "%", 1)} /{" "}
                          {fmtVal(data.liquidity.china_credit_pulse.m1_yoy, "%", 1)}
                        </div>
                        <div className="num text-2xs text-accent">
                          剪刀差 {fmtSigned(data.liquidity.china_credit_pulse.m1_m2_scissors, "%", 1)}
                        </div>
                      </div>
                      <div className="rounded-sm border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">社融当月 / 近3月</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.social_fin_latest_yi, "亿", 0)}
                        </div>
                        <div className="num text-2xs text-muted">
                          3M 累计 {fmtVal(data.liquidity.china_credit_pulse.social_fin_3m_yi, "亿", 0)}
                        </div>
                      </div>
                      <div className="rounded-sm border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">1Y / 5Y LPR · 存准</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.lpr_1y, "%")} /{" "}
                          {fmtVal(data.liquidity.china_credit_pulse.lpr_5y, "%")}
                        </div>
                        <div className="num text-2xs text-muted">
                          大型存准 {fmtVal(data.liquidity.china_credit_pulse.rrr_large, "%", 2)}
                        </div>
                      </div>
                      <div className="rounded-sm border border-line bg-canvas p-2">
                        <div className="text-2xs text-faint">外汇 / 黄金储备</div>
                        <div className="num mt-0.5 text-sm font-semibold text-fg-strong">
                          {fmtVal(data.liquidity.china_credit_pulse.fx_reserves_usd_yi, "亿$", 0)}
                        </div>
                        <div className="num text-2xs text-warn">
                          黄金 {fmtVal(data.liquidity.china_credit_pulse.gold_reserves_wan_oz, "万盎司", 0)}
                        </div>
                      </div>
                    </div>

                    {data.liquidity.china_credit_pulse.history.length > 0 ? (
                      <div ref={cnMoneyChartRef} className="h-[260px] w-full" />
                    ) : (
                      <div className="p-4 text-center text-xs text-faint">请点击「国内快刷」拉取 M1/M2 序列</div>
                    )}
                  </div>
                </Panel>

                <Panel
                  className="@[1200px]/main:col-span-5"
                  title="G5 主要央行广义流动性脉冲（Fed · ECB · BoJ · PBoC · BoE）"
                  meta="≥3 家同步扩表构成强顺风，≥3 家缩表构成估值逆风"
                >
                  <div className="overflow-x-auto p-3">
                    {data.liquidity.cb_balance_pulses.length === 0 ? (
                      <div className="p-4 text-center text-xs text-faint">暂无央行资产负债表脉冲数据</div>
                    ) : (
                      <table className="w-full min-w-[360px] text-left text-xs">
                        <thead className="border-b border-line text-2xs text-faint">
                          <tr>
                            <th className="py-1.5">央行维度</th>
                            <th className="py-1.5 text-right">最新存量/增速</th>
                            <th className="py-1.5 text-right">3M动量</th>
                            <th className="py-1.5 text-right">状态</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-line/60">
                          {data.liquidity.cb_balance_pulses.map((cb) => (
                            <tr key={cb.series_id}>
                              <td className="py-2">
                                <div className="font-medium text-fg-strong">{cb.label}</div>
                                <div className="text-2xs text-faint">{cb.obs_date || "—"}</div>
                              </td>
                              <td className="num py-2 text-right text-fg">
                                {cb.value} <span className="text-2xs text-faint">{cb.unit}</span>
                              </td>
                              <td
                                className={`num py-2 text-right ${
                                  cb.momentum_3m != null
                                    ? cb.momentum_3m > 0.2
                                      ? "text-up"
                                      : cb.momentum_3m < -0.2
                                        ? "text-down"
                                        : "text-muted"
                                    : "text-muted"
                                }`}
                              >
                                {fmtSigned(cb.momentum_3m, "%", 2)}
                              </td>
                              <td className="py-2 text-right">
                                <span
                                  className={`rounded-xs px-1.5 py-0.5 text-2xs font-medium ${
                                    cb.stance.includes("扩表")
                                      ? "bg-up/15 text-up"
                                      : "bg-warn/15 text-warn"
                                  }`}
                                >
                                  {cb.stance}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                </Panel>
              </div>

              <BisCrossBorderLiquidityCard bisUsd={data.liquidity.bis_cross_border_usd} />
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 3: 央行政策利率、自研 FedWatch 与美债三因子曲线                    */}
          {/* ================================================================= */}
          {activeTab === "rates" && (
            <div className="space-y-4">
              <FedWatchPathPanel fedwatch={data.rates.fedwatch} />

              {/* 美中收益率曲线 + 美债10Y三因子拆解 */}
              <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
                <Panel
                  className="@[1200px]/main:col-span-5"
                  title="美中主权收益率曲线与 20 日曲线形态"
                  meta={`US ${data.rates.us_curve.as_of || "—"} · CN ${data.rates.cn_curve.as_of || "—"}${data.rates.spreads.eu_10y != null ? ` · 欧元区10Y ${data.rates.spreads.eu_10y.toFixed(2)}%` : ""}`}
                >
                  <div className="space-y-2.5 p-3">
                    <div ref={yieldCurveChartRef} className="h-[230px] w-full" />
                    <div className="rounded-sm border border-line bg-canvas p-2.5 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2 font-medium text-fg-strong">
                        <span>{data.rates.curve_regime.label}</span>
                        <span className="num text-2xs text-muted">
                          2Y {fmtSigned(data.rates.curve_regime.us2y_chg_20d_bp, "bp", 0)} · 10Y{" "}
                          {fmtSigned(data.rates.curve_regime.us10y_chg_20d_bp, "bp", 0)}
                        </span>
                      </div>
                      <div className="mt-1 text-2xs text-muted">{data.rates.curve_regime.implication}</div>
                    </div>
                  </div>
                </Panel>

                <Panel
                  className="@[1200px]/main:col-span-7"
                  title="美债 10Y 三因子结构拆解（名义 = TIPS 实际利率 + 盈亏平衡通胀 · 叠加期限溢价）"
                  meta="美国财政部官方每日 TIPS 直连 + Rates Desk 剖析"
                >
                  <div className="space-y-2.5 p-3">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                      {[
                        { label: "美债 10Y 名义", val: fmtVal(data.rates.us10y_decomposition.nominal_10y, "%") },
                        { label: "10Y TIPS 实际", val: fmtVal(data.rates.us10y_decomposition.real_10y_tips, "%") },
                        { label: "10Y 盈亏平衡通胀", val: fmtVal(data.rates.us10y_decomposition.breakeven_10y, "%") },
                        { label: "5Y5Y 远期通胀", val: fmtVal(data.rates.us10y_decomposition.forward_5y5y, "%") },
                        { label: "10Y 期限溢价", val: fmtVal(data.rates.us10y_decomposition.term_premium_10y, "%") },
                      ].map((m, i) => (
                        <div key={i} className="rounded-sm border border-line bg-canvas px-2 py-1.5">
                          <div className="text-2xs text-faint">{m.label}</div>
                          <div className="num mt-0.5 text-sm font-semibold text-fg-strong">{m.val}</div>
                        </div>
                      ))}
                    </div>
                    <div ref={decompChartRef} className="h-[225px] w-full" />
                  </div>
                </Panel>
              </div>

              {/* 全球主要央行政策利率矩阵 */}
              <Panel
                title={
                  <span className="inline-flex items-center gap-1.5">
                    <Landmark className="h-3.5 w-3.5 text-accent" />
                    全球主要央行政策利率矩阵与加降息扩散指数
                  </span>
                }
                meta={data.rates.cb_diffusion.label}
              >
                <div className="overflow-x-auto p-3">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-line text-2xs text-faint">
                      <tr>
                        <th className="py-1.5 pr-3">中央银行</th>
                        <th className="py-1.5 pr-3 text-right">最新政策利率</th>
                        <th className="py-1.5 pr-3 text-right">近 6M 变动</th>
                        <th className="py-1.5 pr-3">政策周期</th>
                        <th className="py-1.5 pr-3 text-right">对应 CPI 同比</th>
                        <th className="py-1.5 pr-3 text-right">实际政策利率</th>
                        <th className="py-1.5 text-right">统计期</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line/60">
                      {data.rates.central_banks.map((cb) => (
                        <tr key={cb.series_id} className="hover:bg-raised/40">
                          <td className="py-1.5 pr-3 font-medium text-fg-strong">{cb.name}</td>
                          <td className="num py-1.5 pr-3 text-right font-semibold text-fg-strong">
                            {cb.rate_pct.toFixed(2)}%
                          </td>
                          <td
                            className={`num py-1.5 pr-3 text-right ${
                              cb.chg_6m_bp < 0 ? "text-up" : cb.chg_6m_bp > 0 ? "text-down" : "text-muted"
                            }`}
                          >
                            {fmtSigned(cb.chg_6m_bp, "bp", 0)}
                          </td>
                          <td className="py-1.5 pr-3 text-2xs text-muted">{cb.stance}</td>
                          <td className="num py-1.5 pr-3 text-right text-muted">
                            {fmtVal(cb.cpi_yoy, "%", 1)}
                          </td>
                          <td className="num py-1.5 pr-3 text-right text-fg">
                            {fmtSigned(cb.real_policy_rate, "%", 2)}
                          </td>
                          <td className="num py-1.5 text-right text-2xs text-faint">{cb.obs_date}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 4: 桥水四象限、OECD CLI、IMF WEO 与衰退/债务雷达                   */}
          {/* ================================================================= */}
          {activeTab === "cycle" && (
            <div className="space-y-4">
              {/* 桥水增长-通胀动态轨迹 + 衰退信用雷达 */}
              <div className="grid grid-cols-1 gap-4 @[1200px]/main:grid-cols-12">
                <Panel
                  className="@[1200px]/main:col-span-6"
                  title="桥水增长-通胀四象限动态周期时钟（近 12 个月轨迹）"
                  meta={data.cycle_risk.quadrant.label}
                >
                  <div className="space-y-2 p-3">
                    <div ref={quadrantChartRef} className="h-[280px] w-full" />
                    <div className="grid grid-cols-2 gap-2 text-2xs">
                      <div className="rounded-sm border border-line bg-canvas p-2">
                        <div className="font-semibold text-fg-strong">增长轴可审计因子</div>
                        <div className="mt-1 space-y-0.5 text-muted">
                          {data.cycle_risk.quadrant.growth_signals.map((s) => (
                            <div key={s.name} className="flex justify-between">
                              <span>{s.name}</span>
                              <span className="num">
                                {s.value} ({fmtSigned(s.score, "", 0)})
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                      <div className="rounded-sm border border-line bg-canvas p-2">
                        <div className="font-semibold text-fg-strong">通胀轴可审计因子</div>
                        <div className="mt-1 space-y-0.5 text-muted">
                          {data.cycle_risk.quadrant.inflation_signals.map((s) => (
                            <div key={s.name} className="flex justify-between">
                              <span>{s.name}</span>
                              <span className="num">
                                {s.value} ({fmtSigned(s.score, "", 0)})
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  </div>
                </Panel>

                <Panel
                  className="@[1200px]/main:col-span-6"
                  title="华尔街衰退预警、信用利差与财政债务雷达"
                  meta={data.cycle_risk.risk_regime_label}
                >
                  <div className="space-y-3 p-3">
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                      {[
                        { label: "CBOE VIX 恐慌指数", val: fmtVal(data.cycle_risk.recession_credit_radar.vix, "", 2), sub: "CBOE 官方日频直连" },
                        { label: "高收益债 HY OAS", val: fmtVal(data.cycle_risk.recession_credit_radar.hy_oas_pct, "%"), sub: `5日 ${fmtSigned(data.cycle_risk.recession_credit_radar.hy_oas_5d_chg_bp, "bp", 0)}` },
                        { label: "萨姆衰退规则", val: fmtVal(data.cycle_risk.recession_credit_radar.sahm_rule, "pp"), sub: "红线 >= 0.50pp" },
                        { label: "SLOOS 贷款收紧", val: fmtVal(data.cycle_risk.recession_credit_radar.sloos_ci_tightening, "%", 1), sub: "领先盈利 2-4 季度" },
                        { label: "芝加哥 NFCI / 圣路易斯 FSI", val: `${fmtVal(data.cycle_risk.recession_credit_radar.nfci)} / ${fmtVal(data.cycle_risk.recession_credit_radar.stlfsi)}`, sub: "<0 宽松 · >0 收紧" },
                        { label: "美国联邦债务 / 付息率", val: `${fmtVal(data.cycle_risk.recession_credit_radar.us_debt_trillions, "T$")} / ${fmtVal(data.cycle_risk.recession_credit_radar.us_debt_avg_rate_pct, "%")}`, sub: "财政主导压力" },
                        { label: "中国 GDP / 制造业 PMI", val: `${fmtVal(data.cycle_risk.recession_credit_radar.cn_gdp_yoy, "%", 1)} / ${fmtVal(data.cycle_risk.recession_credit_radar.cn_pmi_mfg, "", 1)}`, sub: `CPI ${fmtVal(data.cycle_risk.recession_credit_radar.cn_cpi_yoy, "%", 1)} · PPI ${fmtVal(data.cycle_risk.recession_credit_radar.cn_ppi_yoy, "%", 1)}` },
                        { label: "美国 CPI / 核心 PCE", val: `${fmtVal(data.cycle_risk.recession_credit_radar.us_cpi_yoy, "%", 1)} / ${fmtVal(data.cycle_risk.recession_credit_radar.us_core_pce_yoy, "%", 1)}`, sub: `失业率 ${fmtVal(data.cycle_risk.recession_credit_radar.us_unrate, "%", 1)}` },
                        { label: "德国 IFO / 日本 CPI", val: `${fmtVal(data.cycle_risk.recession_credit_radar.de_ifo, "", 1)} / ${fmtVal(data.cycle_risk.recession_credit_radar.jp_cpi_yoy, "%", 1)}`, sub: "欧日实体风向" },
                      ].map((item, idx) => (
                        <div key={idx} className="rounded-sm border border-line bg-canvas p-2.5">
                          <div className="text-2xs text-faint">{item.label}</div>
                          <div className="num mt-0.5 text-sm font-semibold text-fg-strong">{item.val}</div>
                          <div className="mt-0.5 text-2xs text-muted">{item.sub}</div>
                        </div>
                      ))}
                    </div>

                    <div className="rounded-sm border border-warn/30 bg-canvas p-2.5 text-xs">
                      <div className="font-semibold text-fg-strong">
                        美元微笑定位：{data.cycle_risk.dollar_smile.label}
                      </div>
                      <div className="mt-1 text-2xs text-muted">{data.cycle_risk.dollar_smile.description}</div>
                    </div>
                  </div>
                </Panel>
              </div>

              <OecdImfBisPanel
                oecd={data.cycle_risk.oecd_cli}
                imf={data.cycle_risk.imf_weo}
                bisDebt={data.cycle_risk.bis_debt_radar}
              />

              <MacroAnaloguesCard />
            </div>
          )}

          {/* ================================================================= */}
          {/* Tab 5: 华尔街资金流、Open-RAI、日元套息与 CFTC COT 聪明钱             */}
          {/* ================================================================= */}
          {activeTab === "flows" && (
            <GlobalMacroFlowsTab openRai={data.cycle_risk.open_rai} flows={data.flows_positioning} />
          )}

          {/* ================================================================= */}
          {/* Tab 4: 独立华尔街全球宏观 AI 投委会 + 全球重磅财经日历                 */}
          {/* ================================================================= */}
          </>);
}
