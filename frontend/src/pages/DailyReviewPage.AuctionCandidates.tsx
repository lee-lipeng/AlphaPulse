import { ClipboardPlus, Play, Save, Square } from "lucide-react";
import { IntradaySparkline } from "../components/charts/IntradaySparkline";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import { Button, Kbd, Panel, QuickSymActions, Select, interactiveRowProps } from "../components/ui/primitives";
import { formatPct, formatPrice, trendClass } from "../lib/format";
import type { useDailyReviewPageState } from "./DailyReviewPage.state";

export function renderAuctionCandidates(state: NonNullable<ReturnType<typeof useDailyReviewPageState>>) {
  const {
    navigate, note, setNote, savingNote, savedAt, aiText, streaming, tier, setTier, data,
    canEdit, reviewPoolCurves, reviewCurvesLoading, stopAI, isDirty, handleSaveNote,
    handleStartAI, handleAddWatchToPlan,
  } = state;
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="min-w-0 space-y-4 xl:col-span-7">
        <Panel title="次日竞价锚定观察池" meta="空间高标 + 容量主力核心（含当日分时走势）">
          <div className="overflow-x-auto">
            <table className="dt">
              <thead>
                <tr>
                  <th>标的 / 题材</th>
                  <th>当日分时</th>
                  <th>梯队角色</th>
                  <th className="text-right">今日表现</th>
                  <th>次日竞价锚定纪律</th>
                  <th className="sticky right-0 z-10 w-12 border-l border-line bg-panel text-right">
                    计划
                  </th>
                </tr>
              </thead>
              <tbody>
                {(data?.next_day_watch_pool || []).map((w) => {
                  const wCurve = reviewPoolCurves[w.symbol];
                  return (
                    <tr
                      key={w.symbol}
                      {...interactiveRowProps(() =>
                        navigate(`/technical/${encodeURIComponent(w.symbol)}`)
                      )}
                      className="group cursor-pointer"
                    >
                      <td className="whitespace-nowrap">
                        <div className="relative flex items-center gap-1.5">
                          <div>
                            <div className="flex items-center gap-1.5">
                              <span className="font-medium text-fg-strong">{w.name}</span>
                              <span className="num text-2xs text-faint">{w.symbol}</span>
                            </div>
                            <div className="text-2xs text-muted">{w.theme}</div>
                          </div>
                          <QuickSymActions symbol={w.symbol} overlay />
                        </div>
                      </td>
                      <td className="py-1" onClick={(e) => e.stopPropagation()}>
                        <IntradaySparkline
                          points={wCurve?.points}
                          events={wCurve?.events}
                          pctChg={w.pct_chg}
                          width={68}
                          height={24}
                          loading={reviewCurvesLoading && !wCurve}
                        />
                      </td>
                      <td className="whitespace-nowrap">
                        <span className="tag text-accent">{w.role}</span>
                      </td>
                      <td
                        className={`num whitespace-nowrap text-right font-medium ${trendClass(
                          w.pct_chg
                        )}`}
                      >
                        {formatPrice(w.price)} ({formatPct(w.pct_chg)})
                      </td>
                      <td
                        className="max-w-[200px] py-1.5 text-xs leading-snug text-muted whitespace-normal break-words"
                        title={w.anchor_rule}
                      >
                        <div className="line-clamp-3">{w.anchor_rule}</div>
                      </td>
                      <td
                        className="sticky right-0 z-10 border-l border-line bg-panel text-right group-hover:bg-raised"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          onClick={() => void handleAddWatchToPlan(w)}
                          className="inline-flex items-center justify-center rounded border border-line p-1 text-muted hover:border-accent hover:text-accent"
                          title="一键写入明日作战计划单"
                        >
                          <ClipboardPlus className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Panel>

        {/* OPT-25：上一交易日观察池在当日的实盘兑现追踪闭环 */}
        {data?.prev_watch_pool_realization &&
          data.prev_watch_pool_realization.items.length > 0 && (
            <Panel
              title={`昨日观察池实盘兑现追踪 (${data.prev_watch_pool_realization.source_trade_date})`}
              meta={`达标 ${data.prev_watch_pool_realization.matched_count}/${data.prev_watch_pool_realization.total_count} · 胜率 ${data.prev_watch_pool_realization.win_rate_pct.toFixed(0)}% · 均开 ${formatPct(data.prev_watch_pool_realization.avg_open_pct)} · 现均 ${formatPct(data.prev_watch_pool_realization.avg_current_pct)}`}
            >
              <div className="overflow-x-auto">
                <table className="dt">
                  <thead>
                    <tr>
                      <th>标的 / 角色</th>
                      <th>当日分时</th>
                      <th className="text-right">今开%</th>
                      <th className="text-right">最高%</th>
                      <th className="text-right">现涨%</th>
                      <th>锚定核验</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.prev_watch_pool_realization.items.map((rw) => {
                      const rwCurve = reviewPoolCurves[rw.symbol];
                      // 锚定核验反映竞价与承接强弱，跟随用户涨跌色配置（--color-up / --color-down）
                      const tagColor =
                        rw.rule_matched === true
                          ? "var(--color-up)"
                          : rw.rule_matched === false
                            ? "var(--color-down)"
                            : "var(--color-muted)";
                      return (
                        <tr
                          key={rw.symbol}
                          {...interactiveRowProps(() =>
                            navigate(`/technical/${encodeURIComponent(rw.symbol)}`)
                          )}
                          className="cursor-pointer"
                        >
                          <td className="whitespace-nowrap">
                            <span className="font-medium text-fg-strong">{rw.name}</span>
                            <span className="num ml-1.5 text-2xs text-faint">{rw.symbol}</span>
                            <span className="ml-1.5 text-2xs text-muted">{rw.role}</span>
                          </td>
                          <td className="py-1" onClick={(e) => e.stopPropagation()}>
                            <IntradaySparkline
                              points={rwCurve?.points}
                              events={rwCurve?.events}
                              pctChg={rw.current_pct}
                              width={84}
                              height={26}
                              loading={reviewCurvesLoading && !rwCurve}
                            />
                          </td>
                          <td className={`num text-right ${trendClass(rw.open_pct)}`}>
                            {formatPct(rw.open_pct)}
                          </td>
                          <td className={`num text-right ${trendClass(rw.high_pct)}`}>
                            {formatPct(rw.high_pct)}
                          </td>
                          <td
                            className={`num text-right font-medium ${trendClass(
                              rw.current_pct
                            )}`}
                          >
                            {formatPct(rw.current_pct)}
                          </td>
                          <td className="whitespace-nowrap">
                            <span
                              className="tag text-2xs"
                              style={{ borderColor: tagColor, color: tagColor }}
                            >
                              {rw.verdict_tag}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}

        <Panel
          title="个人复盘手记"
          meta={
            isDirty ? (
              <span className="text-warn">有未保存修改 · 按 Ctrl+S 保存</span>
            ) : savedAt ? (
              `已保存于 ${savedAt}`
            ) : (
              <span className="inline-flex items-center gap-1">
                支持 <Kbd>Ctrl+S</Kbd> 快捷保存
              </span>
            )
          }
          actions={
            <Button
              size="sm"
              variant="primary"
              loading={savingNote}
              disabled={!canEdit}
              onClick={() => void handleSaveNote()}
            >
              {!savingNote && <Save className="h-3 w-3" />}
              保存笔记
            </Button>
          }
          bodyClassName="p-3"
        >
          <textarea
            rows={5}
            aria-label="个人复盘手记"
            disabled={!canEdit || savingNote}
            value={canEdit ? note : ""}
            onChange={(e) => setNote(e.target.value)}
            placeholder="记录今日主线演变、情绪拐点判断、次日开仓条件与风控底线（按 Ctrl+S 随时保存）…"
            className="input"
          />
        </Panel>
      </div>

      {/* 右侧：AI 每日深度复盘生成 */}
      <Panel
        fill
        className="min-h-[420px] xl:col-span-5 xl:max-h-[520px]"
        title="AI 深度复盘综述"
        actions={
          <div className="flex items-center gap-2">
            <Select
              aria-label="复盘模型档位"
              controlSize="sm"
              value={tier}
              onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
              className="w-auto"
            >
              <option value="default">主力模型</option>
              <option value="fast">快速模型</option>
              <option value="reasoning">推理模型</option>
            </Select>
            {streaming ? (
              <Button
                size="sm"
                onClick={stopAI}
              >
                <Square className="h-3 w-3 text-danger" />
                停止
              </Button>
            ) : (
              <Button size="sm" variant="primary" disabled={!canEdit} onClick={() => void handleStartAI()}>
                <Play className="h-3 w-3" />
                生成复盘
              </Button>
            )}
          </div>
        }
        bodyClassName="p-3.5 text-base leading-[1.7] text-fg"
      >
        {canEdit && aiText ? (
          <div>
            <MarkdownLite text={aiText} />
            {streaming && <span className="caret" />}
          </div>
        ) : (
          <div className="flex h-full min-h-[260px] items-center justify-center px-4 text-center text-sm text-faint">
            点击「生成复盘」，基于当日真实指数、量能、0–100 情绪周期、连板梯队与主线板块自动撰写复盘报告并落库保存。
          </div>
        )}
      </Panel>
    </div>
  );
}
