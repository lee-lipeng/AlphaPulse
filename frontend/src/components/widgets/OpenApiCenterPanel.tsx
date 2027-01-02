/**
 * 统一数据工具 · 双向 MCP 协议与开放接口中心（OpenApiCenterPanel）：
 * - 实时呈现 已注册数据源路由健康条、东财 push2 限流守卫状态与工具网关单飞遥测；
 * - 支持按 Open REST Gateway（单项 / 并发 Batch）与标准 MCP JSON-RPC 2.0（tools/call / resources/read）双协议交互试调；
 * - 集成 MCP HTTP / Stdio / Open REST / cURL 一键接入片段与同花顺扶摇六域远端 MCP 状态探测。
 */

import { useEffect, useRef } from "react";
import {
  Activity,
  CheckCircle2,
  Copy,
  Layers,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
} from "lucide-react";
import { Button, Input, Panel, Segmented } from "../ui/primitives";
import { type CatalogMode, extractSchemaFields, TOOL_CATEGORY_LABELS, useOpenApiCenterPanelState } from "./OpenApiCenterPanel.state";
import { OpenApiToolDebugModal } from "./OpenApiCenterPanel.ToolDebugModal";
import { renderToolDebugger } from "./OpenApiCenterPanel.ToolDebugger";

export function OpenApiCenterPanel(props: Parameters<typeof useOpenApiCenterPanelState>[0]) {
  const state = useOpenApiCenterPanelState(props);
  const {
    mcpStatus, loading, onRefresh, toolCatFilter, setToolCatFilter, toolKeyword,
    setToolKeyword, protocolMode, catalogMode, setCatalogMode, categories, batchCalls, editingTool, busyKey,
    debugOutput, debugOutputJson, setDebugOutput, tools, dsSummary, runtime, filteredTools,
    handleCopy, openToolEditor, runTool, runBatchRegression, handleProbeFuyao,
  } = state;

  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    listRef.current?.scrollTo({ top: 0 });
  }, [catalogMode, toolCatFilter, toolKeyword]);

  const debugOutputRef = useRef<HTMLDivElement | null>(null);
  const prevDebugOutputRef = useRef(debugOutput);
  useEffect(() => {
    // 仅在弹窗关闭态产生新的快捷试调 / 资源直读 / 批量回归输出时，将结果区平滑滚入视野
    const isNewOutput = debugOutput !== prevDebugOutputRef.current;
    prevDebugOutputRef.current = debugOutput;
    if (isNewOutput && debugOutput && !editingTool) {
      debugOutputRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [debugOutput, editingTool]);

  const debugOutputTool = debugOutput?.toolName
    ? tools.find((t) => t.name === debugOutput.toolName && t.rest_exposed !== false) ?? null
    : null;

  return (
    <Panel
      fill
      collapsible
      className="open-api-center"
      bodyClassName="flex flex-col"
      panelId="mcp-ecosystem"
      title="开放 API 与双向 MCP"
      meta={[
        `${mcpStatus?.tools.length ?? 0} 项 MCP 与 REST 共用`,
        mcpStatus?.extension_tools.length ? `${mcpStatus.extension_tools.length} 项 REST 扩展` : "",
        mcpStatus?.local_tools?.length ? `${mcpStatus.local_tools.length} 项仅限终端` : "",
      ].filter(Boolean).join(" · ")}
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            loading={loading}
            onClick={onRefresh}
            title="刷新数据源健康、网关遥测与工具目录"
          >
            {!loading && <RefreshCw className="h-3 w-3" />}
            刷新状态
          </Button>
          <Button
            size="sm"
            loading={busyKey === "batch"}
            disabled={!batchCalls.length || Boolean(busyKey && busyKey !== "batch")}
            onClick={() => void runBatchRegression()}
            title={batchCalls.length ? `试调 ${batchCalls.map((c) => c.tool).join("、")}` : "暂无可自动填参的开放工具"}
          >
            {busyKey !== "batch" && <Layers className="h-3 w-3" />}
            批量并发试调
          </Button>
          <Button
            size="sm"
            loading={busyKey === "fuyao"}
            disabled={Boolean(busyKey && busyKey !== "fuyao")}
            onClick={() => void handleProbeFuyao(true)}
          >
            {busyKey !== "fuyao" && <Activity className="h-3 w-3" />}
            探测扶摇 MCP
          </Button>
        </div>
      }
    >
      {/* 顶部：多源实时路由健康条 + push2 冷却守卫 + 网关单飞遥测 */}
      {dsSummary && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/70 px-4 py-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 font-medium text-fg-strong">
              <CheckCircle2
                className={`h-3.5 w-3.5 ${
                  dsSummary.healthy_count === dsSummary.total_count ? "text-ok" : "text-warn"
                }`}
              />
              数据源就绪{" "}
              <span className="num">
                {dsSummary.healthy_count}/{dsSummary.total_count}
              </span>
            </span>
            <span className="text-muted">MCP {mcpStatus?.protocol_version} · HTTP / Stdio</span>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-2xs">
            <span
              className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-0.5 ${
                dsSummary.push2_cooldown.cooling
                  ? "border-[var(--color-warn)] text-warn"
                  : "border-[var(--color-ok)]/50 text-ok"
              }`}
              title={
                dsSummary.push2_cooldown.cooling
                  ? `已隔离高危东财 push2 限流：${dsSummary.push2_cooldown.last_reason || "连接重置"}`
                  : "东财 push2 限流保护哨兵正常待命，主行情默认走扶摇/腾讯/通达信/新浪"
              }
            >
              {dsSummary.push2_cooldown.cooling ? (
                <>
                  <ShieldAlert className="h-3 w-3" />
                  <span className="num">
                    push2 冷却 {Math.ceil(dsSummary.push2_cooldown.remaining_sec)}s
                  </span>
                </>
              ) : (
                <>
                  <ShieldCheck className="h-3 w-3" />
                  <span>push2 隔离守护</span>
                </>
              )}
            </span>

            {runtime && (
              <span className="num rounded-xs border border-line bg-panel px-1.5 py-0.5 text-muted">
                工具调用 {runtime.total_calls} · 合并重复请求 {runtime.coalesced_calls}
                {runtime.total_calls > 0 ? ` · 均耗 ${runtime.avg_duration_ms}ms` : ""}
              </span>
            )}
          </div>
        </div>
      )}

      <div className="grid min-w-0 grid-cols-1 gap-4 p-3 @min-[60rem]/main:min-h-0 @min-[60rem]/main:flex-1 @min-[60rem]/main:grid-cols-12 @min-[60rem]/main:grid-rows-[minmax(0,1fr)]">
        {/* 左侧 7 列：统一数据工具目录 + 双协议交互调试台 */}
        <div className="flex min-h-0 min-w-0 flex-col gap-2.5 @min-[60rem]/main:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-fg-strong">
                统一数据工具目录{" "}
                <span className="num text-xs font-normal text-faint">
                  ({filteredTools.length}/{tools.length})
                </span>
              </span>
            </div>
            <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
              <Segmented<CatalogMode>
                wrap
                ariaLabel="筛选调用通道"
                size="sm"
                value={catalogMode}
                onChange={(mode) => { setCatalogMode(mode); setToolCatFilter("ALL"); }}
                options={[
                  { value: "all", label: "全部工具" },
                  { value: "rest", label: "Open REST 试调" },
                  { value: "mcp", label: "MCP RPC 试调" },
                  ...(mcpStatus?.local_tools?.length ? [{ value: "local" as const, label: "仅限终端" }] : []),
                ]}
              />
              <Input
                value={toolKeyword}
                onChange={(e) => setToolKeyword(e.target.value)}
                placeholder="筛选工具名或关键词…"
                className="h-7 min-w-36 flex-1 text-xs sm:w-44 sm:flex-none"
              />
            </div>
          </div>

          <p className="text-xs text-muted">
            {catalogMode === "local"
              ? "仅供本机使用，外部客户端无法查看或调用这些工具。"
              : "对外仅开放只读行情与研究数据。自选、持仓、个人记录和系统操作仅限本机。"}
            {catalogMode !== "mcp" && catalogMode !== "local" && mcpStatus?.extension_access === false &&
              " 设置接入密钥后可查看 REST 扩展。"}
          </p>
          <div className="flex flex-wrap gap-1">
            {Array.from(categories, ([catKey, count]) => {
              const catLabel = TOOL_CATEGORY_LABELS[catKey] || catKey;
              const active = toolCatFilter === catKey;
              return (
                <button
                  key={catKey}
                  type="button"
                  onClick={() => setToolCatFilter(catKey)}
                  className={`rounded-xs border px-2 py-0.5 text-2xs transition-colors ${
                    active
                      ? "border-accent bg-accent/15 text-accent"
                      : "border-line bg-canvas text-muted hover:text-fg-strong"
                  }`}
                >
                  {catLabel} <span className="num opacity-75">{count}</span>
                </button>
              );
            })}
          </div>

          <div
            ref={listRef}
            role="region"
            aria-label="数据工具列表"
            className="open-api-tools max-h-[65dvh] min-h-32 divide-y divide-line overflow-y-auto rounded-sm border border-line bg-canvas @min-[60rem]/main:flex-1"
          >
            {filteredTools.map((t) => {
              const isTesting = busyKey === `tool:${t.name}`;
              const isEditing = editingTool?.name === t.name;
              const rt = t.runtime;
              const local = t.rest_exposed === false;
              const description = t.label && t.description.startsWith(`${t.label}。`)
                ? t.description.slice(t.label.length + 1) : t.description;
              return (
                <div
                  key={t.name}
                  className={`flex items-start justify-between gap-2 px-3 py-2 transition-colors ${
                    isEditing ? "bg-accent/5" : ""
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-sm font-medium text-fg-strong">
                        {t.label || t.name}
                      </span>
                      <span className="tag text-2xs text-muted">
                        {TOOL_CATEGORY_LABELS[t.category || "market"] || t.category}
                      </span>
                      <span className={`tag text-2xs ${local ? "text-faint" : "border-accent/50 text-accent"}`}>
                        {local ? "仅限终端" : t.mcp_exposed ? "MCP · REST" : "只读扩展 · REST"}
                      </span>
                      {rt && rt.calls > 0 && (
                        <span
                          className={`tag num text-2xs ${
                            rt.last_ok
                              ? "border-[var(--color-ok)]/40 text-ok"
                              : "border-[var(--color-warn)] text-warn"
                          }`}
                          title={`累计 ${rt.calls} 次 · 合并重复请求 ${rt.coalesced_count} 次 · 均耗 ${rt.avg_duration_ms}ms · 最近 ${rt.last_called_at}`}
                        >
                          {rt.last_duration_ms}ms · {rt.calls}次
                        </span>
                      )}
                    </div>
                    {!local && <div className="num mt-0.5 break-all text-2xs text-muted">{t.name}</div>}
                    {description && <div className="mt-0.5 text-xs text-muted">{description}</div>}
                    {local && (
                      <details className="mt-1 text-xs text-muted">
                        <summary className="cursor-pointer text-accent">查看终端参数</summary>
                        <p className="my-1">仅供终端和本机 AI 助手使用，外部接口不可调用。</p>
                        {extractSchemaFields(t.inputSchema).map((f) => (
                          <div key={f.name} className="break-words py-0.5">
                            <span className="num text-fg">{f.name}</span> · {f.required ? "必填" : "选填"} · {f.description || f.type}
                          </div>
                        ))}
                        {!Object.keys(t.inputSchema.properties ?? {}).length && "无需参数"}
                      </details>
                    )}
                  </div>
                  {!local && <div className="flex shrink-0 items-center gap-1">
                    <Button
                      size="sm"
                      variant={isEditing ? "primary" : "default"}
                      onClick={() => openToolEditor(t)}
                      title="查看参数说明并调试可用接口"
                    >
                      <SlidersHorizontal className="h-3 w-3" />
                      调参
                    </Button>
                    <Button
                      size="sm"
                      loading={isTesting}
                      disabled={Boolean(busyKey && !isTesting)}
                      onClick={() => void runTool(t)}
                      title={`使用当前通道 (${protocolMode === "rest" ? "Open REST" : "MCP JSON-RPC"}) 立即试调`}
                    >
                      {!isTesting && <Play className="h-3 w-3" />}
                      试调
                    </Button>
                  </div>}
                </div>
              );
            })}
            {filteredTools.length === 0 && (
              <div className="px-4 py-8 text-center text-xs text-faint">
                {loading ? "正在读取数据工具目录…" : "未匹配到符合条件的数据工具"}
              </div>
            )}
          </div>

          {/* 试调 / MCP 资源 / 批量回归结果输出框 */}
          {debugOutput && (
            <div ref={debugOutputRef} className="max-h-[40dvh] shrink-0 overflow-y-auto rounded-sm @min-[60rem]/main:max-h-[42%] border border-line bg-canvas p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="tag border-accent/50 text-2xs text-accent">
                    {debugOutput.channel}
                  </span>
                  <span className="font-medium text-fg-strong">{debugOutput.title}</span>
                  <span
                    className={`tag num text-2xs ${
                      debugOutput.ok
                        ? "border-[var(--color-ok)] text-ok"
                        : "border-[var(--color-danger)] text-danger"
                    }`}
                  >
                    {debugOutput.ok ? `成功 ${debugOutput.durationMs}ms` : `异常 ${debugOutput.durationMs}ms`}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  {debugOutputTool && (
                    <button
                      type="button"
                      onClick={() => openToolEditor(debugOutputTool)}
                      className="inline-flex items-center gap-1 text-2xs text-accent hover:underline"
                    >
                      <SlidersHorizontal className="h-3 w-3" />
                      弹窗调参
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => handleCopy(debugOutputJson, "试调响应 JSON ")}
                    className="inline-flex items-center gap-1 text-2xs text-muted hover:text-accent"
                  >
                    <Copy className="h-3 w-3" />
                    复制结果
                  </button>
                  <button
                    type="button"
                    onClick={() => setDebugOutput(null)}
                    className="text-2xs text-faint hover:text-fg-strong"
                  >
                    收起
                  </button>
                </div>
              </div>
              <div className="num mt-1 text-2xs text-faint">{debugOutput.endpoint}</div>
              {debugOutput.summary && (
                <p className="mt-1 text-muted">{debugOutput.summary}</p>
              )}

              {debugOutput.batch && (
                <div className="mt-2 divide-y divide-line rounded-xs border border-line bg-panel">
                  {debugOutput.batch.results.map((item) => (
                    <div
                      key={item.tool}
                      className="flex items-center justify-between gap-2 px-2.5 py-1.5 text-2xs"
                    >
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span
                          className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                            item.ok ? "bg-[var(--color-ok)]" : "bg-[var(--color-danger)]"
                          }`}
                        />
                        <span className="num font-medium text-fg-strong">{item.tool}</span>
                        <span className="truncate text-muted">
                          {item.summary || item.error}
                        </span>
                      </div>
                      <span className="num shrink-0 text-accent">{item.duration_ms}ms</span>
                    </div>
                  ))}
                </div>
              )}

              <pre className="num mt-2 max-h-56 overflow-auto rounded-xs border border-line bg-panel p-2 text-2xs text-muted">
                {debugOutputJson}
              </pre>
            </div>
          )}
        </div>

        {/* 右侧 5 列：多协议接入片段 + MCP 只读资源直读 + 扶摇远端六域 MCP */}
        {renderToolDebugger(state)}
      </div>

      {/* 居中参数调试弹窗（Portal 挂载至 body，不受 .panel backdrop-filter 裁切） */}
      <OpenApiToolDebugModal state={state} />
    </Panel>
  );
}
