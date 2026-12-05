/**
 * 按交易时段自适应的页面自动轮询策略：
 * - 集合竞价 3s 极速刷竞价榜，盘中连续交易按模块热度分级（15s / 30s / 60s），休市自动停轮询节省后端与数据源配额；
 * - 支持用户在任意页面页头手动覆盖刷新频率或一键关闭，偏好按页面持久化。
 */

import { useMarketSocketStore } from "../stores/marketSocket";
import { useSettings, type RefreshOverride } from "../stores/settings";

export type RefreshPageKey =
  | "overview"
  | "intraday"
  | "auction"
  | "anomaly"
  | "sentiment"
  | "news"
  | "trend"
  | "national"
  | "options"
  | "technical"
  | "review";

const AUCTION_SESSIONS = new Set(["auction_cancel", "auction_locked", "auction_match"]);
const LIVE_CONTINUOUS_SESSIONS = new Set(["morning", "afternoon", "closing_auction"]);

export function computeDefaultInterval(page: RefreshPageKey, session: string): number | false {
  const inAuction = AUCTION_SESSIONS.has(session);
  const inContinuous = LIVE_CONTINUOUS_SESSIONS.has(session);
  const inLunch = session === "lunch_break";

  switch (page) {
    case "intraday":
      if (inAuction) return 5_000;
      if (inContinuous) return 15_000;
      return false;
    case "auction":
      if (inAuction) return 2_500;
      if (inContinuous) return 30_000;
      return false;
    case "anomaly":
      if (inContinuous) return 8_000;
      return false;
    case "sentiment":
    case "overview":
      if (inAuction || inContinuous) return 12_000;
      return false;
    case "news":
      if (inAuction || inContinuous) return 25_000;
      if (inLunch) return 60_000;
      return 120_000;
    case "trend":
    case "national":
    case "options":
      if (inContinuous) return 30_000;
      return false;
    case "technical":
      if (inAuction || inContinuous) return 15_000;
      return false;
    case "review":
    default:
      return false;
  }
}

export function useRefreshPolicy(page: RefreshPageKey, explicitSession?: string) {
  const wsSession = useMarketSocketStore((s) => s.session);
  const autoRefresh = useSettings((s) => s.autoRefresh);
  const override = useSettings((s) => s.refreshOverrides[page]);
  const setRefreshOverride = useSettings((s) => s.setRefreshOverride);

  const session = explicitSession || wsSession || "closed";
  const policyMs = computeDefaultInterval(page, session);

  let intervalMs: number | false = false;
  if (autoRefresh) {
    if (override === undefined) intervalMs = policyMs;
    else if (override > 0) intervalMs = override;
  }

  return {
    intervalMs,
    policyMs,
    autoRefresh,
    override,
    setOverride: (val: RefreshOverride) => setRefreshOverride(page, val),
  };
}
