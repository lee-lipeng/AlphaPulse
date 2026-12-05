/**
 * 月度交易盈亏日历热力图与个人纪律体检卡（ReviewCalendarCard · v4.0）：
 * - 以月历矩阵直观呈现每日已实现盈亏、成交笔数、复盘手记与错题标记；
 * - 点击任意有记录日期即刻时空穿梭回放当日复盘快照；右侧自动提炼 3 条量化行为诊断。
 */

import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CalendarDays, ChevronLeft, ChevronRight, FileText, ShieldCheck } from "lucide-react";
import { api } from "../../lib/api";
import { formatAmount, trendClass } from "../../lib/format";

const WEEKDAY_LABELS = ["一", "二", "三", "四", "五", "六", "日"];

interface Props {
  selectedDate: string;
  onSelectDate: (tradeDate: string) => void;
}

export function ReviewCalendarCard({ selectedDate, onSelectDate }: Props) {
  const now = new Date();
  const [cursor, setCursor] = useState<{ year: number; month: number }>({
    year: now.getFullYear(),
    month: now.getMonth() + 1,
  });

  const query = useQuery({
    queryKey: ["review-calendar", cursor.year, cursor.month],
    queryFn: ({ signal }) => api.getReviewCalendar(cursor.year, cursor.month, { signal }),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });

  const stepMonth = (delta: number) => {
    setCursor((prev) => {
      let m = prev.month + delta;
      let y = prev.year;
      if (m < 1) {
        m = 12;
        y -= 1;
      } else if (m > 12) {
        m = 1;
        y += 1;
      }
      return { year: y, month: m };
    });
  };

  const data = query.data;
  const leadingBlanks = data ? data.first_weekday : 0;

  return (
    <section className="panel overflow-hidden">
      <div className="panel-head">
        <div className="flex items-center gap-2">
          <CalendarDays className="h-4 w-4 text-accent" />
          <span className="panel-title">每月盈亏日历</span>
          {data && (
            <span className={`num text-xs font-semibold ${trendClass(data.summary.month_pnl_yuan)}`}>
              本月 {data.summary.month_pnl_yuan >= 0 ? "+" : ""}
              {formatAmount(data.summary.month_pnl_yuan)}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {data && (
            <span className="num hidden text-xs text-faint sm:inline">
              红 {data.summary.win_days} 天 · 绿 {data.summary.loss_days} 天 · {data.summary.total_trades} 笔成交
            </span>
          )}
          <button
            type="button"
            onClick={() => stepMonth(-1)}
            aria-label="上一个月"
            className="btn btn-sm btn-icon"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="num min-w-[78px] text-center text-xs font-medium text-fg-strong">
            {cursor.year}-{String(cursor.month).padStart(2, "0")}
          </span>
          <button
            type="button"
            onClick={() => stepMonth(1)}
            aria-label="下一个月"
            className="btn btn-sm btn-icon"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-12">
        {/* 左侧 7 列：月历热力格子 */}
        <div className="lg:col-span-7">
          <div className="mb-1.5 grid grid-cols-7 gap-1 text-center text-2xs text-faint">
            {WEEKDAY_LABELS.map((w) => (
              <div key={w}>周{w}</div>
            ))}
          </div>
          <div
            className={`grid min-h-[308px] content-start grid-cols-7 gap-1 transition-opacity duration-150 ${
              query.isPlaceholderData ? "opacity-65" : ""
            }`}
          >
            {Array.from({ length: leadingBlanks }).map((_, i) => (
              <div key={`blank-${i}`} className="h-12 rounded-[var(--radius-xs)] bg-canvas/40" />
            ))}
            {(data?.days || []).map((cell) => {
              const isSelected = cell.date === selectedDate;
              const isWeekend = cell.weekday >= 5;
              const toneCls =
                cell.status === "win"
                  ? "border-up/40 bg-up-soft text-up"
                  : cell.status === "loss"
                    ? "border-down/40 bg-down-soft text-down"
                    : cell.status === "note_only" || cell.status === "flat"
                      ? "border-accent/35 bg-accent-deep/45 text-fg"
                      : isWeekend
                        ? "border-line/50 bg-canvas/40 text-disabled"
                        : "border-line bg-surface/60 text-muted";
              return (
                <button
                  key={cell.date}
                  type="button"
                  onClick={() => onSelectDate(cell.date)}
                  title={`${cell.date} | 盈亏 ${cell.realized_pnl_yuan >= 0 ? "+" : ""}${cell.realized_pnl_yuan.toFixed(0)}元 | ${cell.trade_count}笔成交${cell.has_snapshot ? " · 已归档复盘" : ""}`}
                  className={`relative flex h-12 flex-col justify-between rounded-[var(--radius-xs)] border p-1.5 text-left transition-colors hover:border-accent ${toneCls} ${
                    isSelected ? "ring-1.5 ring-accent" : ""
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="num text-2xs font-medium">{cell.day}</span>
                    <span className="flex items-center gap-0.5">
                      {cell.has_note && (
                        <FileText className="h-2.5 w-2.5 text-accent" aria-label="含复盘笔记" />
                      )}
                      {cell.mistake_count > 0 && (
                        <span className="h-1.5 w-1.5 rounded-full bg-warn" title={`${cell.mistake_count} 条错题`} />
                      )}
                    </span>
                  </div>
                  <div className="num truncate text-[10px] font-semibold">
                    {cell.realized_pnl_yuan !== 0
                      ? `${cell.realized_pnl_yuan > 0 ? "+" : ""}${Math.round(cell.realized_pnl_yuan)}`
                      : cell.trade_count > 0
                        ? `${cell.trade_count}笔`
                        : cell.has_snapshot
                          ? "已复盘"
                          : ""}
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* 右侧 5 列：个人纪律体检 3 条核心量化洞察 */}
        <div className="flex flex-col justify-between gap-2.5 lg:col-span-5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-fg-strong">
            <ShieldCheck className="h-4 w-4 text-accent" />
            <span>交易习惯小结</span>
          </div>
          <div className="flex-1 space-y-2">
            {(data?.insights || []).map((ins, idx) => {
              const borderVar =
                ins.level === "ok"
                  ? "border-ok/35 bg-ok/5"
                  : ins.level === "danger"
                    ? "border-danger/35 bg-danger/5"
                    : ins.level === "warn"
                      ? "border-warn/35 bg-warn/5"
                      : "border-line bg-surface";
              return (
                <div
                  key={idx}
                  className={`rounded-[var(--radius-sm)] border p-2.5 ${borderVar}`}
                >
                  <div className="text-xs font-semibold text-fg-strong">{ins.title}</div>
                  <p className="mt-1 text-xs leading-relaxed text-muted">{ins.detail}</p>
                </div>
              );
            })}
          </div>
          <div className="text-2xs text-faint">
            提示：点击日历任意日期，即可切换查看当天的盘面记录与复盘笔记。
          </div>
        </div>
      </div>
    </section>
  );
}
