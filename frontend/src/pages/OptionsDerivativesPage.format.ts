export type WallChartMode = "oi_wall" | "gex" | "max_pain";

export const tooltipBounds = {
  confine: true,
  extraCssText: "max-width: min(300px, calc(100vw - 96px)); white-space: normal;",
};

export function fmtLots(n: number | null | undefined, signed = false): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const sign = signed && n > 0 ? "+" : "";
  const abs = Math.abs(n);
  if (abs >= 100_000) return `${sign}${(n / 10_000).toFixed(2)}万`;
  return `${sign}${Math.round(n).toLocaleString("zh-CN")}`;
}

export function fmtSigned(n: number | null | undefined, digits = 2, suffix = ""): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(digits)}${suffix}`;
}
