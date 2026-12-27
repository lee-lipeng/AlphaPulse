/**
 * 盘前作战计划 → 盘中实时触发判定（battlePlanEval）：
 * - 在 TopBar / WatchlistMiniRail / MultiMonitorPage 中统一复用同一套实时判定规则；
 * - 实时比对标的现价与计划买点 / 证伪止损 / 目标位，输出「计划就绪 / 计划作废 / 触达目标」强语义状态。
 */

import type { DailyBattlePlanItem } from "../types/market";

export type PlanLiveTriggerCode = "ready" | "invalidated" | "target_hit";

export interface PlanLiveTrigger {
  code: PlanLiveTriggerCode;
  label: string;
  tone: "accent" | "danger" | "up";
  detail: string;
}

const CLOSED_STATUSES = new Set(["abandoned", "stopped", "auction_fail"]);

export function evaluatePlanLiveState(
  plan: DailyBattlePlanItem,
  livePrice?: number | null
): PlanLiveTrigger | null {
  if (CLOSED_STATUSES.has(plan.status)) return null;
  const px = livePrice != null && livePrice > 0 ? livePrice : plan.live_price ?? 0;

  if (px > 0 && plan.stop_loss != null && plan.stop_loss > 0 && px <= plan.stop_loss) {
    return {
      code: "invalidated",
      label: "计划作废",
      tone: "danger",
      detail: `现价 ¥${px.toFixed(2)} 已跌破计划证伪止损 ¥${plan.stop_loss.toFixed(2)}`,
    };
  }

  if (px > 0 && plan.target_price != null && plan.target_price > 0 && px >= plan.target_price) {
    return {
      code: "target_hit",
      label: "触达目标",
      tone: "up",
      detail: `现价 ¥${px.toFixed(2)} 已触及计划目标位 ¥${plan.target_price.toFixed(2)}`,
    };
  }

  if (
    plan.status === "triggered" ||
    (px > 0 &&
      plan.entry_price != null &&
      plan.entry_price > 0 &&
      Math.abs(px - plan.entry_price) / plan.entry_price <= 0.012)
  ) {
    return {
      code: "ready",
      label: "计划就绪",
      tone: "accent",
      detail:
        plan.entry_price != null
          ? `现价 ¥${px.toFixed(2)} 进入计划买点 ¥${plan.entry_price.toFixed(2)} (±1.2%) 触发区`
          : `已标记触及计划买点：${plan.entry_trigger || plan.role}`,
    };
  }

  return null;
}
