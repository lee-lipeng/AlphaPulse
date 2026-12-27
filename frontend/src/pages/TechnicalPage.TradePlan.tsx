import { CheckCircle2 } from "lucide-react";
import { Button, PriceRangeTrack } from "../components/ui/primitives";
import { formatPrice } from "../lib/format";
import { toast } from "../stores/toast";
import type { useTechnicalWorkspaceState } from "./TechnicalPage.state";

export function renderTradePlan(state: NonNullable<ReturnType<typeof useTechnicalWorkspaceState>>) {
  const {
    adoptingPlan, klineQuery, tradePlanQuery, data, currentSymbol, q, handleAdoptTradePlan,
    priceDigits, sizerEditedRef, resetSizerResult, setSizerEntry, setSizerStop, setSizerTarget,
  } = state;
  const plan = tradePlanQuery.data;
  if (!plan || plan.symbol !== currentSymbol) return null;

  const fillSizer = (opts: { entry?: number; stop?: number; target?: number; label: string }) => {
    sizerEditedRef.current = true;
    resetSizerResult();
    if (opts.entry && opts.entry > 0) setSizerEntry(opts.entry.toFixed(priceDigits));
    if (opts.stop && opts.stop > 0) setSizerStop(opts.stop.toFixed(priceDigits));
    if (opts.target && opts.target > 0) setSizerTarget(opts.target.toFixed(priceDigits));
    toast.ok(`已将${opts.label}同步至「以损定仓」计算器`, { durationMs: 1800 });
  };

  const verdictBorder =
    plan.verdict_tone === "danger"
      ? "var(--color-danger)"
      : plan.verdict_tone === "warn"
        ? "var(--color-warn)"
        : plan.verdict_tone === "up"
          ? "var(--color-up)"
          : "var(--color-accent)";
  return (
    <section
      className="panel panel-hero overflow-hidden"
      style={{ borderLeftWidth: 3, borderLeftColor: verdictBorder }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3.5 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-fg-strong">买卖价位参考</span>
          <span
            className="tag font-semibold"
            style={{ borderColor: verdictBorder, color: verdictBorder }}
          >
            {plan.verdict_label}
          </span>
        </div>
        <div className="num flex flex-wrap items-center gap-2 text-2xs text-muted">
          <span>大盘闸门 {plan.gate_score.toFixed(0)}分</span>
          <span>·</span>
          <span>{plan.theme_position}</span>
          <Button
            size="sm"
            variant="primary"
            loading={adoptingPlan}
            disabled={!data || klineQuery.isPlaceholderData}
            onClick={() =>
              void handleAdoptTradePlan({
                entry: q?.price || plan.pullback_zone[1] || plan.breakout_trigger.price,
                stop: plan.stop_loss_price,
                target: plan.target_price_1,
                addToPortfolio: false,
                thesis: `${plan.verdict_label} · ${plan.theme_position}`,
              })
            }
            title="自动加入自选、设置止损与目标预警价并写入今日交易计划日志"
          >
            {!adoptingPlan && <CheckCircle2 className="h-3 w-3" />}
            加入关注并设提醒
          </Button>
        </div>
      </div>

      {/* 三档精确量化价位带（点击任一卡片即同步填入下方「以损定仓」计算器） */}
      <div className="grid grid-cols-1 gap-px bg-line @[720px]/main:grid-cols-3">
        <button
          type="button"
          onClick={() =>
            fillSizer({
              entry: plan.pullback_zone[1] || plan.pullback_zone[0],
              stop: plan.stop_loss_price,
              target: plan.target_price_1,
              label: `低吸价 ¥${formatPrice(plan.pullback_zone[1] || plan.pullback_zone[0], priceDigits)} 及止损/目标位`,
            })
          }
          title="点击将低吸价与止损/目标位同步填入下方以损定仓计算器"
          className="group bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-hover/70"
        >
          <div className="flex items-center justify-between gap-2 text-2xs text-faint">
            <span>低吸观察带（回踩分时/均线）</span>
            <span className="text-accent opacity-0 transition-opacity group-hover:opacity-100">
              点击填入 →
            </span>
          </div>
          <div className="num mt-1 text-base font-semibold text-accent">
            ¥{formatPrice(plan.pullback_zone[0], priceDigits)} ~ ¥
            {formatPrice(plan.pullback_zone[1], priceDigits)}
          </div>
          <div className="mt-0.5 text-2xs text-faint">{plan.pullback_basis}</div>
        </button>
        <button
          type="button"
          onClick={() =>
            fillSizer({
              entry: plan.breakout_trigger.price,
              stop: plan.stop_loss_price,
              target: plan.target_price_1,
              label: `突破位 ¥${formatPrice(plan.breakout_trigger.price, priceDigits)} 及止损/目标位`,
            })
          }
          title="点击将右侧突破价与止损/目标位同步填入下方以损定仓计算器"
          className="group bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-hover/70"
        >
          <div className="flex items-center justify-between gap-2 text-2xs text-faint">
            <span>右侧放量突破确认位</span>
            <span className="text-accent opacity-0 transition-opacity group-hover:opacity-100">
              点击填入 →
            </span>
          </div>
          <div className="num mt-1 text-base font-semibold up">
            ¥{formatPrice(plan.breakout_trigger.price, priceDigits)}
          </div>
          <div className="mt-0.5 text-2xs text-muted">
            需伴随量比 ≥ {plan.breakout_trigger.volume_ratio_req.toFixed(1)} 放量站稳
          </div>
        </button>
        <button
          type="button"
          onClick={() =>
            fillSizer({
              stop: plan.stop_loss_price,
              target: plan.target_price_1,
              label: `硬止损 ¥${formatPrice(plan.stop_loss_price, priceDigits)} / 目标 ¥${formatPrice(plan.target_price_1, priceDigits)}`,
            })
          }
          title="点击同步硬止损与第一目标位至下方以损定仓计算器"
          className="group bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-hover/70"
        >
          <div className="flex items-center justify-between gap-2 text-2xs text-faint">
            <span>硬证伪止损 / 第一目标位 & 盈亏比</span>
            <span className="text-accent opacity-0 transition-opacity group-hover:opacity-100">
              点击填入 →
            </span>
          </div>
          <div className="num mt-1 flex items-baseline gap-2 text-base font-semibold">
            <span className="text-danger">
              损 ¥{formatPrice(plan.stop_loss_price, priceDigits)}
            </span>
            <span className="text-faint">/</span>
            <span className="up">
              目 ¥{formatPrice(plan.target_price_1, priceDigits)}
            </span>
          </div>
          <div
            className={`num mt-0.5 text-2xs font-medium ${
              plan.risk_reward_ratio >= 1.8 ? "text-ok" : "text-warn"
            }`}
          >
            现价实时盈亏比 {plan.risk_reward_ratio.toFixed(2)} : 1
            {plan.risk_reward_ratio < 1.8 ? "（偏低 · 忌追高）" : "（具备赔率优势）"}
          </div>
        </button>
      </div>

      {/* Fey 止损 ← 现价 → 目标可视化安全垫轨道 */}
      {q?.price != null && q.price > 0 && plan.stop_loss_price > 0 && plan.target_price_1 > 0 && (
        <div className="border-t border-line bg-panel/60 px-4 py-2.5">
          <PriceRangeTrack
            price={q.price}
            stop={plan.stop_loss_price}
            target={plan.target_price_1}
            digits={priceDigits}
          />
        </div>
      )}

      {/* 盈亏比预警 + T+1 隔夜风险 + 量化依据 */}
      <div className="space-y-1.5 border-t border-line bg-canvas/45 px-3.5 py-2 text-xs">
        {plan.rr_warning && (
          <div className="font-medium text-warn">⚠ {plan.rr_warning}</div>
        )}
        <div className="flex flex-wrap items-center gap-1.5 text-2xs">
          <span
            className={`tag ${
              plan.t1_overnight_risk.level === "high"
                ? "border-[var(--color-danger)] text-danger"
                : plan.t1_overnight_risk.level === "low"
                  ? "border-[var(--color-ok)] text-ok"
                  : "border-[var(--color-warn)] text-warn"
            }`}
          >
            T+1 锁仓风险：
            {plan.t1_overnight_risk.level === "high"
              ? "高"
              : plan.t1_overnight_risk.level === "low"
                ? "低"
                : "中"}
          </span>
          <span className="text-muted">{plan.t1_overnight_risk.note}</span>
        </div>
        {plan.reasons.length > 0 && (
          <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-faint">
            {plan.reasons.map((r, i) => (
              <span key={i}>• {r}</span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
