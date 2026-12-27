/**
 * 趋势周期、市场宽度、风格轮动与左侧/右侧双视角交易分析工作台（TrendSidesPage, FR-06 & FR-09 · v2.0）：
 * - 双 ECharts 图表统一迁移至 useEChart + chartTheme，零硬编码色值；
 * - 接入 TanStack Query 与 AbortSignal 防竞态：快速点击风格宽基或快捷标的时丢弃过期请求；
 * - 风险徽章与防接飞刀熔断横幅采用系统语义色（danger / warn / ok）。
 */

import { AutoRefreshControl, PageHeader } from "../components/ui/primitives";
import { renderTrendAnalysis } from "./TrendSidesPage.TrendAnalysis";
import { useTrendSidesPageState } from "./TrendSidesPage.state";

export function TrendSidesPage() {
  const state = useTrendSidesPageState();
  const { trendQuery, lrQuery, trend,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="大盘趋势与行业板块"
        meta={
          trend
            ? `截至 ${trend.as_of} · 多指数趋势周期与宽度${
                trend.lake_hydration && trend.lake_hydration.covered_count > 0
                  ? ` · 本地水化 ${trend.lake_hydration.mature_count}/${trend.lake_hydration.covered_count} (${trend.lake_hydration.mature_count < trend.lake_hydration.covered_count
                    ? (100 * trend.lake_hydration.mature_count / trend.lake_hydration.covered_count).toFixed(2)
                    : trend.lake_hydration.progress_pct.toFixed(0)}%)`
                  : ""
              }`
            : "市场宏观趋势周期与个股左右侧交易决策分析"
        }
      >
        <AutoRefreshControl
          page="trend"
          updatedAt={trendQuery.dataUpdatedAt}
          isFetching={trendQuery.isFetching || lrQuery.isFetching}
          onRefresh={() => {
            void trendQuery.refetch();
            void lrQuery.refetch();
          }}
        />
      </PageHeader>{renderTrendAnalysis(state)}</div>
  );
}
