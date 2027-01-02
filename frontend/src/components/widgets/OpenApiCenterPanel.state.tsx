import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../lib/api";
import { TOOL_CATEGORY_LABELS } from "../../lib/dataCatalog";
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

export type CatalogMode = "all" | "rest" | "mcp" | "local";

interface DebugOutput {
  channel: "REST" | "MCP_TOOL" | "MCP_RESOURCE" | "REST_BATCH";
  toolName?: string;
  endpoint: string;
  title: string;
  ok: boolean;
  durationMs: number;
  summary: string;
  payload: unknown;
  batch?: DataToolBatchInvokeResponse;
}

interface SchemaFieldMeta {
  name: string;
  type: string;
  required: boolean;
  description: string;
  defaultValue?: unknown;
  enumValues?: unknown[];
  raw: Record<string, unknown>;
}

interface OpenApiCenterPanelProps {
  activeSymbol: string;
  mcpStatus?: McpStatusResponse;
  loading?: boolean;
  onRefresh: () => void;
}

/** Pydantic 可空字段把类型、枚举与约束放在非 null 分支，说明和默认值留在外层。 */
function fieldSchema(raw: Record<string, unknown> = {}): Record<string, unknown> {
  const choices = raw.anyOf ?? raw.oneOf;
  if (!Array.isArray(choices)) return raw;
  const options = choices.filter((item) => item && typeof item === "object" && item.type !== "null");
  return options.length === 1 ? { ...raw, ...options[0] } : raw;
}

function buildFieldExampleValue(
  field: string,
  raw: Record<string, unknown> | undefined,
  activeSymbol: string
): unknown {
  const schema = fieldSchema(raw);
  if (Array.isArray(schema.examples) && schema.examples.length) return schema.examples[0];
  if (schema.default !== undefined) return schema.default;
  if (schema.const !== undefined) return schema.const;
  if (Array.isArray(schema.enum) && schema.enum.length) return schema.enum[0];
  if (schema.type === "integer" || schema.type === "number") {
    const integer = schema.type === "integer";
    const lower = typeof schema.exclusiveMinimum === "number" ? schema.exclusiveMinimum : -Infinity;
    const upper = typeof schema.exclusiveMaximum === "number" ? schema.exclusiveMaximum : Infinity;
    let min = typeof schema.minimum === "number" ? schema.minimum : -Infinity;
    let max = typeof schema.maximum === "number" ? schema.maximum : Infinity;
    if (integer) {
      min = Math.max(Math.ceil(min), Math.floor(lower) + 1);
      max = Math.min(Math.floor(max), Math.ceil(upper) - 1);
    }
    const value = Math.min(max, Math.max(min, 10));
    if (value <= lower) return lower + Math.min(1, (Math.min(upper, max) - lower) / 2);
    if (value >= upper) return upper - Math.min(1, (upper - Math.max(lower, min)) / 2);
    return value;
  }
  const sym = exampleSymbol(activeSymbol);
  if (field === "symbols") return schema.type === "array" ? [sym] : sym;
  if (field === "symbol") return sym;
  if (field === "query" || field === "keyword") return sym.split(".")[0];
  if (schema.type === "boolean") return true;
  if (schema.type === "array") return [];
  if (schema.type === "object") return {};
  return "";
}

function formatSchemaType(propSchema: Record<string, unknown>): string {
  const baseType = typeof propSchema.type === "string" ? propSchema.type : "any";
  if (baseType === "array") {
    const items =
      typeof propSchema.items === "object" && propSchema.items !== null
        ? (propSchema.items as Record<string, unknown>)
        : null;
    if (items && typeof items.type === "string") {
      return `array<${items.type}>`;
    }
  }
  return baseType;
}

function extractSchemaFields(
  inputSchema: Record<string, unknown> | undefined
): SchemaFieldMeta[] {
  const reqSet = new Set(
    Array.isArray(inputSchema?.required) ? (inputSchema.required as string[]) : []
  );
  const props =
    inputSchema && typeof inputSchema.properties === "object" && inputSchema.properties !== null
      ? (inputSchema.properties as Record<string, Record<string, unknown>>)
      : {};
  const fields: SchemaFieldMeta[] = Object.entries(props).map(([name, schema]) => {
    const raw = fieldSchema(schema);
    return {
      name,
      type: formatSchemaType(raw),
      required: reqSet.has(name),
      description: typeof raw.description === "string" ? raw.description : "",
      defaultValue: raw.default,
      enumValues: Array.isArray(raw.enum) ? raw.enum : undefined,
      raw,
    };
  });
  // 必填字段置顶展示，其余保持 Schema 原始顺序
  return fields.sort((a, b) => Number(b.required) - Number(a.required));
}

function buildDefaultArgs(
  inputSchema: Record<string, unknown> | undefined,
  activeSymbol: string
): Record<string, unknown> {
  const reqFields = Array.isArray(inputSchema?.required)
    ? (inputSchema.required as string[])
    : [];
  const props =
    inputSchema && typeof inputSchema.properties === "object" && inputSchema.properties !== null
      ? (inputSchema.properties as Record<string, Record<string, unknown>>)
      : {};
  const args: Record<string, unknown> = {};

  for (const field of reqFields) {
    args[field] = buildFieldExampleValue(field, props[field], activeSymbol);
  }
  return args;
}

export {
  TOOL_CATEGORY_LABELS,
  type DebugOutput,
  type OpenApiCenterPanelProps,
  type SchemaFieldMeta,
  buildDefaultArgs,
  extractSchemaFields,
};

export function useOpenApiCenterPanelState({
  activeSymbol: selectedSymbol,
  mcpStatus,
  loading = false,
  onRefresh,
}: OpenApiCenterPanelProps) {
  const activeSymbol = exampleSymbol(selectedSymbol);
  const [chosenCategory, setToolCatFilter] = useState("ALL");
  const [toolKeyword, setToolKeyword] = useState("");
  const [chosenMode, setCatalogMode] = useState<CatalogMode>("all");
  const catalogMode = chosenMode === "local" && !mcpStatus?.local_tools?.length ? "all" : chosenMode;
  const protocolMode = catalogMode === "mcp" ? "mcp" : "rest";
  const [integrationTab, setIntegrationTab] = useState<"http" | "stdio" | "rest" | "curl">("http");

  const [editingToolRaw, setEditingTool] = useState<McpToolCatalogItem | null>(null);
  const [argsDraft, setArgsDraft] = useState("{}");
  const [argsError, setArgsError] = useState("");

  const [busyKey, setBusyKey] = useState("");
  const [busyChannel, setBusyChannel] = useState<"rest" | "mcp" | "">("");
  const [debugOutput, setDebugOutput] = useState<DebugOutput | null>(null);
  const [fuyaoProbe, setFuyaoProbe] = useState<FuyaoMcpProbeResponse | null>(null);

  // 三个分组由后端按同一次注册表快照互斥划分，本机数据不能进入外部试调。
  const tools = useMemo(() => {
    const shared = mcpStatus?.tools ?? [];
    const local = mcpStatus?.local_tools ?? [];
    if (catalogMode === "mcp") return shared;
    if (catalogMode === "local") return local;
    const rest = [...(mcpStatus?.extension_tools ?? []), ...shared];
    return catalogMode === "rest" ? rest : [...rest, ...local];
  }, [mcpStatus, catalogMode]);
  const categories = useMemo(() => {
    const counts = new Map([["ALL", tools.length]]);
    for (const t of tools) {
      const key = t.category || "market";
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    return counts;
  }, [tools]);
  const toolCatFilter = categories.has(chosenCategory) ? chosenCategory : "ALL";
  const dsSummary = mcpStatus?.data_sources_summary;
  const runtime = mcpStatus?.tool_runtime;
  const fuyaoLocal = mcpStatus?.fuyao_mcp;

  // 同步工具目录最新运行态指标（如弹窗内试调刷新后的耗时与次数）
  const editingTool = useMemo(
    () =>
      editingToolRaw
        ? tools.find((t) => t.name === editingToolRaw.name && t.rest_exposed !== false) ?? null
        : null,
    [editingToolRaw, tools]
  );

  useEffect(() => {
    if (chosenMode !== catalogMode) setCatalogMode(catalogMode);
    if (chosenCategory !== toolCatFilter) setToolCatFilter(toolCatFilter);
    if (editingToolRaw && (!editingTool || editingTool.version !== editingToolRaw.version ||
      JSON.stringify(editingTool.inputSchema) !== JSON.stringify(editingToolRaw.inputSchema))) {
      setEditingTool(null);
      setArgsDraft("{}");
      setArgsError("");
      setDebugOutput(null);
    }
  }, [chosenMode, catalogMode, chosenCategory, toolCatFilter, editingToolRaw, editingTool]);

  useEffect(() => {
    if (!mcpStatus || !debugOutput) return;
    const available = [...mcpStatus.tools, ...mcpStatus.extension_tools];
    const names = debugOutput.toolName ? [debugOutput.toolName] : debugOutput.batch?.results.map((item) => item.tool) ?? [];
    if (names.some((name) => !available.some((tool) => tool.name === name && tool.rest_exposed !== false &&
      (debugOutput.channel !== "MCP_TOOL" || tool.mcp_exposed)))) {
      setDebugOutput(null);
    }
  }, [debugOutput, mcpStatus]);

  const debugOutputJson = useMemo(
    () => (debugOutput ? JSON.stringify(debugOutput.payload, null, 2) : ""),
    [debugOutput]
  );

  const filteredTools = useMemo(() => {
    const kw = toolKeyword.trim().toLowerCase();
    return tools.filter((t) => {
      if (toolCatFilter !== "ALL" && (t.category || "market") !== toolCatFilter) {
        return false;
      }
      if (!kw) return true;
      return `${t.name} ${t.label || ""} ${t.description} ${TOOL_CATEGORY_LABELS[t.category || "market"] || t.category} ${(t.tags || []).join(" ")}`
        .toLowerCase()
        .includes(kw);
    });
  }, [tools, toolCatFilter, toolKeyword]);

  const batchCalls = mcpStatus?.rest_examples?.batch?.body.calls ?? [];
  const curlSnippet = useMemo(() => {
    const read = mcpStatus?.rest_examples?.read;
    const call = mcpStatus?.rest_examples?.batch?.body.calls[0];
    if (!read || !call) return "当前没有可自动填参的开放查询。";
    const headers = [
      `  -H "Content-Type: application/json" \\`,
      ...(mcpStatus.auth_required ? [`  -H "Authorization: Bearer <YOUR_ALPHAPULSE_API_KEY>" \\`] : []),
    ];
    const body = { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: call.tool, arguments: call.arguments } };
    return [
      "# Open REST",
      `curl -X POST "${read.url}" \\`,
      ...headers,
      `  -d '${JSON.stringify(read.body)}'`,
      "",
      "# MCP JSON-RPC",
      `curl -X POST "${mcpStatus.rpc_endpoint}" \\`,
      ...headers,
      `  -d '${JSON.stringify(body)}'`,
    ].join("\n");
  }, [mcpStatus]);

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

  const closeToolEditor = useCallback(() => {
    setEditingTool(null);
    setArgsError("");
  }, []);

  const resetArgsDraft = () => {
    if (!editingTool) return;
    setArgsError("");
    setArgsDraft(JSON.stringify(buildDefaultArgs(editingTool.inputSchema, activeSymbol), null, 2));
  };

  const formatArgsDraft = () => {
    try {
      const parsed = JSON.parse(argsDraft || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setArgsError(`参数必须是合法 JSON 对象（例如 {"symbol": "${activeSymbol}"}）`);
        return;
      }
      setArgsDraft(JSON.stringify(parsed, null, 2));
      setArgsError("");
    } catch (err) {
      setArgsError(`JSON 语法错误: ${(err as Error).message}`);
    }
  };

  const insertSchemaField = (field: SchemaFieldMeta) => {
    let current: Record<string, unknown>;
    try {
      const raw = JSON.parse(argsDraft || "{}");
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        setArgsError("当前入参不是合法 JSON 对象，请先修正后再插入字段");
        return;
      }
      current = { ...(raw as Record<string, unknown>) };
    } catch (err) {
      setArgsError(`请先修正当前 JSON 语法后再插入字段: ${(err as Error).message}`);
      return;
    }
    if (!(field.name in current)) {
      current[field.name] = buildFieldExampleValue(field.name, field.raw, activeSymbol);
      setArgsDraft(JSON.stringify(current, null, 2));
    }
    setArgsError("");
  };

  const fillAllSchemaFields = () => {
    if (!editingTool) return;
    const fields = extractSchemaFields(editingTool.inputSchema);
    let current: Record<string, unknown> = {};
    try {
      const raw = JSON.parse(argsDraft || "{}");
      if (raw && typeof raw === "object" && !Array.isArray(raw)) {
        current = { ...(raw as Record<string, unknown>) };
      }
    } catch {
      current = {};
    }
    for (const field of fields) {
      if (!(field.name in current)) {
        current[field.name] = buildFieldExampleValue(field.name, field.raw, activeSymbol);
      }
    }
    setArgsDraft(JSON.stringify(current, null, 2));
    setArgsError("");
  };

  const runTool = async (
    tool: McpToolCatalogItem,
    explicitArgs?: Record<string, unknown>,
    explicitProtocol?: "rest" | "mcp"
  ) => {
    const channel = explicitProtocol || protocolMode;
    if (tool.rest_exposed === false) return;
    if (channel === "mcp" && !tool.mcp_exposed) {
      toast.warn("此扩展仅支持 REST 调用");
      return;
    }
    const args = explicitArgs ?? buildDefaultArgs(tool.inputSchema, activeSymbol);
    setBusyKey(`tool:${tool.name}`);
    setBusyChannel(channel);
    const t0 = performance.now();
    try {
      if (channel === "rest") {
        const res = await api.invokeDataTool(tool.name, args);
        setDebugOutput({
          channel: "REST",
          toolName: tool.name,
          endpoint: `POST /api/v1/extensions/${tool.name}/read`,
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
            toolName: tool.name,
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
            toolName: tool.name,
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
        toolName: tool.name,
        endpoint:
          channel === "rest"
            ? `POST /api/v1/extensions/${tool.name}/read`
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
      setBusyChannel("");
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
    if (!batchCalls.length) return;
    setBusyKey("batch");
    const t0 = performance.now();
    try {
      const res = await api.invokeDataToolsBatch(batchCalls);
      const elapsed = Math.round(performance.now() - t0);
      setDebugOutput({
        channel: "REST_BATCH",
        endpoint: `POST /api/v1/extensions/batch (${batchCalls.length} 项)`,
        title: "Open REST 批量试调",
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
    setToolKeyword, protocolMode, catalogMode, setCatalogMode, categories, batchCalls, integrationTab, setIntegrationTab, editingTool,
    setEditingTool, argsDraft, setArgsDraft, argsError, setArgsError, busyKey, busyChannel,
    debugOutput, debugOutputJson, setDebugOutput, fuyaoProbe, tools, dsSummary, runtime, fuyaoLocal,
    filteredTools, snippetText, handleCopy, openToolEditor, closeToolEditor, resetArgsDraft,
    formatArgsDraft, insertSchemaField, fillAllSchemaFields, runTool, runEditedTool,
    runReadResource, runBatchRegression, handleProbeFuyao,
  } as const;
}
