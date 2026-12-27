import {
  AlertCircle,
  BarChart3,
  CheckCircle2,
  Clock,
  Compass,
  Download,
  Loader2,
  Play,
  Square,
  X,
} from "lucide-react";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import { Button, Panel, SecuritySearchInput, Select } from "../components/ui/primitives";
import { buildAiDebateMarkdown, downloadTextFile, markdownToStandaloneHtml } from "../lib/exportDoc";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { toast } from "../stores/toast";
import { PRESET_TARGETS } from "./AgentsResearchPage.state";
import type { useAgentsResearchPageState } from "./AgentsResearchPage.state";
import { renderResearchArchive } from "./AgentsResearchPage.ResearchArchive";

export function renderResearchDesk(state: NonNullable<ReturnType<typeof useAgentsResearchPageState>>) {
  const {
    navigate, setSearchParams, symbol, setSymbol, engineMode, tier, setTier, running,
    setRunning, failed, stageText, dossier, reports, doneMode, selectedArchive,
    setSelectedArchive, abortRef, startDebate, analysts, bull, bear, chief, completedCount,
    pluginNodeSpecs, dynamicDagNodes, totalNodeCount,
  } = state;
  return (<>

      {/* 顶部投研任务控制台 + 7 节点 DAG 状态时间线 */}
      <section className="panel p-3.5">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void startDebate(symbol);
          }}
          className="flex flex-wrap items-center justify-between gap-3"
        >
          <div className="flex flex-wrap items-center gap-2">
            <SecuritySearchInput
              controlSize="md"
              value={symbol}
              onChange={(nextSym) => setSymbol(nextSym)}
              placeholder="代码 / 名称 / 拼音"
              ariaLabel="多空辩论目标证券代码"
              className="w-52"
            />
            <Select
              aria-label="推理模型档位"
              value={tier}
              onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
              disabled={engineMode === "quant"}
              className="w-auto"
            >
              <option value="default">主力模型</option>
              <option value="fast">快速模型</option>
              <option value="reasoning">深度推理模型</option>
            </Select>
            {running ? (
              <Button
                onClick={() => {
                  abortRef.current?.abort();
                  setRunning(false);
                }}
              >
                <Square className="h-3 w-3 text-danger" />
                中止推演 ({completedCount}/{totalNodeCount})
              </Button>
            ) : (
              <Button type="submit" variant="primary">
                <Play className="h-3 w-3" />
                启动多角色辩论
              </Button>
            )}
            <Button
              size="sm"
              onClick={() =>
                navigate(`/technical/${encodeURIComponent(symbol.trim() || "600519.SH")}`)
              }
              title="查看该标的 K 线与技术诊断"
            >
              <BarChart3 className="h-3 w-3 text-accent" />
              K线
            </Button>
            <Button
              size="sm"
              onClick={() =>
                navigate(`/trend?symbol=${encodeURIComponent(symbol.trim() || "600519.SH")}`)
              }
              title="查看该标的左右侧六维评分"
            >
              <Compass className="h-3 w-3 text-accent" />
              左右侧
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-faint">快捷标的：</span>
            {PRESET_TARGETS.map((t) => (
              <Button
                key={t.symbol}
                size="sm"
                variant={symbol === t.symbol ? "primary" : "default"}
                onClick={() => {
                  setSymbol(t.symbol);
                  setSearchParams({ symbol: t.symbol }, { replace: true });
                }}
              >
                {t.name}
              </Button>
            ))}
          </div>
        </form>

        {/* 动态多节点 DAG 状态时间线（4 核心专家 + N 扩展插件专家 + Bull/Bear + 终审） */}
        <div className="mt-3 space-y-2 border-t border-line pt-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {dynamicDagNodes.map((node, idx) => {
              const isDone = Boolean(reports[node.id]);
              const analystEndIdx = 4 + pluginNodeSpecs.length;
              const isAnalystsDone = dynamicDagNodes
                .slice(0, analystEndIdx)
                .every((n) => Boolean(reports[n.id]));
              const isDebatersDone = Boolean(reports.bull_advocate) && Boolean(reports.bear_advocate);
              const isActiveStage =
                running &&
                !isDone &&
                ((idx < analystEndIdx && !isAnalystsDone) ||
                  ((idx === analystEndIdx || idx === analystEndIdx + 1) &&
                    isAnalystsDone &&
                    !isDebatersDone) ||
                  (idx === analystEndIdx + 2 && isDebatersDone));

              return (
                <div
                  key={node.id}
                  className={`inline-flex items-center gap-1.5 rounded-xs border px-2 py-1 text-xs ${
                    isDone
                      ? "border-line-strong bg-raised text-fg-strong"
                      : isActiveStage
                        ? "border-accent bg-accent-deep text-accent-strong"
                        : failed && !isDone
                          ? "border-danger/40 bg-canvas text-danger"
                          : "border-line bg-canvas text-faint"
                  }`}
                >
                  {isDone ? (
                    <CheckCircle2 className="h-3 w-3 shrink-0 text-ok" aria-hidden="true" />
                  ) : isActiveStage ? (
                    <Loader2 className="h-3 w-3 shrink-0 animate-spin text-accent" aria-hidden="true" />
                  ) : failed ? (
                    <AlertCircle className="h-3 w-3 shrink-0 text-danger" aria-hidden="true" />
                  ) : (
                    <Clock className="h-3 w-3 shrink-0 opacity-60" aria-hidden="true" />
                  )}
                  <span>{node.short}</span>
                </div>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
            <span>
              {stageText ||
                `待研判标的：${symbol} · 点击「启动多角色辩论」自动采集本地量化事实并执行 7 节点对抗推演`}
            </span>
            {doneMode && (
              <span className="tag">
                执行模式：{doneMode === "llm" ? "Magpie/LiteLLM 大模型" : "确定性量化引擎"}
              </span>
            )}
          </div>
        </div>
      </section>

      {/* 确定性事实底座横幅 */}
      {dossier && (
        <section className="panel overflow-hidden">
          <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-5">
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">研判标的</div>
              <button
                type="button"
                onClick={() => navigate(`/technical/${encodeURIComponent(dossier.symbol)}`)}
                className="mt-1 text-left text-md font-semibold text-fg-strong hover:underline"
              >
                {dossier.name} <span className="num text-xs text-faint">{dossier.symbol}</span>
              </button>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">实时价格 / 涨跌</div>
              <div className={`num mt-1 text-lg font-semibold ${trendClass(dossier.pct_chg)}`}>
                {formatPrice(dossier.price, priceDigitsOf(dossier.symbol))} (
                {formatPct(dossier.pct_chg)})
              </div>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">左侧安全边际分</div>
              <div className="num mt-1 text-lg font-semibold text-accent">
                {dossier.left_score.toFixed(1)}
              </div>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">右侧趋势动量分</div>
              <div className="num mt-1 text-lg font-semibold up">
                {dossier.right_score.toFixed(1)}
              </div>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">大盘情绪环境</div>
              <div className="mt-1 text-md font-semibold text-fg-strong">
                {dossier.sentiment_stage}{" "}
                <span className="num text-accent">({dossier.sentiment_score})</span>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* 第一层：四维专家并行分析矩阵（支持随时折叠已完成节点） */}
      {analysts.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {analysts.map((rep) => (
            <Panel
              key={rep.role_id}
              collapsible
              title={rep.role_name}
              actions={
                <div className="flex items-center gap-1.5">
                  {rep.plugin && (
                    <span className="tag border-accent/40 bg-accent-deep text-2xs text-accent">
                      插件专家
                    </span>
                  )}
                  <span className="tag text-2xs">
                    {rep.mode === "llm" ? "LLM" : "量化核验"}
                  </span>
                </div>
              }
              bodyClassName="p-3.5 text-sm leading-[1.7] text-fg"
            >
              <MarkdownLite text={rep.content} />
            </Panel>
          ))}
        </div>
      )}

      {/* 第二层：多头 (Bull) vs 空头 (Bear) 对抗辩论席 */}
      {(bull || bear) && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {bull && (
            <Panel
              collapsible
              className="border-t-2 border-t-[var(--color-up)]"
              title={<span className="up">{bull.role_name}</span>}
              meta="多头逻辑与赔率立论"
              bodyClassName="p-3.5 text-sm leading-[1.7] text-fg"
            >
              <MarkdownLite text={bull.content} />
            </Panel>
          )}
          {bear && (
            <Panel
              collapsible
              className="border-t-2 border-t-[var(--color-down)]"
              title={<span className="down">{bear.role_name}</span>}
              meta="风险挑刺与证伪压测"
              bodyClassName="p-3.5 text-sm leading-[1.7] text-fg"
            >
              <MarkdownLite text={bear.content} />
            </Panel>
          )}
        </div>
      )}

      {/* 第三层：首席策略风控官终审裁决 */}
      {chief && (
        <Panel
          collapsible
          className="border-l-2 border-l-accent"
          title={<span className="text-accent">{chief.role_name}</span>}
          meta="综合定性 · 关键风控位 · 逻辑证伪条件"
          actions={
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                onClick={() => {
                  const ordered = [
                    ...analysts,
                    ...(bull ? [bull] : []),
                    ...(bear ? [bear] : []),
                    chief,
                  ];
                  const md = buildAiDebateMarkdown(dossier, ordered);
                  const symTag = (dossier?.symbol || symbol).replace(/[^A-Za-z0-9._-]/g, "_");
                  downloadTextFile(
                    md,
                    `AlphaPulse_投研辩论_${symTag}.md`,
                    "text/markdown;charset=utf-8"
                  );
                  toast.ok("已导出完整多智能体 Markdown 研报");
                }}
              >
                <Download className="h-3 w-3" />
                导出 MD
              </Button>
              <Button
                size="sm"
                onClick={() => {
                  const ordered = [
                    ...analysts,
                    ...(bull ? [bull] : []),
                    ...(bear ? [bear] : []),
                    chief,
                  ];
                  const md = buildAiDebateMarkdown(dossier, ordered);
                  const symTag = (dossier?.symbol || symbol).replace(/[^A-Za-z0-9._-]/g, "_");
                  const html = markdownToStandaloneHtml(
                    `${dossier?.name || symTag} (${dossier?.symbol || symTag}) 多智能体投研辩论报告`,
                    md
                  );
                  downloadTextFile(
                    html,
                    `AlphaPulse_投研辩论_${symTag}.html`,
                    "text/html;charset=utf-8"
                  );
                  toast.ok("已导出可打印 HTML 研报");
                }}
              >
                <Download className="h-3 w-3" />
                导出 HTML
              </Button>
            </div>
          }
          bodyClassName="p-4 text-base leading-[1.75] text-fg"
        >
          <MarkdownLite text={chief.content} />
        </Panel>
      )}

      {/* AI 多智能体研报归档与 T+3/T+5/T+10 胜率校准追踪 */}
      {renderResearchArchive(state)}

      {/* 只读归档研报回看浮窗（核对当初逻辑与现价偏差，与「重跑推演」严格分离） */}
      {selectedArchive && (
        <div
          style={{ zIndex: "var(--z-modal)" }}
          className="fixed inset-0 flex items-center justify-center bg-canvas/75 p-4 backdrop-blur-[2px]"
          onClick={() => setSelectedArchive(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`${selectedArchive.name} 历史归档研报`}
            onClick={(e) => e.stopPropagation()}
            className="overlay-surface flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-panel px-4 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-fg-strong">
                  历史研报回看 · {selectedArchive.name}
                </span>
                <span className="num text-xs text-muted">{selectedArchive.symbol}</span>
                <span className="tag text-2xs">
                  {selectedArchive.verdict}
                  {selectedArchive.confidence != null ? ` · ${selectedArchive.confidence}%` : ""}
                </span>
                <span className="num text-2xs text-faint">
                  归档于 {selectedArchive.created_at}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  onClick={() => {
                    downloadTextFile(
                      `AlphaPulse_归档研报_${selectedArchive.symbol}_${selectedArchive.trade_date}.md`,
                      selectedArchive.report_md || `# ${selectedArchive.name} (${selectedArchive.symbol})\n\n${selectedArchive.verdict}`,
                      "text/markdown;charset=utf-8"
                    );
                    toast.ok("已导出归档研报 Markdown");
                  }}
                >
                  <Download className="h-3 w-3" />
                  导出 MD
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() => {
                    const sym = selectedArchive.symbol;
                    setSelectedArchive(null);
                    void startDebate(sym);
                  }}
                >
                  <Play className="h-3 w-3" />
                  重新发起推演
                </Button>
                <button
                  type="button"
                  onClick={() => setSelectedArchive(null)}
                  className="rounded p-1 text-muted hover:bg-raised hover:text-fg-strong"
                  aria-label="关闭历史研报回看"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="num grid grid-cols-2 gap-px border-b border-line bg-line text-xs sm:grid-cols-5">
              <div className="bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">
                  研判基准价
                  {(selectedArchive.anchor_trade_date || selectedArchive.trade_date) && (
                    <span className="ml-1 opacity-75">
                      ({(selectedArchive.anchor_trade_date || selectedArchive.trade_date).slice(5)})
                    </span>
                  )}
                </div>
                <div className="mt-0.5 font-semibold text-fg-strong">
                  ¥{selectedArchive.base_price.toFixed(2)}
                </div>
              </div>
              <div className="bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">最新价 / 复权累计</div>
                <div className={`mt-0.5 font-semibold ${trendClass(selectedArchive.ret_since_report_pct)}`}>
                  {selectedArchive.current_price != null
                    ? `¥${selectedArchive.current_price.toFixed(2)}`
                    : "—"}{" "}
                  {selectedArchive.ret_since_report_pct != null
                    ? `(${formatPct(selectedArchive.ret_since_report_pct)})`
                    : ""}
                </div>
              </div>
              <div className="bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">
                  T+3 真实收益
                  {selectedArchive.t3_date && (
                    <span className="ml-1 opacity-75">({selectedArchive.t3_date.slice(5)})</span>
                  )}
                </div>
                <div className={`mt-0.5 font-semibold ${trendClass(selectedArchive.ret_t3)}`}>
                  {selectedArchive.ret_t3 != null ? formatPct(selectedArchive.ret_t3) : "待兑现"}
                </div>
              </div>
              <div className="bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">
                  T+5 真实收益
                  {selectedArchive.t5_date && (
                    <span className="ml-1 opacity-75">({selectedArchive.t5_date.slice(5)})</span>
                  )}
                </div>
                <div className={`mt-0.5 font-semibold ${trendClass(selectedArchive.ret_t5)}`}>
                  {selectedArchive.ret_t5 != null ? formatPct(selectedArchive.ret_t5) : "待兑现"}
                </div>
              </div>
              <div className="bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">
                  T+10 真实收益
                  {selectedArchive.t10_date && (
                    <span className="ml-1 opacity-75">({selectedArchive.t10_date.slice(5)})</span>
                  )}
                </div>
                <div className={`mt-0.5 font-semibold ${trendClass(selectedArchive.ret_t10)}`}>
                  {selectedArchive.ret_t10 != null ? formatPct(selectedArchive.ret_t10) : "待兑现"}
                </div>
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto bg-panel p-4">
              {selectedArchive.report_md ? (
                <MarkdownLite text={selectedArchive.report_md} />
              ) : (
                <div className="py-8 text-center text-xs text-faint">
                  该历史归档暂未保存完整 Markdown 正文（仅记录终审定性与 T+N 校准价格）。
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </>);
}
