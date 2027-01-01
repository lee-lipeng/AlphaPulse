/**
 * 短线连板天梯与市场情绪周期工作台（SentimentLadderPage, FR-04 & FR-05 · v2.0）：
 * - 盘中 30 秒自适应轮询，接入统一图表主题 useEChart，组件内部零硬编码色值；
 * - 交易所监管红线切换为系统语义色（danger / warn）；
 * - 四池榜单与龙虎榜全面支持键盘焦点导航与列头排序记忆。
 */

import { Radar } from "lucide-react";
import { RedlineSandboxModal } from "../components/widgets/RedlineSandboxModal";
import {
  AutoRefreshControl,
  DataState,
  PageHeader,
  Panel,
  QuickSymActions,
  SkeletonMetrics,
} from "../components/ui/primitives";
import { formatAmount, formatSessionLabel, trendClass } from "../lib/format";
import { renderTradingPools } from "./SentimentLadderPage.TradingPools";
import { renderTemperature } from "./SentimentLadderPage.Temperature";
import { useSentimentLadderPageState } from "./SentimentLadderPage.state";

export function SentimentLadderPage() {
  const state = useSentimentLadderPageState();
  const { navigate, openLinkage, syncing, refreshLadder, excludeSt, setExcludeSt, redlineSymbol, setRedlineSymbol, ladderQuery,
    lhbProfileMap, data, s,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="涨停连板与市场情绪"
        meta={
          data
            ? `${data.trade_date ? `交易日：${data.trade_date} · ` : ""}时段：${formatSessionLabel(data.session)} · 数据源：${data.source} · 0–100 多因子情绪状态机`
            : "短线连板晋级生态与市场情绪周期坐标"
        }
      >
        <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted">
          <input
            type="checkbox"
            checked={excludeSt}
            onChange={(e) => setExcludeSt(e.target.checked)}
            className="accent-[var(--color-accent)]"
          />
          剔除ST{s?.st_limit_up_count ? ` (${s.st_limit_up_count})` : ""}
        </label>
        <AutoRefreshControl
          page="sentiment"
          session={data?.session}
          updatedAt={ladderQuery.dataUpdatedAt}
          isFetching={syncing || ladderQuery.isFetching}
          onRefresh={() => void refreshLadder()}
        />
      </PageHeader>

      <DataState
        loading={ladderQuery.isLoading && !data}
        error={!data ? ladderQuery.error : null}
        onRetry={() => void ladderQuery.refetch()}
        skeleton={<SkeletonMetrics cols={7} />}
      >{renderTemperature(state)}<div className="grid grid-cols-1 gap-4 @[1020px]/main:grid-cols-12">{renderTradingPools(state)}<Panel
            fill
            className="min-h-[380px] @[1020px]/main:col-span-5 @[1020px]/main:max-h-[460px]"
            title="龙虎榜真实披露明细"
            meta={data?.lhb_trade_date ? `榜单日 ${data.lhb_trade_date}` : "交易所公开席位净买"}
            bodyClassName="divide-y divide-line"
          >
            {(data?.dragon_tiger || []).length === 0 ? (
              <div className="py-10 text-center text-sm text-faint">
                当前交易日交易所龙虎榜尚未披露或外部通道冷却中（绝不生成模拟席位）
              </div>
            ) : (
              (data?.dragon_tiger || []).map((dt, idx) => {
                const prof = lhbProfileMap.get(dt.symbol);
                return (
                <div
                  key={`${dt.symbol}-${idx}`}
                  onClick={() => navigate(`/technical/${encodeURIComponent(dt.symbol)}`)}
                  className="group cursor-pointer px-3.5 py-2.5 transition-colors hover:bg-raised"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                      <span className="font-medium text-fg-strong">{dt.name}</span>
                      <span className="num text-xs text-faint">{dt.symbol}</span>
                      <span className="tag">{prof ? prof.profile_tag : dt.seat_tag}</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          openLinkage({ concept: dt.theme, symbol: dt.symbol });
                        }}
                        className="inline-flex items-center gap-0.5 rounded border border-line-strong bg-canvas px-1 py-0.2 text-2xs text-muted hover:border-accent hover:text-accent"
                        title="查看同板块分时联动与防诱多诊断"
                      >
                        <Radar className="h-2.5 w-2.5" />
                        联动
                      </button>
                      <QuickSymActions symbol={dt.symbol} />
                    </div>
                    <span className={`num shrink-0 whitespace-nowrap text-sm font-medium ${trendClass(dt.net_amount)}`}>
                      净额 {dt.net_amount > 0 ? "+" : ""}
                      {formatAmount(dt.net_amount)}
                    </span>
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted">
                    <span className="truncate">
                      {dt.summary}
                      {dt.limit_reason ? ` · ${dt.limit_reason}` : ""}
                      {dt.reason ? ` · ${dt.reason}` : ""}
                    </span>
                    <span className="num shrink-0 whitespace-nowrap text-faint">
                      买 {formatAmount(dt.buy_amount)} / 卖 {formatAmount(dt.sell_amount)}
                    </span>
                  </div>
                  {prof && (
                    <div className="num mt-1 flex flex-wrap items-center gap-2 text-2xs">
                      <span className={prof.quant_buy_ratio_pct >= 35 ? "font-semibold text-warn" : "text-muted"}>
                        量化占买五 {prof.quant_buy_ratio_pct.toFixed(0)}%
                      </span>
                      <span className={prof.lhasa_buy_ratio_pct >= 30 ? "font-semibold text-danger" : "text-muted"}>
                        拉萨占买五 {prof.lhasa_buy_ratio_pct.toFixed(0)}%
                      </span>
                      {prof.highlight_seats.map((hs, i) => (
                        <span key={i} className="rounded-xs bg-canvas px-1.5 py-0.5 text-accent">
                          {hs}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="mt-1 flex flex-wrap gap-1.5 text-xs text-faint">
                    {dt.top_seats.map((seat) => (
                      <span key={seat} className="rounded-xs bg-canvas px-1.5 py-0.5">
                        {seat}
                      </span>
                    ))}
                  </div>
                </div>
                );
              })
            )}
          </Panel>
        </div>
      </DataState>
      <RedlineSandboxModal
        symbol={redlineSymbol}
        onClose={() => setRedlineSymbol(null)}
      />
    </div>
  );
}
