import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { PortfolioAnalyticsPanel } from "../components/widgets/PortfolioAnalyticsPanel";
import {
  Button,
  ConfirmPopover,
  Input,
  NumberInput,
  QuickSymActions,
  SecuritySearchInput,
  Select,
  interactiveRowProps,
} from "../components/ui/primitives";
import { formatPct, trendClass } from "../lib/format";
import { MISTAKE_TAGS, ENTRY_PATTERNS } from "./DailyReviewPage.state";
import type { useDailyReviewPageState } from "./DailyReviewPage.state";
import { renderAuctionCandidates } from "./DailyReviewPage.AuctionCandidates";

export function renderAuctionWatch(state: NonNullable<ReturnType<typeof useDailyReviewPageState>>) {
  const {
    navigate, jSymbol, setJSymbol, jDirection, setJDirection, jPattern, setJPattern, jTag,
    setJTag, jPnl, setJPnl, jReflection, setJReflection, jPlan, setJPlan, editingJournalId,
    setEditingJournalId, editDraft, setEditDraft, data, canEdit, handleAddJournal,
    handleSaveEditJournal, handlePrefillFromExecutions, handleDeleteJournal,
  } = state;
  return (<>

        {renderAuctionCandidates(state)}

        {/* 底部：个人交易日志与错题本盈亏归因 */}
        <section id="review-step-journal" className="panel min-w-0 scroll-mt-2 overflow-hidden">
          <div className="panel-head flex-wrap gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="panel-title">个人交易日志与错题本归因</span>
              <Button
                size="sm"
                disabled={!canEdit}
                onClick={() => void handlePrefillFromExecutions()}
                title="从当日模拟交割流水中自动抽取一笔填充日志草稿"
              >
                从今日交割单导入草稿
              </Button>
            </div>
            <div className="num flex flex-wrap items-center gap-3 text-xs text-muted">
              <span>当日 {data?.journals.length ?? 0} 条</span>
              {data?.journal_attribution && data.journal_attribution.closed_trades > 0 && (
                <>
                  <span className="text-line-strong">·</span>
                  <span>
                    历史实盘归因 ({data.journal_attribution.closed_trades}笔)：总胜率{" "}
                    <strong className="text-accent">{data.journal_attribution.win_rate}%</strong> ·
                    均盈亏{" "}
                    <strong className={trendClass(data.journal_attribution.avg_pnl_pct)}>
                      {formatPct(data.journal_attribution.avg_pnl_pct)}
                    </strong>
                  </span>
                  {data.journal_attribution.by_tag.slice(0, 3).map((t) => (
                    <span key={t.tag} className="tag">
                      {t.tag}: {formatPct(t.cum_pnl_pct)} ({t.count}笔)
                    </span>
                  ))}
                </>
              )}
            </div>
          </div>

          <form
            onSubmit={(e) => void handleAddJournal(e)}
            className="grid grid-cols-1 gap-2.5 border-b border-line p-3.5 sm:grid-cols-2 lg:grid-cols-7"
          >
            <SecuritySearchInput
              controlSize="md"
              value={jSymbol}
              onChange={(nextSym) => setJSymbol(nextSym)}
              placeholder="代码 / 名称 / 拼音"
              ariaLabel="日志证券代码"
            />
            <Select
              aria-label="交易方向"
              value={jDirection}
              onChange={(e) => setJDirection(e.target.value as "buy" | "sell" | "observe")}
            >
              <option value="buy">买入开仓</option>
              <option value="sell">卖出平仓</option>
              <option value="observe">空仓观察</option>
            </Select>
            <Select
              aria-label="买点模式"
              value={jPattern}
              onChange={(e) => setJPattern(e.target.value)}
            >
              {ENTRY_PATTERNS.map((pt) => (
                <option key={pt} value={pt}>
                  模式：{pt}
                </option>
              ))}
            </Select>
            <Select
              aria-label="纪律或错题标签"
              value={jTag}
              onChange={(e) => setJTag(e.target.value)}
            >
              {MISTAKE_TAGS.map((t) => (
                <option key={t} value={t}>
                  标签：{t}
                </option>
              ))}
            </Select>
            <NumberInput
              step={0.5}
              value={jPnl}
              onChange={setJPnl}
              placeholder="盈亏%，如 4.5 或 -2.1"
              aria-label="盈亏百分比"
            />
            <Input
              value={jReflection}
              onChange={(e) => setJReflection(e.target.value)}
              placeholder="交易复盘反思 / 核心归因"
              aria-label="交易复盘反思"
              className="sm:col-span-2"
            />
            <div className="flex items-center justify-between gap-2 sm:col-span-2 lg:col-span-7">
              <Input
                value={jPlan}
                onChange={(e) => setJPlan(e.target.value)}
                placeholder="次日执行纪律（如：竞价不及预期无条件止损）"
                aria-label="次日执行纪律"
                className="flex-1"
              />
              <Button type="submit" variant="primary" disabled={!canEdit} className="shrink-0">
                <Plus className="h-3.5 w-3.5" />
                记入日志
              </Button>
            </div>
          </form>

          <div className="overflow-x-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>标的</th>
                  <th>方向 / 模式</th>
                  <th>纪律 / 错题标签</th>
                  <th className="text-right">盈亏%</th>
                  <th>复盘反思</th>
                  <th>次日计划</th>
                  <th className="w-20 text-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {(data?.journals || []).length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-6 text-center text-faint">
                      今日暂无交易日志记录
                    </td>
                  </tr>
                ) : (
                  (data?.journals || []).map((j) => {
                    const isEditing = editingJournalId === j.id && editDraft;
                    return (
                      <tr
                        key={j.id}
                        {...(!isEditing
                          ? interactiveRowProps(() =>
                              navigate(`/technical/${encodeURIComponent(j.symbol)}`)
                            )
                          : {})}
                        className={`group ${isEditing ? "bg-raised/60" : "cursor-pointer"}`}
                      >
                        <td className="whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-fg-strong">{j.name}</span>
                            <span className="num text-xs text-faint">{j.symbol}</span>
                            {j.market_stage && (
                              <span className="tag text-2xs">{j.market_stage}</span>
                            )}
                            <QuickSymActions symbol={j.symbol} name={j.name} />
                          </div>
                        </td>
                        <td className="whitespace-nowrap" onClick={(e) => isEditing && e.stopPropagation()}>
                          {isEditing ? (
                            <div className="flex items-center gap-1">
                              <Select
                                value={editDraft.direction}
                                onChange={(e) =>
                                  setEditDraft({
                                    ...editDraft,
                                    direction: e.target.value as "buy" | "sell" | "observe",
                                  })
                                }
                                className="input input-sm w-16 text-2xs"
                              >
                                <option value="buy">买入</option>
                                <option value="sell">卖出</option>
                                <option value="observe">观察</option>
                              </Select>
                              <Select
                                value={editDraft.entry_pattern}
                                onChange={(e) =>
                                  setEditDraft({ ...editDraft, entry_pattern: e.target.value })
                                }
                                className="input input-sm w-20 text-2xs"
                              >
                                {ENTRY_PATTERNS.map((pt) => (
                                  <option key={pt} value={pt}>
                                    {pt}
                                  </option>
                                ))}
                              </Select>
                            </div>
                          ) : (
                            <div className="flex items-center gap-1">
                              <span
                                className={
                                  j.direction === "buy"
                                    ? "up"
                                    : j.direction === "sell"
                                      ? "down"
                                      : "text-muted"
                                }
                              >
                                {j.direction === "buy"
                                  ? "买入"
                                  : j.direction === "sell"
                                    ? "卖出"
                                    : "观察"}
                              </span>
                              {j.entry_pattern && (
                                <span className="tag text-2xs text-accent">
                                  {j.entry_pattern}
                                </span>
                              )}
                            </div>
                          )}
                        </td>
                        <td className="whitespace-nowrap" onClick={(e) => isEditing && e.stopPropagation()}>
                          {isEditing ? (
                            <Select
                              value={editDraft.mistake_tag}
                              onChange={(e) =>
                                setEditDraft({ ...editDraft, mistake_tag: e.target.value })
                              }
                              className="input input-sm w-24 text-2xs"
                            >
                              {MISTAKE_TAGS.map((t) => (
                                <option key={t} value={t}>
                                  {t}
                                </option>
                              ))}
                            </Select>
                          ) : (
                            <span className="tag">{j.mistake_tag}</span>
                          )}
                        </td>
                        <td
                          className={`num text-right font-medium ${trendClass(j.pnl_pct)}`}
                          onClick={(e) => isEditing && e.stopPropagation()}
                        >
                          {isEditing ? (
                            <input
                              type="number"
                              step="0.5"
                              value={editDraft.pnl_pct}
                              onChange={(e) =>
                                setEditDraft({ ...editDraft, pnl_pct: e.target.value })
                              }
                              className="input input-sm num w-16 text-right text-2xs"
                            />
                          ) : j.pnl_pct !== null && j.pnl_pct !== undefined ? (
                            formatPct(j.pnl_pct)
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="text-fg" onClick={(e) => isEditing && e.stopPropagation()}>
                          {isEditing ? (
                            <input
                              type="text"
                              value={editDraft.reflection}
                              onChange={(e) =>
                                setEditDraft({ ...editDraft, reflection: e.target.value })
                              }
                              className="input input-sm w-full text-2xs"
                            />
                          ) : (
                            j.reflection || "—"
                          )}
                        </td>
                        <td className="text-muted" onClick={(e) => isEditing && e.stopPropagation()}>
                          {isEditing ? (
                            <input
                              type="text"
                              value={editDraft.next_plan}
                              onChange={(e) =>
                                setEditDraft({ ...editDraft, next_plan: e.target.value })
                              }
                              className="input input-sm w-full text-2xs"
                            />
                          ) : (
                            j.next_plan || "—"
                          )}
                        </td>
                        <td className="whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                          {isEditing ? (
                            <div className="inline-flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => void handleSaveEditJournal(j.id)}
                                className="rounded p-1 text-ok hover:bg-canvas"
                                title="保存修改"
                              >
                                <Check className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingJournalId(null);
                                  setEditDraft(null);
                                }}
                                className="rounded p-1 text-faint hover:text-fg-strong"
                                title="取消编辑"
                              >
                                <X className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          ) : (
                            <div className="inline-flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingJournalId(j.id);
                                  setEditDraft({
                                    direction: j.direction,
                                    entry_pattern: j.entry_pattern || "打板",
                                    mistake_tag: j.mistake_tag || "严守纪律",
                                    pnl_pct: j.pnl_pct != null ? String(j.pnl_pct) : "",
                                    reflection: j.reflection || "",
                                    next_plan: j.next_plan || "",
                                  });
                                }}
                                aria-label={`编辑 ${j.name} 日志`}
                                className="p-1 text-faint hover:text-accent"
                                title="行内编辑日志"
                              >
                                <Pencil className="h-3.5 w-3.5" />
                              </button>
                              <ConfirmPopover
                                title={`删除 ${j.name} 的交易日志？`}
                                description="删除后该笔错题归因统计将同步重算。"
                                onConfirm={() => handleDeleteJournal(j.id)}
                              >
                                {(triggerProps) => (
                                  <button
                                    type="button"
                                    {...triggerProps}
                                    aria-label={`删除 ${j.name} 日志`}
                                    className="p-1 text-faint hover:text-danger"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                )}
                              </ConfirmPopover>
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* V4 模拟买卖流水账本、账户净值曲线 vs 沪深300 与 MAE/MFE 行为诊断 */}
        <PortfolioAnalyticsPanel />
      </>);
}
