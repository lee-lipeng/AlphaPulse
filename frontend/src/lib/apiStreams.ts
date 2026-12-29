import { consumeSSEStream } from "./sse";
import type {
  AgentReportEvent,
  CopilotActionCardData,
  CopilotDynamicGroupSavedCardData,
  CopilotSavedStrategyCardData,
  DebateDossierMeta,
} from "../types/market";
import type { CopilotProposalCardData } from "../types/evolution";
import type { MacroICAgentReport } from "../types/globalMacro";



/**
 * 消费 SSE 流式 AI 个股诊股事件（统一健壮 consumeSSEStream）。
 */
export async function streamStockDiagnosis(
  params: { symbol: string; question?: string; tier?: "default" | "fast" | "reasoning" },
  handlers: {
    onMeta?: (meta: { model: string; gateway_mode: string; provenance: Record<string, string> }) => void;
    onDelta: (chunk: string) => void;
    onDone?: () => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/ai/diagnose/stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("AI 诊股流意外断开，输出可能未完整"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "meta" && handlers.onMeta) {
        handlers.onMeta({
          model: String(evt.model || ""),
          gateway_mode: String(evt.gateway_mode || ""),
          provenance: (evt.provenance as Record<string, string>) || {},
        });
      } else if (t === "delta" && evt.content) {
        handlers.onDelta(String(evt.content));
      } else if (t === "error") {
        handlers.onError(String(evt.message || "AI 分析流中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone();
      }
    },
  });
}

/**
 * 消费 SSE 流式每日 AI 复盘生成事件。
 */
export async function streamDailyReviewAI(
  params: { trade_date?: string; tier?: "default" | "fast" | "reasoning" },
  handlers: {
    onMeta?: (meta: { model: string; gateway_mode: string; trade_date: string }) => void;
    onDelta: (chunk: string) => void;
    onDone?: () => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/short-term/review/ai-stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("AI 复盘流意外断开，输出可能未完整"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "meta" && handlers.onMeta) {
        handlers.onMeta({
          model: String(evt.model || ""),
          gateway_mode: String(evt.gateway_mode || ""),
          trade_date: String(evt.trade_date || ""),
        });
      } else if (t === "delta" && evt.content) {
        handlers.onDelta(String(evt.content));
      } else if (t === "error") {
        handlers.onError(String(evt.message || "AI 复盘流中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone();
      }
    },
  });
}

/**
 * 消费 Phase 4 多智能体 7 节点多空辩论 SSE 流。
 */
export async function streamMultiAgentDebate(
  params: { symbol: string; tier?: "default" | "fast" | "reasoning"; use_llm?: boolean },
  handlers: {
    onStage?: (stage: string, message: string) => void;
    onDossier?: (meta: DebateDossierMeta) => void;
    onReport: (report: AgentReportEvent) => void;
    onDone?: (engineMode: string) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/agents/debate/stream",
    body: params,
    signal,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("多角色辩论流意外断开，部分节点报告未完成"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "stage" && handlers.onStage) {
        handlers.onStage(String(evt.stage || ""), String(evt.message || ""));
      } else if (t === "dossier" && handlers.onDossier) {
        handlers.onDossier(evt as unknown as DebateDossierMeta);
      } else if (t === "agent_report") {
        handlers.onReport(evt as unknown as AgentReportEvent);
      } else if (t === "error") {
        handlers.onError(String(evt.message || "多角色辩论流中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone(String(evt.engine_mode || "quant"));
      }
    },
  });
}

/**
 * 消费 Phase 4 全局上下文 + 全数据工具调用 AI Copilot 副驾驶 SSE 流。
 */
export async function streamCopilotChat(
  params: {
    question: string;
    page_context: string;
    focus_symbol?: string;
    tier?: "default" | "fast" | "reasoning";
    history?: Array<{ role: "user" | "assistant"; content: string }>;
    page_state?: Record<string, unknown>;
    enable_tools?: boolean;
    run_id?: string;
    continue_from?: string;
    cached_tool_context?: Array<{ tool: string; label?: string; summary?: string }>;
  },
  handlers: {
    onMeta?: (meta: {
      run_id?: string;
      model: string;
      gateway_mode: string;
      tool_mode: string;
      available_tools: number;
      page_id: string;
      page_label: string;
    }) => void;
    onStatus?: (ev: { phase: string; round?: number; message: string }) => void;
    onReasoning?: (chunk: string) => void;
    onSteerApplied?: (message: string) => void;
    onToolStart?: (ev: {
      call_id: string;
      tool: string;
      label: string;
      arguments?: Record<string, unknown>;
    }) => void;
    onToolResult?: (ev: {
      call_id: string;
      tool: string;
      label: string;
      ok: boolean;
      duration_ms: number;
      summary?: string;
      error?: string;
    }) => void;
    onProposalCard?: (card: CopilotProposalCardData) => void;
    onActionCard?: (card: CopilotActionCardData) => void;
    onStrategySaved?: (strategy: CopilotSavedStrategyCardData) => void;
    onDynamicGroupSaved?: (group: CopilotDynamicGroupSavedCardData) => void;
    onDelta: (chunk: string) => void;
    onDone?: (info?: {
      run_id?: string;
      mode?: string;
      stopped?: boolean;
      finish_reason?: string;
      tool_calls_count?: number;
      used_tools?: string[];
    }) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/agents/copilot/stream",
    body: params,
    signal,
    idleTimeoutMs: 120_000,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("Copilot 流式连接意外中断"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "meta" && handlers.onMeta) {
        handlers.onMeta({
          run_id: evt.run_id ? String(evt.run_id) : undefined,
          model: String(evt.model || ""),
          gateway_mode: String(evt.gateway_mode || ""),
          tool_mode: String(evt.tool_mode || "function_call"),
          available_tools: Number(evt.available_tools || 0),
          page_id: String(evt.page_id || ""),
          page_label: String(evt.page_label || ""),
        });
      } else if (t === "status" && handlers.onStatus) {
        handlers.onStatus({
          phase: String(evt.phase || "thinking"),
          round: evt.round != null ? Number(evt.round) : undefined,
          message: String(evt.message || ""),
        });
      } else if (t === "reasoning" && evt.content && handlers.onReasoning) {
        handlers.onReasoning(String(evt.content));
      } else if (t === "steer_applied" && evt.message && handlers.onSteerApplied) {
        handlers.onSteerApplied(String(evt.message));
      } else if (t === "tool_start" && handlers.onToolStart) {
        handlers.onToolStart({
          call_id: String(evt.call_id || ""),
          tool: String(evt.tool || ""),
          label: String(evt.label || evt.tool || ""),
          arguments: (evt.arguments as Record<string, unknown>) || {},
        });
      } else if (t === "tool_result" && handlers.onToolResult) {
        handlers.onToolResult({
          call_id: String(evt.call_id || ""),
          tool: String(evt.tool || ""),
          label: String(evt.label || evt.tool || ""),
          ok: Boolean(evt.ok),
          duration_ms: Number(evt.duration_ms || 0),
          summary: evt.summary ? String(evt.summary) : undefined,
          error: evt.error ? String(evt.error) : undefined,
        });
      } else if (t === "proposal_card" && evt.proposal && handlers.onProposalCard) {
        handlers.onProposalCard(evt.proposal as unknown as CopilotProposalCardData);
      } else if (t === "action_card" && evt.card && handlers.onActionCard) {
        handlers.onActionCard(evt.card as unknown as CopilotActionCardData);
      } else if (t === "strategy_saved" && evt.strategy && handlers.onStrategySaved) {
        handlers.onStrategySaved(evt.strategy as unknown as CopilotSavedStrategyCardData);
      } else if (t === "dynamic_group_saved" && evt.group && handlers.onDynamicGroupSaved) {
        handlers.onDynamicGroupSaved(evt.group as unknown as CopilotDynamicGroupSavedCardData);
      } else if (t === "delta" && evt.content) {
        handlers.onDelta(String(evt.content));
      } else if (t === "error") {
        handlers.onError(String(evt.message || "Copilot 响应中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone({
          run_id: evt.run_id ? String(evt.run_id) : undefined,
          mode: evt.mode ? String(evt.mode) : undefined,
          stopped: Boolean(evt.stopped),
          finish_reason: evt.finish_reason ? String(evt.finish_reason) : undefined,
          tool_calls_count:
            evt.tool_calls_count != null ? Number(evt.tool_calls_count) : undefined,
          used_tools: Array.isArray(evt.used_tools) ? (evt.used_tools as string[]) : undefined,
        });
      }
    },
  });
}

/**
 * 消费华尔街全球宏观 AI 投委会（7 节点多空辩论）SSE 流。
 */
export async function streamGlobalMacroICDebate(
  params: {
    focus_question?: string;
    tier?: "default" | "fast" | "reasoning";
    use_llm?: boolean;
  },
  handlers: {
    onStage?: (stage: string, message: string) => void;
    onDossier?: (dossier: Record<string, unknown>) => void;
    onAgentReport?: (report: MacroICAgentReport) => void;
    onDone?: (meta: {
      as_of: string;
      report_id?: number | null;
      verdict: string;
      stance: string;
      confidence: number | null;
      mode: string;
    }) => void;
    onError: (msg: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  await consumeSSEStream({
    path: "/api/v1/global-macro/ic-debate/stream",
    body: params,
    signal,
    idleTimeoutMs: 120_000,
    onError: handlers.onError,
    onUnexpectedClose: () => handlers.onError("全球宏观 AI 投委会流意外断开"),
    onEvent: (evt) => {
      const t = String(evt.type || "");
      if (t === "stage" && handlers.onStage) {
        handlers.onStage(String(evt.stage || ""), String(evt.message || ""));
      } else if (t === "dossier" && handlers.onDossier) {
        handlers.onDossier(evt);
      } else if (t === "agent_report" && handlers.onAgentReport) {
        handlers.onAgentReport({
          phase: (evt.phase as MacroICAgentReport["phase"]) || "analyst",
          role_id: String(evt.role_id || ""),
          role_name: String(evt.role_name || ""),
          mode: String(evt.mode || "quant"),
          content: String(evt.content || ""),
          structured_verdict: evt.structured_verdict as MacroICAgentReport["structured_verdict"],
        });
      } else if (t === "error") {
        handlers.onError(String(evt.message || "全球宏观 AI 投委会推演中断"));
      } else if (t === "done" && handlers.onDone) {
        handlers.onDone({
          as_of: String(evt.as_of || ""),
          report_id: evt.report_id != null ? Number(evt.report_id) : null,
          verdict: String(evt.verdict || ""),
          stance: String(evt.stance || "neutral"),
          confidence: evt.confidence != null ? Number(evt.confidence) : null,
          mode: String(evt.mode || "quant"),
        });
      }
    },
  });
}
