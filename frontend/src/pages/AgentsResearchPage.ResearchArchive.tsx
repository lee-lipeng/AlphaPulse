import { Eye, Play, RefreshCw } from "lucide-react";
import { Button, Panel, interactiveRowProps } from "../components/ui/primitives";
import { api } from "../lib/api";
import { formatPct, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import type { useAgentsResearchPageState } from "./AgentsResearchPage.state";

export function renderResearchArchive(state: NonNullable<ReturnType<typeof useAgentsResearchPageState>>) {
  const {
    selectedArchive, setSelectedArchive, archivedQuery, startDebate, archivedReports,
    calibration,
  } = state;
  if (!archivedReports.length) return null;

  return (
    <Panel
      fill
      className="max-h-[420px]"
      title="AI 辩论研报归档与 T+3/5/10 胜率校准"
      meta="自动对接本地 DuckDB 前复权日线回填 T+3/5/10 真实收益，量化检验大模型与量化引擎结论质量"
      actions={
        <Button
          size="sm"
          onClick={() => {
            api
              .backfillResearchReports()
              .then((res) => {
                void archivedQuery.refetch();
                toast.ok(`T+N 收益回填完成：检查 ${res.checked} 篇，更新 ${res.updated} 篇`);
              })
              .catch((err: unknown) =>
                toast.error((err as Error).message || "回填研报收益失败")
              );
          }}
        >
          <RefreshCw className="h-3 w-3" />
          刷新 T+N 校准
        </Button>
      }
    >
      {calibration && calibration.total_reports > 0 && (
        <div className="grid grid-cols-2 gap-px border-b border-line bg-line sm:grid-cols-5">
          <div className="bg-canvas px-3 py-2 text-xs">
            <div className="text-2xs text-faint">归档 / 已兑现(T+5)</div>
            <div className="num mt-0.5 font-semibold text-fg-strong">
              {calibration.total_reports} 篇 / {calibration.evaluated_t5} 篇
            </div>
          </div>
          <div className="bg-canvas px-3 py-2 text-xs">
            <div className="text-2xs text-faint">看多 T+3 / T+5 胜率</div>
            <div className="num mt-0.5 font-semibold text-accent">
              {calibration.bullish_hit_rate_t3 != null ? `${calibration.bullish_hit_rate_t3}%` : "—"}
              {" / "}
              {calibration.bullish_hit_rate_t5 != null ? `${calibration.bullish_hit_rate_t5}%` : "—"}
            </div>
          </div>
          <div className="bg-canvas px-3 py-2 text-xs">
            <div className="text-2xs text-faint">看多 T+5 均盈 / T+10 胜率</div>
            <div className={`num mt-0.5 font-semibold ${trendClass(calibration.bullish_avg_ret_t5)}`}>
              {calibration.bullish_avg_ret_t5 != null ? formatPct(calibration.bullish_avg_ret_t5) : "—"}
              <span className="ml-1.5 text-2xs font-normal text-muted">
                ({calibration.bullish_hit_rate_t10 != null ? `${calibration.bullish_hit_rate_t10}%` : "—"})
              </span>
            </div>
          </div>
          <div className="bg-canvas px-3 py-2 text-xs">
            <div className="text-2xs text-faint">回避信号 T+5 躲跌率</div>
            <div className="num mt-0.5 font-semibold text-ok">
              {calibration.avoid_dodge_rate_t5 != null ? `${calibration.avoid_dodge_rate_t5}%` : "—"}
            </div>
          </div>
          <div className="bg-canvas px-3 py-2 text-xs">
            <div className="text-2xs text-faint">引擎 T+5 对比</div>
            <div className="num mt-0.5 flex flex-wrap gap-x-2 text-2xs text-muted">
              {calibration.by_engine.map((eng) => (
                <span key={eng.engine}>
                  {eng.engine === "llm" ? "LLM" : "量化"}:
                  <strong className="ml-0.5 text-fg-strong">
                    {eng.bullish_hit_rate_t5 != null ? `${eng.bullish_hit_rate_t5}%` : `${eng.count}篇`}
                  </strong>
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
      <table className="dt">
        <thead>
          <tr>
            <th>归档时间</th>
            <th>研判标的</th>
            <th>终审定性</th>
            <th className="text-right">基准价</th>
            <th className="text-right">最新表现</th>
            <th className="text-right">T+3</th>
            <th className="text-right">T+5</th>
            <th className="text-right">T+10</th>
            <th>引擎模式</th>
            <th className="text-right">操作</th>
          </tr>
        </thead>
        <tbody>
          {archivedReports.map((ar) => (
            <tr
              key={ar.id}
              {...interactiveRowProps(() => setSelectedArchive(ar))}
              className={`cursor-pointer ${selectedArchive?.id === ar.id ? "bg-accent-deep/35" : ""}`}
            >
              <td className="num whitespace-nowrap text-xs text-faint">
                {ar.created_at.length >= 16 ? ar.created_at.slice(5, 19) : ar.created_at}
              </td>
              <td className="whitespace-nowrap">
                <span className="font-medium text-fg-strong">{ar.name}</span>{" "}
                <span className="num text-xs text-faint">{ar.symbol}</span>
              </td>
              <td className="whitespace-nowrap">
                <span
                  className={`tag ${
                    ar.stance === "avoid"
                      ? "border-danger/40 text-danger"
                      : ar.stance === "bullish"
                        ? "border-[var(--color-up)]/40 up"
                        : "text-accent"
                  }`}
                >
                  {ar.verdict}
                  {ar.confidence != null ? ` · ${ar.confidence}%` : ""}
                </span>
              </td>
              <td className="num text-right text-muted">{ar.base_price.toFixed(2)}</td>
              <td
                className={`num text-right font-medium ${trendClass(ar.ret_since_report_pct)}`}
              >
                {ar.ret_since_report_pct != null ? formatPct(ar.ret_since_report_pct) : "—"}
              </td>
              <td
                className={`num text-right ${trendClass(ar.ret_t3)}`}
                title={ar.t3_date ? `T+3 兑现日: ${ar.t3_date}（锚定 ${ar.anchor_trade_date || ar.trade_date}）` : undefined}
              >
                {ar.ret_t3 != null ? formatPct(ar.ret_t3) : "—"}
              </td>
              <td
                className={`num text-right font-medium ${trendClass(ar.ret_t5)}`}
                title={ar.t5_date ? `T+5 兑现日: ${ar.t5_date}（锚定 ${ar.anchor_trade_date || ar.trade_date}）` : undefined}
              >
                {ar.ret_t5 != null ? formatPct(ar.ret_t5) : "—"}
              </td>
              <td
                className={`num text-right ${trendClass(ar.ret_t10)}`}
                title={ar.t10_date ? `T+10 兑现日: ${ar.t10_date}（锚定 ${ar.anchor_trade_date || ar.trade_date}）` : undefined}
              >
                {ar.ret_t10 != null ? formatPct(ar.ret_t10) : "—"}
              </td>
              <td className="whitespace-nowrap text-xs text-muted">
                {ar.engine_mode === "llm" ? "大模型推演" : "确定性量化"}
              </td>
              <td
                className="whitespace-nowrap text-right"
                onClick={(e) => e.stopPropagation()}
              >
                <div className="inline-flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setSelectedArchive(ar)}
                    className="inline-flex items-center gap-0.5 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-accent hover:text-accent"
                    title="只读回看归档研报正文，不重新消耗大模型 Token"
                  >
                    <Eye className="h-3 w-3" />
                    回看
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedArchive(null);
                      void startDebate(ar.symbol);
                    }}
                    className="inline-flex items-center gap-0.5 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                    title="基于当前最新行情重新发起 7 节点辩论推演"
                  >
                    <Play className="h-2.5 w-2.5" />
                    重跑
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}
