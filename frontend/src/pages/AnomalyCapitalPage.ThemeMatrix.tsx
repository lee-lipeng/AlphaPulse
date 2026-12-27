import { useNavigate } from "react-router-dom";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { Panel } from "../components/ui/primitives";
import { api } from "../lib/api";
import { formatAmount, formatPct, trendClass } from "../lib/format";

interface ThemeMatrixProps {
  themeMatrix: NonNullable<Awaited<ReturnType<typeof api.getIntradayOverview>>["theme_matrix"]>;
  onSelect: (target: { concept: string; symbol: string }) => void;
}

export function ThemeMatrix({ themeMatrix, onSelect }: ThemeMatrixProps) {
  const navigate = useNavigate();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  if (!themeMatrix.length) return null;

  return (
    <Panel
      title="主线题材五维共振作战矩阵"
      meta="跨行业细分题材热度 · 空间最高板 · 一字/秒板前排 · 20cm 弹性先锋 · 百亿容量中军"
    >
      <div className="overflow-x-auto">
        <table className="dt">
          <thead>
            <tr>
              <th>细分主线题材</th>
              <th className="text-right">热度 / 主力净流</th>
              <th>空间高标 / 前排核心</th>
              <th>20cm 弹性先锋</th>
              <th>百亿容量中军</th>
            </tr>
          </thead>
          <tbody>
            {themeMatrix.slice(0, 6).map((tm) => (
              <tr key={tm.theme}>
                <td className="whitespace-nowrap">
                  <button
                    type="button"
                    onClick={() =>
                      openLinkage({
                        concept: tm.theme,
                        symbol: tm.space_leader.symbol,
                      })
                    }
                    className="font-semibold text-fg-strong underline-offset-2 hover:text-accent hover:underline"
                    title="点击秒开同题材五类角色同步分时对比与防诱多诊断舱"
                  >
                    {tm.theme}
                  </button>
                  <span className="tag num ml-1.5 text-2xs">涨停 {tm.limit_up_count}</span>
                  <button
                    type="button"
                    onClick={() =>
                      onSelect({
                        concept: tm.theme,
                        symbol: tm.space_leader.symbol,
                      })
                    }
                    className="ml-1.5 text-2xs text-faint hover:text-accent"
                    title="查看精简身位表"
                  >
                    简表
                  </button>
                </td>
                <td className="num whitespace-nowrap text-right text-xs">
                  <span className="font-semibold text-accent">{tm.heat_score.toFixed(0)}分</span>
                  {tm.main_net_inflow !== 0 ? (
                    <span className={`ml-1.5 ${trendClass(tm.main_net_inflow)}`}>
                      {tm.main_net_inflow > 0 ? "+" : ""}
                      {formatAmount(tm.main_net_inflow)}
                    </span>
                  ) : (
                    <span
                      className="ml-1.5 text-faint"
                      title="当前概念主力净流暂未返回或对应数据源限流"
                    >
                      / —
                    </span>
                  )}
                </td>
                <td className="whitespace-nowrap">
                  <div className="inline-flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() =>
                        navigate(`/technical/${encodeURIComponent(tm.space_leader.symbol)}`)
                      }
                      className="rounded-xs border border-accent bg-canvas px-1.5 py-0.5 text-xs text-fg-strong hover:bg-raised"
                    >
                      {tm.space_leader.name}{" "}
                      <span className="num font-semibold text-accent">
                        {tm.space_leader.boards}板
                      </span>
                      <span className="num ml-1 text-2xs text-muted">
                        ({tm.fast_leader.first_seal_time.slice(0, 5)} · 封
                        {tm.fast_leader.seal_amount_yi.toFixed(1)}亿)
                      </span>
                    </button>
                    {tm.fast_leader.symbol !== tm.space_leader.symbol && (
                      <button
                        type="button"
                        onClick={() =>
                          navigate(`/technical/${encodeURIComponent(tm.fast_leader.symbol)}`)
                        }
                        className="rounded-xs border border-[var(--color-up)] bg-canvas px-1.5 py-0.5 text-xs text-fg hover:bg-raised"
                      >
                        前排 {tm.fast_leader.name}
                      </button>
                    )}
                  </div>
                </td>
                <td className="whitespace-nowrap">
                  {tm.pioneer_20cm ? (
                    <button
                      type="button"
                      onClick={() =>
                        navigate(`/technical/${encodeURIComponent(tm.pioneer_20cm!.symbol)}`)
                      }
                      className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-xs text-fg hover:border-accent"
                    >
                      {tm.pioneer_20cm.name}{" "}
                      <span className={`num ${trendClass(tm.pioneer_20cm.pct_chg)}`}>
                        {formatPct(tm.pioneer_20cm.pct_chg)}
                      </span>
                    </button>
                  ) : (
                    <span className="text-2xs text-faint">—</span>
                  )}
                </td>
                <td className="whitespace-nowrap">
                  {tm.capacity_core ? (
                    <button
                      type="button"
                      onClick={() =>
                        navigate(`/technical/${encodeURIComponent(tm.capacity_core!.symbol)}`)
                      }
                      className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-xs text-fg hover:border-accent"
                    >
                      {tm.capacity_core.name}{" "}
                      <span className={`num ${trendClass(tm.capacity_core.pct_chg)}`}>
                        {formatPct(tm.capacity_core.pct_chg)}
                      </span>
                      <span className="num ml-1 text-2xs text-faint">
                        ({tm.capacity_core.amount_yi.toFixed(1)}亿)
                      </span>
                    </button>
                  ) : (
                    <span className="text-2xs text-faint">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
