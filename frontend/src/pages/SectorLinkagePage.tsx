/**
 * 短线盘中联动雷达与资金进攻/退潮作战台（SectorLinkagePage · /linkage）：
 * - 顶部：场景化盘中实时决策指引（Playbook）+ 电风扇轮动强度 + 资金跷跷板监测；
 * - 中上：全天板块强度分时赛跑图 / 盘中情绪微观分时曲线 + 资金进攻方向 vs 退潮方向双翼榜；
 * - 中下：嵌入式「板块五类角色同步分时对比与防诱多诊断舱」（点击上方任意板块实时切换）；
 * - 底部：负反馈监控墙 + 全网人气飙升榜 + 集合竞价板块开盘定调矩阵。
 */

import { ArrowRightLeft, Camera, Radar } from "lucide-react";
import {
  AutoRefreshControl,
  Button,
  DataState,
  PageHeader,
  SecuritySearchInput,
  SkeletonMetrics,
} from "../components/ui/primitives";
import { formatSessionLabel } from "../lib/format";
import { renderSectorAnalysis } from "./SectorLinkagePage.SectorAnalysis";
import { useSectorLinkagePageState } from "./SectorLinkagePage.state";

function flowSourceLabel(source: string) {
  if (source === "historical_archive") return "历史归档";
  const labels = [];
  if (source.includes("eastmoney")) labels.push("东方财富");
  if (source.includes("sina")) labels.push("新浪财经");
  return labels.join("、") || "暂无资金数据";
}

export function SectorLinkagePage() {
  const state = useSectorLinkagePageState();
  const { setSelectedConcept, setFocusSymbol, quickQuery, setQuickQuery, setQuickRes, capturing,
    radarQuery, needMinutes, minuteQuery, lastValidRadarRef, radarDegraded, radar, cockpitQuery, handleQuickLookup,
    handleCaptureFrame, playbook, fan, stanceColorVar,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="盘中联动雷达 · 进攻退潮与防诱多作战台"
        meta={
          radar
            ? `交易日：${radar.trade_date} · 时段：${formatSessionLabel(radar.session)} · 实采情绪 ${radar.timeline_points_count} 次 · 资金来源 ${flowSourceLabel(radar.flow_source)}`
            : "板块资金进攻/退潮方向 · 前排/中军/20cm/低位补涨同屏分时对比 · 实时决策指引"
        }
      >
        <form onSubmit={handleQuickLookup} className="inline-flex items-center gap-1">
          <SecuritySearchInput
            mode="hybrid"
            controlSize="sm"
            showSearchIcon
            dropdownAlign="right"
            value={quickQuery}
            onChange={(nextVal) => setQuickQuery(nextVal)}
            onSelect={(item) => {
              setFocusSymbol(item.symbol.toUpperCase());
              setSelectedConcept("");
            }}
            onResolutionChange={setQuickRes}
            placeholder="代码 / 名称 / 拼音 / 板块…"
            ariaLabel="搜索个股或板块查防诱多"
            className="w-48"
          />
          <Button type="submit" size="sm">
            诊断
          </Button>
        </form>
        <Button
          size="sm"
          onClick={() => void handleCaptureFrame()}
          disabled={capturing}
          title="立即采集一帧当前板块强弱与情绪温度落盘（盘后记录 15:00 收盘定格帧）"
        >
          <Camera className="h-3.5 w-3.5" />
          {capturing ? "采样中…" : "采样当前帧"}
        </Button>
        <AutoRefreshControl
          page="anomaly"
          session={radar?.session}
          updatedAt={radarQuery.dataUpdatedAt}
          isFetching={radarQuery.isFetching || minuteQuery.isFetching}
          onRefresh={() => {
            void radarQuery.refetch();
            if (needMinutes) void minuteQuery.refetch();
            if (cockpitQuery.isEnabled) void cockpitQuery.refetch();
          }}
        />
      </PageHeader>

      <DataState
        loading={radarQuery.isLoading && !radar}
        error={!radar ? radarQuery.error : null}
        onRetry={() => void radarQuery.refetch()}
        skeleton={<SkeletonMetrics cols={6} />}
      >
        {/* 顶部：场景化盘中实时决策指引（Playbook） + 电风扇轮动指数 + 跷跷板提示 */}
        {playbook && fan && (
          <section
            className="panel panel-hero overflow-hidden"
            style={{ borderLeftWidth: 3, borderLeftColor: stanceColorVar }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3.5 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Radar className="h-4 w-4 text-accent" />
                <span
                  className="rounded-xs border px-2 py-0.5 text-xs font-semibold"
                  style={{ borderColor: stanceColorVar, color: stanceColorVar }}
                >
                  {playbook.stance}
                </span>
                <span className="text-xs font-medium text-fg-strong">{playbook.window_label}</span>
                <span className="tag num" title="短线板块联动轮动仓位建议（与盘中总闸门联动，不含中线配置仓位）">
                  短线联动仓位 ≤ {playbook.position_cap_pct}%
                </span>
                {radarDegraded && lastValidRadarRef.current && (
                  <span
                    className="tag border-warn text-warn"
                    title="当前最新轮询存在部分行业资金源降级，前端已自动保留上一帧有效板块快照避免画面归零"
                  >
                    部分资金源降级 · 保底快照 {lastValidRadarRef.current.as_of.slice(-8)}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-2xs">
                <span
                  className="rounded border px-2 py-0.5 font-medium"
                  style={{
                    borderColor:
                      fan.level === "danger"
                        ? "var(--color-danger)"
                        : fan.level === "warn"
                          ? "var(--color-warn)"
                          : "var(--color-ok)",
                    color:
                      fan.level === "danger"
                        ? "var(--color-danger)"
                        : fan.level === "warn"
                          ? "var(--color-warn)"
                          : "var(--color-ok)",
                  }}
                >
                  轮动强度：{fan.regime}（切换 {fan.leader_switches} 次 · Top3占成交{" "}
                  {fan.top3_amount_share_pct}%）
                </span>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-3">
              {playbook.actions.map((act, idx) => (
                <div key={`${act.tag}-${idx}`} className="bg-panel px-3.5 py-2 text-xs">
                  <span
                    className="mr-1.5 inline-block rounded px-1.5 py-0.5 text-2xs font-semibold"
                    style={{
                      color:
                        act.level === "danger"
                          ? "var(--color-danger)"
                          : act.level === "ok"
                            ? "var(--color-up)"
                            : act.level === "warn"
                              ? "var(--color-warn)"
                              : "var(--color-accent)",
                      backgroundColor: "var(--color-canvas)",
                    }}
                  >
                    {act.tag}
                  </span>
                  <span className="leading-relaxed text-fg">{act.text}</span>
                </div>
              ))}
            </div>

            {radar?.seesaw_pairs &&
              radar.seesaw_pairs.length > 0 &&
              !playbook.actions.some((a) => a.tag.includes("跷跷板") || a.text.includes("跷跷板")) && (
              <div className="flex flex-wrap items-center gap-3 border-t border-line bg-canvas/70 px-3.5 py-1.5 text-2xs">
                <span className="inline-flex items-center gap-1 font-semibold text-accent">
                  <ArrowRightLeft className="h-3.5 w-3.5" />
                  实时资金跷跷板：
                </span>
                {radar.seesaw_pairs.slice(0, 2).map((sp, i) => (
                  <span key={i} className="text-muted">
                    {sp.note}
                  </span>
                ))}
              </div>
            )}
          </section>
        )}{renderSectorAnalysis(state)}</DataState>
    </div>
  );
}
