import { useMemo, useState } from "react";
import { api } from "../../lib/api";
import { buildApiUrl } from "../../lib/env";
import { toast } from "../../stores/toast";
import type {
  DataToolBatchInvokeResponse,
  FuyaoMcpProbeResponse,
  McpStatusResponse,
  McpToolCatalogItem,
} from "../../types/market";

const EXAMPLE_SYMBOL = "688981.SH";

function exampleSymbol(value: string): string {
  return value.trim() || EXAMPLE_SYMBOL;
}

function apiEndpoint(path: string): string {
  return new URL(buildApiUrl(path), window.location.origin).href;
}

const TOOL_CATEGORY_LABELS: Record<string, string> = {
  ALL: "全部",
  market: "市场全景",
  stock: "个股深度",
  short_term: "连板短线",
  intraday: "盘中策略",
  macro: "全球宏观与融合",
  research: "国内宽基与期权",
  news: "消息催化",
  screener: "策略选股",
  portfolio: "自选持仓",
  review: "复盘研报",
  system: "系统治理",
  external: "外部扩展",
};

interface DebugOutput {
  channel: "REST" | "MCP_TOOL" | "MCP_RESOURCE" | "REST_BATCH";
  endpoint: string;
  title: string;
  ok: boolean;
  durationMs: number;
  summary: string;
  payload: unknown;
  batch?: DataToolBatchInvokeResponse;
}

interface OpenApiCenterPanelProps {
  activeSymbol: string;
  mcpStatus?: McpStatusResponse;
  loading?: boolean;
  onRefresh: () => void;
}

function buildDefaultArgs(
  inputSchema: Record<string, unknown> | undefined,
  activeSymbol: string
): Record<string, unknown> {
  const sym = exampleSymbol(activeSymbol);
  const reqFields = Array.isArray(inputSchema?.required)
    ? (inputSchema.required as string[])
    : [];
  const props =
    inputSchema && typeof inputSchema.properties === "object" && inputSchema.properties !== null
      ? (inputSchema.properties as Record<string, Record<string, unknown>>)
      : {};
  const args: Record<string, unknown> = {};

  for (const field of reqFields) {
    if (field === "symbols") args[field] = [sym];
    else if (field === "symbol") args[field] = sym;
    else if (props[field]?.default !== undefined) args[field] = props[field].default;
    else if (field === "query" || field === "keyword") args[field] = sym.split(".")[0];
    else if (field === "page") args[field] = "sentiment";
    else if (field === "entry_price") args[field] = 100;
    else if (field === "stop_loss_price") args[field] = 93;
    else if (field === "strategy_id") args[field] = "trend_momentum";
    else if (props[field]?.type === "integer" || props[field]?.type === "number") args[field] = 10;
    else if (props[field]?.type === "boolean") args[field] = true;
    else args[field] = "";
  }
  return args;
}

export { TOOL_CATEGORY_LABELS, type DebugOutput, type OpenApiCenterPanelProps, buildDefaultArgs };

export function useOpenApiCenterPanelState({
  activeSymbol: selectedSymbol,
  mcpStatus,
  loading = false,
  onRefresh,
}: OpenApiCenterPanelProps) {
  const activeSymbol = exampleSymbol(selectedSymbol);
  const [toolCatFilter, setToolCatFilter] = useState("ALL");
  const [toolKeyword, setToolKeyword] = useState("");
  const [protocolMode, setProtocolMode] = useState<"rest" | "mcp">("rest");
  const [integrationTab, setIntegrationTab] = useState<"http" | "stdio" | "rest" | "curl">("http");

  const [editingTool, setEditingTool] = useState<McpToolCatalogItem | null>(null);
  const [argsDraft, setArgsDraft] = useState("{}");
  const [argsError, setArgsError] = useState("");

  const [busyKey, setBusyKey] = useState("");
  const [debugOutput, setDebugOutput] = useState<DebugOutput | null>(null);
  const [fuyaoProbe, setFuyaoProbe] = useState<FuyaoMcpProbeResponse | null>(null);

  const tools = mcpStatus?.tools || [];
  const dsSummary = mcpStatus?.data_sources_summary;
  const runtime = mcpStatus?.tool_runtime;
  const fuyaoLocal = mcpStatus?.fuyao_mcp;

  const filteredTools = useMemo(() => {
    const kw = toolKeyword.trim().toLowerCase();
    return tools.filter((t) => {
      if (toolCatFilter !== "ALL" && (t.category || "market") !== toolCatFilter) {
        return false;
      }
      if (!kw) return true;
      return `${t.name} ${t.label || ""} ${t.description} ${(t.tags || []).join(" ")}`
        .toLowerCase()
        .includes(kw);
    });
  }, [tools, toolCatFilter, toolKeyword]);

  const curlSnippet = useMemo(() => {
    const restBase = mcpStatus?.tools_rest_endpoint || apiEndpoint("/api/v1/tools");
    const rpcUrl = mcpStatus?.rpc_endpoint || apiEndpoint("/api/v1/mcp/rpc");
    const authLine = mcpStatus?.auth_required
      ? `  -H "Authorization: Bearer <YOUR_ALPHAPULSE_API_KEY>" \\\n`
      : "";
    return [
      `# 1) Open REST 单工具调用`,
      `curl -X POST "${restBase}/get_spot_quote/invoke" \\`,
      `  -H "Content-Type: application/json" \\`,
      ...(authLine ? [authLine.trimEnd()] : []),
      `  -d '{"arguments":{"symbols":["${activeSymbol}"]}}'`,
      ``,
      `# 2) 标准 MCP JSON-RPC 2.0 (tools/call)`,
      `curl -X POST "${rpcUrl}" \\`,
      `  -H "Content-Type: application/json" \\`,
      ...(authLine ? [authLine.trimEnd()] : []),
      `  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_system_overview","arguments":{}}}'`,
    ].join("\n");
  }, [activeSymbol, mcpStatus]);

  const snippetText = useMemo(() => {
    if (!mcpStatus) return "加载中…";
    if (integrationTab === "curl") return curlSnippet;
    const obj =
      integrationTab === "stdio"
        ? mcpStatus.stdio_snippet || mcpStatus.client_snippet
        : integrationTab === "rest"
          ? mcpStatus.rest_examples || {}
          : mcpStatus.client_snippet;
    return JSON.stringify(obj, null, 2);
  }, [curlSnippet, integrationTab, mcpStatus]);

  const handleCopy = (text: string, label: string) => {
    navigator.clipboard
      ?.writeText(text)
      .then(() => toast.ok(`${label}已复制到剪贴板`))
      .catch(() => toast.error("复制失败"));
  };

  const openToolEditor = (tool: McpToolCatalogItem) => {
    setEditingTool(tool);
    setArgsError("");
    const defaults = buildDefaultArgs(tool.inputSchema, activeSymbol);
    setArgsDraft(JSON.stringify(defaults, null, 2));
  };

  const runTool = async (
    tool: McpToolCatalogItem,
    explicitArgs?: Record<string, unknown>,
    explicitProtocol?: "rest" | "mcp"
  ) => {
    const channel = explicitProtocol || protocolMode;
    const args = explicitArgs ?? buildDefaultArgs(tool.inputSchema, activeSymbol);
    setBusyKey(`tool:${tool.name}`);
    const t0 = performance.now();
    try {
      if (channel === "rest") {
        const res = await api.invokeDataTool(tool.name, args);
        setDebugOutput({
          channel: "REST",
          endpoint: `POST /api/v1/tools/${tool.name}/invoke`,
          title: `${res.label || tool.name} (${tool.name})`,
          ok: res.ok,
          durationMs: res.duration_ms,
          summary: res.summary || res.error || "",
          payload: res.ok ? res.data : { error: res.error },
        });
        if (res.ok) toast.ok(`Open REST 试调成功 · ${res.label} (${res.duration_ms}ms)`);
        else toast.warn(res.error || "工具返回异常");
      } else {
        const rpc = await api.callMcpJsonRpc({
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/call",
          params: { name: tool.name, arguments: args },
        });
        const elapsed = Math.round(performance.now() - t0);
        if (rpc.error) {
          setDebugOutput({
            channel: "MCP_TOOL",
            endpoint: "POST /api/v1/mcp/rpc [tools/call]",
            title: `${tool.label || tool.name} (${tool.name})`,
            ok: false,
            durationMs: elapsed,
            summary: `JSON-RPC ${rpc.error.code}: ${rpc.error.message}`,
            payload: rpc.error,
          });
          toast.warn(rpc.error.message);
        } else {
          const resultObj = rpc.result || {};
          const isError = Boolean(resultObj.isError);
          const meta = (resultObj.meta || {}) as Record<string, unknown>;
          const structured = resultObj.structuredContent ?? resultObj.content ?? resultObj;
          const serverMs = typeof meta.duration_ms === "number" ? meta.duration_ms : elapsed;
          const summary =
            typeof meta.summary === "string" && meta.summary
              ? meta.summary
              : isError
                ? "MCP 工具返回错误状态"
                : `MCP JSON-RPC 2.0 调用成功（前端耗时 ${elapsed}ms）`;
          setDebugOutput({
            channel: "MCP_TOOL",
            endpoint: "POST /api/v1/mcp/rpc [tools/call]",
            title: `${tool.label || tool.name} (${tool.name})`,
            ok: !isError,
            durationMs: serverMs,
            summary,
            payload: structured,
          });
          if (!isError) toast.ok(`MCP RPC 试调成功 · ${tool.label || tool.name} (${serverMs}ms)`);
          else toast.warn("MCP 工具执行返回错误");
        }
      }
      onRefresh();
    } catch (err) {
      const msg = (err as Error).message || "工具试调失败";
      setDebugOutput({
        channel: channel === "rest" ? "REST" : "MCP_TOOL",
        endpoint:
          channel === "rest"
            ? `POST /api/v1/tools/${tool.name}/invoke`
            : "POST /api/v1/mcp/rpc [tools/call]",
        title: `${tool.label || tool.name} (${tool.name})`,
        ok: false,
        durationMs: Math.round(performance.now() - t0),
        summary: msg,
        payload: { error: msg },
      });
      toast.error(msg);
    } finally {
      setBusyKey("");
    }
  };

  const runEditedTool = async (channel: "rest" | "mcp") => {
    if (!editingTool) return;
    let parsed: Record<string, unknown>;
    try {
      const raw = JSON.parse(argsDraft || "{}");
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        setArgsError(`参数必须是合法 JSON 对象（例如 {"symbol": "${activeSymbol}"}）`);
        return;
      }
      parsed = raw as Record<string, unknown>;
      setArgsError("");
    } catch (err) {
      setArgsError(`JSON 语法错误: ${(err as Error).message}`);
      return;
    }
    await runTool(editingTool, parsed, channel);
  };

  const runReadResource = async (uri: string, label: string) => {
    setBusyKey(`res:${uri}`);
    const t0 = performance.now();
    try {
      const rpc = await api.callMcpJsonRpc({
        jsonrpc: "2.0",
        id: Date.now(),
        method: "resources/read",
        params: { uri },
      });
      const elapsed = Math.round(performance.now() - t0);
      if (rpc.error) {
        setDebugOutput({
          channel: "MCP_RESOURCE",
          endpoint: "POST /api/v1/mcp/rpc [resources/read]",
          title: `${label} · ${uri}`,
          ok: false,
          durationMs: elapsed,
          summary: `JSON-RPC ${rpc.error.code}: ${rpc.error.message}`,
          payload: rpc.error,
        });
        toast.warn(rpc.error.message);
      } else {
        const contents = (rpc.result?.contents || []) as Array<{ text?: string }>;
        let parsedPayload: unknown = rpc.result;
        if (contents[0]?.text) {
          try {
            parsedPayload = JSON.parse(contents[0].text);
          } catch {
            parsedPayload = contents[0].text;
          }
        }
        setDebugOutput({
          channel: "MCP_RESOURCE",
          endpoint: "POST /api/v1/mcp/rpc [resources/read]",
          title: `${label} · ${uri}`,
          ok: true,
          durationMs: elapsed,
          summary: `MCP Resource 读取成功 (${elapsed}ms)`,
          payload: parsedPayload,
        });
        toast.ok(`MCP 资源直读成功 · ${label} (${elapsed}ms)`);
      }
      onRefresh();
    } catch (err) {
      toast.error((err as Error).message || "MCP 资源读取失败");
    } finally {
      setBusyKey("");
    }
  };

  const runBatchRegression = async () => {
    const sym = activeSymbol;
    setBusyKey("batch");
    const t0 = performance.now();
    try {
      const res = await api.invokeDataToolsBatch(
        [
          { tool: "get_system_overview", arguments: {} },
          { tool: "get_spot_quote", arguments: { symbols: [sym] } },
          { tool: "get_market_overview", arguments: {} },
        ],
        6
      );
      const elapsed = Math.round(performance.now() - t0);
      setDebugOutput({
        channel: "REST_BATCH",
        endpoint: "POST /api/v1/tools/batch (3 路并发)",
        title: `Open REST 批量并发回归 (${sym})`,
        ok: res.failed_count === 0,
        durationMs: elapsed,
        summary: `成功 ${res.ok_count}/${res.total} 项 · 并发总耗时 ${elapsed}ms`,
        payload: res,
        batch: res,
      });
      if (res.failed_count === 0) {
        toast.ok(`Open REST 批量回归全通 (${res.ok_count}/${res.total} · ${elapsed}ms)`);
      } else {
        toast.warn(`批量回归完成：成功 ${res.ok_count}/${res.total}`);
      }
      onRefresh();
    } catch (err) {
      toast.error((err as Error).message || "批量回归调用失败");
    } finally {
      setBusyKey("");
    }
  };

  const handleProbeFuyao = async (forceRefresh = true) => {
    setBusyKey("fuyao");
    try {
      const res = await api.probeFuyaoMcp(forceRefresh);
      setFuyaoProbe(res);
      if (res.online) toast.ok(`同花顺·扶摇 MCP 六域连通 (${res.total_duration_ms ?? 0}ms)`);
      else toast.warn(res.message);
      onRefresh();
    } catch (err) {
      toast.error((err as Error).message || "扶摇 MCP 探测失败");
    } finally {
      setBusyKey("");
    }
  };
  return { activeSymbol, mcpStatus, loading, onRefresh, toolCatFilter, setToolCatFilter, toolKeyword,
    setToolKeyword, protocolMode, setProtocolMode, integrationTab, setIntegrationTab, editingTool,
    setEditingTool, argsDraft, setArgsDraft, argsError, setArgsError, busyKey, debugOutput,
    setDebugOutput, fuyaoProbe, tools, dsSummary, runtime, fuyaoLocal, filteredTools, snippetText,
    handleCopy, openToolEditor, runTool, runEditedTool, runReadResource, runBatchRegression,
    handleProbeFuyao,
  } as const;
}
