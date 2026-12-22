/**
 * 华尔街全球宏观 AI 投委会（Macro IC · 7 节点流式多空辩论面板）：
 * - 第一阶段：4 位宏观专职分析师并发拆解（流动性管道 / 央行利率 / 周期信用 / 跨境资金配置）；
 * - 第二阶段：Risk-On 进攻派 vs 尾部风险风控官多空交锋；
 * - 第三阶段：全球宏观首席策略官（Global CIO）签发结构化配置策略书，支持 Markdown 一键导出。
 */

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  Download,
  History,
  Loader2,
  Play,
  ShieldAlert,
  Sparkles,
  Square,
  Trash2,
  TrendingUp,
} from "lucide-react";
import { api, streamGlobalMacroICDebate } from "../../lib/api";
import { downloadTextFile } from "../../lib/exportDoc";
import { toast } from "../../stores/toast";
import type { MacroICAgentReport, MacroICArchivedSummary } from "../../types/globalMacro";
import { MarkdownLite } from "../ui/MarkdownLite";
import { Button, Input, Panel, Segmented } from "../ui/primitives";

const PRESET_QUESTIONS = [
  "剖析当前美元流动性与美债实际利率走势，对美股科技、港股恒生科技与 A 股风格的资金流向传导",
  "当前全球处于桥水增长-通胀哪一象限？大类资产（股市/黄金/长债/商品）如何构建防风险组合？",
  "排查信用利差 HY OAS、萨姆规则与汇率波动，当前全球股市最核心的尾部黑天鹅风险与证伪红线是什么？",
];

function stanceBadgeClass(stance?: string): string {
  if (stance === "bullish") return "border-up/40 bg-up/15 text-up";
  if (stance === "avoid") return "border-down/40 bg-down/15 text-down";
  return "border-accent/40 bg-accent/15 text-accent";
}

export function MacroICDebatePanel() {
  const queryClient = useQueryClient();
  const [focusQuestion, setFocusQuestion] = useState("");
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");
  const [useLlm, setUseLlm] = useState(true);
  const [running, setRunning] = useState(false);
  const [showArchive, setShowArchive] = useState(false);
  const [activeReportId, setActiveReportId] = useState<number | null>(null);
  const [loadingArchiveId, setLoadingArchiveId] = useState<number | null>(null);
  const [deletingArchiveId, setDeletingArchiveId] = useState<number | null>(null);
  const [stageMsg, setStageMsg] = useState("");
  const [reports, setReports] = useState<MacroICAgentReport[]>([]);
  const [doneMeta, setDoneMeta] = useState<{
    as_of: string;
    report_id?: number | null;
    verdict: string;
    stance: string;
    confidence: number | null;
    mode: string;
  } | null>(null);

  const archiveQuery = useQuery({
    queryKey: ["global-macro-ic-reports"],
    queryFn: ({ signal }) => api.listGlobalMacroICReports(20, { signal }),
    staleTime: 60_000,
    retry: 0,
  });
  const archivedItems: MacroICArchivedSummary[] = archiveQuery.data?.items ?? [];

  const abortRef = useRef<AbortController | null>(null);
  const archiveAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      archiveAbortRef.current?.abort();
    };
  }, []);

  const handleStart = async () => {
    abortRef.current?.abort();
    archiveAbortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setRunning(true);
    setReports([]);
    setDoneMeta(null);
    setStageMsg("正在启动 7 节点华尔街全球宏观投委会...");

    try {
      await streamGlobalMacroICDebate(
        { focus_question: focusQuestion.trim(), tier, use_llm: useLlm },
        {
          onStage: (_stage, msg) => {
            if (ctrl.signal.aborted || abortRef.current !== ctrl) return;
            setStageMsg(msg);
          },
          onAgentReport: (rep) => {
            if (ctrl.signal.aborted || abortRef.current !== ctrl) return;
            setReports((prev) => {
              const idx = prev.findIndex((p) => p.role_id === rep.role_id);
              if (idx >= 0) {
                const copy = [...prev];
                copy[idx] = rep;
                return copy;
              }
              return [...prev, rep];
            });
          },
          onDone: (meta) => {
            if (ctrl.signal.aborted || abortRef.current !== ctrl) return;
            setDoneMeta(meta);
            setActiveReportId(meta.report_id ?? null);
            setStageMsg(
              `投委会决议已完成并自动归档（${meta.as_of} · 模式 ${
                meta.mode === "llm" ? "大模型深度推演" : "确定性量化合成"
              }）`
            );
            void queryClient.invalidateQueries({ queryKey: ["global-macro-ic-reports"] });
          },
          onError: (msg) => {
            if (ctrl.signal.aborted || abortRef.current !== ctrl) return;
            toast.error(msg);
            setStageMsg(`推演异常：${msg}`);
          },
        },
        ctrl.signal
      );
    } finally {
      if (abortRef.current === ctrl) {
        setRunning(false);
      }
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setRunning(false);
    setStageMsg("已手动中止全球宏观投委会推演");
  };

  const handleExport = () => {
    if (reports.length === 0) return;
    const chunks = [
      `# AlphaPulse 华尔街全球宏观 AI 投委会策略纪要`,
      doneMeta ? `> 生成时间：${doneMeta.as_of} · 综合定性：**${doneMeta.verdict}**` : "",
      focusQuestion.trim() ? `> 焦点议题：${focusQuestion.trim()}` : "",
      "",
      ...reports.map((r) => `## ${r.role_name}\n\n${r.content}\n`),
    ].filter(Boolean);
    downloadTextFile(
      `global_macro_ic_${(doneMeta?.as_of || new Date().toISOString()).slice(0, 10)}.md`,
      chunks.join("\n")
    );
    toast.ok("已导出全球宏观投委会 Markdown 策略纪要");
  };

  const handleLoadArchive = async (reportId: number) => {
    abortRef.current?.abort();
    setRunning(false);
    archiveAbortRef.current?.abort();
    const aCtrl = new AbortController();
    archiveAbortRef.current = aCtrl;
    setLoadingArchiveId(reportId);
    try {
      const detail = await api.getGlobalMacroICReport(reportId, { signal: aCtrl.signal });
      if (aCtrl.signal.aborted || archiveAbortRef.current !== aCtrl) return;
      setFocusQuestion(detail.focus_question || "");
      setReports(detail.nodes || []);
      setActiveReportId(detail.id);
      setDoneMeta({
        as_of: detail.as_of,
        report_id: detail.id,
        verdict: detail.verdict,
        stance: detail.stance,
        confidence: detail.confidence,
        mode: detail.engine_mode,
      });
      setStageMsg(`已载入历史归档策略书 #${detail.id}（${detail.as_of}）`);
    } catch (err) {
      if (!aCtrl.signal.aborted) {
        toast.error(err instanceof Error ? err.message : "载入历史策略书失败");
      }
    } finally {
      if (archiveAbortRef.current === aCtrl) {
        setLoadingArchiveId(null);
      }
    }
  };

  const handleDeleteArchive = async (e: React.MouseEvent, reportId: number) => {
    e.stopPropagation();
    if (deletingArchiveId !== null) return;
    setDeletingArchiveId(reportId);
    try {
      await api.deleteGlobalMacroICReport(reportId);
      if (activeReportId === reportId) {
        setActiveReportId(null);
      }
      toast.ok(`已删除归档策略书 #${reportId}`);
      await queryClient.invalidateQueries({ queryKey: ["global-macro-ic-reports"] });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "删除归档失败");
    } finally {
      setDeletingArchiveId(null);
    }
  };

  const analysts = reports.filter((r) => r.phase === "analyst");
  const debaters = reports.filter((r) => r.phase === "debate");
  const verdict = reports.find((r) => r.phase === "verdict");

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <Bot className="h-3.5 w-3.5 text-accent" />
          华尔街全球宏观 AI 投委会（7 节点多空辩论）
        </span>
      }
      meta="4 专职宏观策略师 → Risk-On vs 尾部风控交锋 → Global CIO 终审策略书（无 LLM Key 自动无缝量化合成）"
      actions={
        <div className="flex items-center gap-1.5">
          <Button size="sm" onClick={() => setShowArchive((v) => !v)}>
            <History className="h-3.5 w-3.5" />
            历史归档 ({archivedItems.length})
          </Button>
          {reports.length > 0 && (
            <Button size="sm" onClick={handleExport}>
              <Download className="h-3.5 w-3.5" />
              导出策略书
            </Button>
          )}
        </div>
      }
    >
      <div className="space-y-3 p-3">
        {/* 历史策略书归档列表 */}
        {showArchive && (
          <div className="rounded-[3px] border border-line bg-canvas p-2.5">
            <div className="mb-2 flex items-center justify-between text-xs">
              <span className="font-semibold text-fg-strong">已归档全球宏观 AI 投委会历史策略书</span>
              <span className="text-2xs text-faint">点击任意记录回看完整 7 节点与导出 Markdown</span>
            </div>
            {archivedItems.length === 0 ? (
              <div className="py-3 text-center text-2xs text-faint">
                暂无归档记录；点击「召开投委会」完成后将自动归档入库。
              </div>
            ) : (
              <div className="max-h-[210px] space-y-1.5 overflow-y-auto">
                {archivedItems.map((item) => (
                  <div
                    key={item.id}
                    onClick={() => void handleLoadArchive(item.id)}
                    className={`flex cursor-pointer flex-wrap items-center justify-between gap-2 rounded-[3px] border px-2.5 py-1.5 text-xs transition-colors hover:border-accent ${
                      activeReportId === item.id ? "border-accent bg-accent/10" : "border-line bg-panel"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="num text-2xs text-faint">#{item.id}</span>
                        <span className="num text-2xs text-muted">{item.as_of}</span>
                        <span
                          className={`rounded-[2px] border px-1.5 py-0.5 text-[10px] font-medium ${stanceBadgeClass(item.stance)}`}
                        >
                          {item.verdict || "中性均衡"}
                        </span>
                        {item.quadrant_label && (
                          <span className="text-2xs text-faint">{item.quadrant_label.split("（")[0]}</span>
                        )}
                      </div>
                      {item.focus_question && (
                        <div className="mt-0.5 truncate text-2xs text-muted">{item.focus_question}</div>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      {loadingArchiveId === item.id && <Loader2 className="h-3 w-3 animate-spin text-accent" />}
                      <span className="text-2xs text-faint">
                        {item.engine_mode === "llm" ? "LLM" : "量化"}
                      </span>
                      <button
                        type="button"
                        onClick={(e) => void handleDeleteArchive(e, item.id)}
                        className="rounded p-1 text-faint hover:bg-raised hover:text-danger"
                        title="删除该归档策略书"
                        aria-label={`删除归档 #${item.id}`}
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {/* 控制栏 */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="min-w-[260px] flex-1">
            <Input
              value={focusQuestion}
              onChange={(e) => setFocusQuestion(e.target.value)}
              placeholder="可选：输入你关心的全球宏观议题（留空则执行全景投委会例会）..."
            />
          </div>
          <Segmented
            value={useLlm ? tier : "quant"}
            onChange={(val) => {
              if (val === "quant") {
                setUseLlm(false);
              } else {
                setUseLlm(true);
                setTier(val as "default" | "fast" | "reasoning");
              }
            }}
            options={[
              { value: "default", label: "主力大模型" },
              { value: "reasoning", label: "深度推理" },
              { value: "quant", label: "极速纯量化" },
            ]}
          />
          {running ? (
            <Button variant="danger" size="sm" onClick={handleStop}>
              <Square className="h-3.5 w-3.5" />
              中止
            </Button>
          ) : (
            <Button variant="primary" size="sm" onClick={() => void handleStart()}>
              <Play className="h-3.5 w-3.5" />
              召开投委会
            </Button>
          )}
        </div>

        {/* 快捷议题胶囊 */}
        <div className="flex flex-wrap gap-1.5">
          {PRESET_QUESTIONS.map((q, idx) => (
            <button
              key={idx}
              type="button"
              onClick={() => setFocusQuestion(q)}
              className="rounded-[2px] border border-line bg-canvas px-2 py-1 text-left text-2xs text-muted transition-colors hover:border-accent hover:text-fg-strong"
            >
              <Sparkles className="mr-1 inline h-3 w-3 text-accent" />
              {q}
            </button>
          ))}
        </div>

        {/* 实时阶段进度 */}
        {(running || stageMsg) && (
          <div className="flex items-center justify-between gap-2 rounded-[3px] border border-line bg-canvas px-3 py-1.5 text-xs">
            <span className="inline-flex items-center gap-2 text-fg">
              {running && <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />}
              <span>{stageMsg}</span>
            </span>
            {doneMeta && (
              <span
                className={`rounded-[2px] border px-2 py-0.5 text-2xs font-medium ${stanceBadgeClass(doneMeta.stance)}`}
              >
                {doneMeta.verdict}
                {doneMeta.confidence != null ? ` · 置信度 ${doneMeta.confidence}%` : ""}
              </span>
            )}
          </div>
        )}

        {/* 阶段三：CIO 终审策略书（置顶突出展示） */}
        {verdict && (
          <div className="rounded-[3px] border border-accent/40 bg-canvas p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-line pb-2">
              <span className="text-xs font-semibold text-fg-strong">{verdict.role_name}</span>
              <span className="text-2xs text-faint">
                引擎：{verdict.mode === "llm" ? "LLM 深度合成" : "确定性量化规则"}
              </span>
            </div>
            <div className="text-xs leading-relaxed text-fg">
              <MarkdownLite text={verdict.content} />
            </div>
          </div>
        )}

        {/* 阶段二：多空对抗交锋 */}
        {debaters.length > 0 && (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {debaters.map((d) => {
              const isBull = d.role_id === "macro_bull";
              return (
                <div
                  key={d.role_id}
                  className={`rounded-[3px] border bg-canvas p-3 ${
                    isBull ? "border-up/35" : "border-down/35"
                  }`}
                >
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <span
                      className={`inline-flex items-center gap-1.5 text-xs font-semibold ${
                        isBull ? "text-up" : "text-down"
                      }`}
                    >
                      {isBull ? (
                        <TrendingUp className="h-3.5 w-3.5" />
                      ) : (
                        <ShieldAlert className="h-3.5 w-3.5" />
                      )}
                      {d.role_name}
                    </span>
                    <span className="text-2xs text-faint">{d.mode === "llm" ? "LLM" : "量化"}</span>
                  </div>
                  <div className="text-xs leading-relaxed text-fg">
                    <MarkdownLite text={d.content} />
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* 阶段一：4 位专职宏观分析师并发纪要 */}
        {analysts.length > 0 && (
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
            {analysts.map((a) => (
              <div key={a.role_id} className="rounded-[3px] border border-line bg-canvas p-2.5">
                <div className="mb-1 flex items-center justify-between text-xs">
                  <span className="font-semibold text-fg-strong">{a.role_name}</span>
                  <span className="text-2xs text-faint">{a.mode === "llm" ? "LLM" : "量化"}</span>
                </div>
                <div className="text-xs leading-relaxed text-fg">
                  <MarkdownLite text={a.content} />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </Panel>
  );
}
