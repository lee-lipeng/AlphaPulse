import type { QuoteSnapshot } from "../types/market";

/** 优先使用供应商明确给出的行情时间。有效收盘时刻相同时优先保留有成交凭据的一方。 */
export function quoteTime(quote: QuoteSnapshot): number {
  const exchange = Date.parse(quote.exchange_timestamp ?? "");
  return Number.isFinite(exchange) ? exchange : Date.parse(quote.updated_at);
}

export function isOlderQuote(next: QuoteSnapshot, current: QuoteSnapshot): boolean {
  const nextTime = quoteTime(next);
  const currentTime = quoteTime(current);
  if (!Number.isFinite(currentTime)) return false;
  if (!Number.isFinite(nextTime) || nextTime < currentTime) return true;
  return nextTime === currentTime && !!current.exchange_timestamp && !next.exchange_timestamp;
}
