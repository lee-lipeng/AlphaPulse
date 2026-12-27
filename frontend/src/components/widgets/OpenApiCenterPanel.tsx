/**
 * 统一数据工具 · 双向 MCP 协议与开放接口中心（OpenApiCenterPanel）：
 * - 实时呈现 已注册数据源路由健康条、东财 push2 限流守卫状态与工具网关单飞遥测；
 * - 支持按 Open REST Gateway（单项 / 并发 Batch）与标准 MCP JSON-RPC 2.0（tools/call / resources/read）双协议交互试调；
 * - 集成 MCP HTTP / Stdio / Open REST / cURL 一键接入片段与同花顺扶摇六域远端 MCP 状态探测。
 */

import {
  Activity,
  CheckCircle2,
  Code2,
  Copy,
  Layers,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  X,
} from "lucide-react";
import { Button, Input, Panel, Segmented } from "../ui/primitives";
import { TOOL_CATEGORY_LABELS, buildDefaultArgs, useOpenApiCenterPanelState } from "./OpenApiCenterPanel.state";
import { renderToolDebugger } from "./OpenApiCenterPanel.ToolDebugger";

export function OpenApiCenterPanel(props: Parameters<typeof useOpenApiCenterPanelState>[0]) {
  const state = useOpenApiCenterPanelState(props);
  const {
    activeSymbol, mcpStatus, loading, onRefresh, toolCatFilter, setToolCatFilter, toolKeyword,
    setToolKeyword, protocolMode, setProtocolMode, editingTool, setEditingTool, argsDraft,
    setArgsDraft, argsError, setArgsError, busyKey, debugOutput, setDebugOutput, tools,
    dsSummary, runtime, filteredTools, handleCopy, openToolEditor, runTool, runEditedTool,
    runBatchRegression, handleProbeFuyao,
  } = state;

  return (
    <Panel
      collapsible
      panelId="mcp-ecosystem"
      title="统一数据工具 · 双向 MCP 协议与开放接口中心"
      meta={`共享 ${tools.length} 项全站数据工具 · MCP ${mcpStatus?.protocol_version || "2024-11-05"} (HTTP/Stdio) + Open REST Gateway${
        dsSummary ? ` · ${dsSummary.healthy_count}/${dsSummary.total_count} 数据源就绪` : ""
      }`}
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
            disabled={Boolean(busyKey && busyKey !== "batch")}
            onClick={() => void runBatchRegression()}
            title="通过 POST /api/v1/tools/batch 并发验证 3 项核心工具"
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
              底层路由{" "}
              <span className="num">
                {dsSummary.healthy_count}/{dsSummary.total_count}
              </span>
            </span>
            {dsSummary.providers.map((p) => {
              const healthy = p.enabled && p.available && p.circuit_state === "closed";
              const shortName = p.short_name || p.name || p.provider_id;
              return (
                <span
                  key={p.provider_id}
                  title={[
                    p.name, p.description,
                    "整板扫描：" + (p.scan_markets?.join(" / ") || "不支持"),
                    "熔断状态：" + p.circuit_state + " · 调用 " + p.total_calls + " 次 · 失败 " + p.total_failures + " 次",
                    p.total_calls ? "平均耗时 " + p.avg_latency_ms + "ms" : "尚无调用样本",
                    "能力：" + p.capabilities.join(", "), p.last_error,
                  ].filter(Boolean).join("\n")}
                  className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-0.5 text-2xs ${
                    healthy
                      ? "border-line bg-panel text-fg"
                      : "border-[var(--color-warn)] bg-panel text-warn"
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      healthy ? "bg-[var(--color-ok)]" : "bg-[var(--color-warn)]"
                    }`}
                  />
                  <span className="num text-faint">P{p.priority}</span>
                  <span>{shortName}</span>
                  {p.total_calls > 0 && (
                    <span className="num text-faint">{Math.round(p.avg_latency_ms)}ms</span>
                  )}
                </span>
              );
            })}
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
                工具调用 {runtime.total_calls} · 单飞合并 {runtime.coalesced_calls}
                {runtime.total_calls > 0 ? ` · 均耗 ${runtime.avg_duration_ms}ms` : ""}
              </span>
            )}
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 p-4 xl:grid-cols-12">
        {/* 左侧 7 列：统一数据工具目录 + 双协议交互调试台 */}
        <div className="space-y-2.5 xl:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium text-fg-strong">
                统一数据工具目录{" "}
                <span className="num text-xs font-normal text-faint">
                  ({filteredTools.length}/{tools.length} · 支持 plugins/tools 热扩展)
                </span>
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Segmented<"rest" | "mcp">
                size="sm"
                value={protocolMode}
                onChange={setProtocolMode}
                options={[
                  { value: "rest", label: "Open REST 试调" },
                  { value: "mcp", label: "MCP RPC 试调" },
                ]}
              />
              <Input
                value={toolKeyword}
                onChange={(e) => setToolKeyword(e.target.value)}
                placeholder="筛选工具名或关键词…"
                className="h-7 w-44 text-xs"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-1">
            {Object.entries(TOOL_CATEGORY_LABELS).map(([catKey, catLabel]) => {
              const count =
                catKey === "ALL"
                  ? tools.length
                  : tools.filter((t) => (t.category || "market") === catKey).length;
              if (catKey !== "ALL" && count === 0) return null;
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

          <div className="max-h-[360px] divide-y divide-line overflow-y-auto rounded-sm border border-line bg-canvas">
            {filteredTools.map((t) => {
              const isTesting = busyKey === `tool:${t.name}`;
              const isEditing = editingTool?.name === t.name;
              const rt = t.runtime;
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
                      <span className="num text-xs text-accent">{t.name}</span>
                      <span className="tag text-2xs text-muted">
                        {TOOL_CATEGORY_LABELS[t.category || "market"] || t.category}
                      </span>
                      {t.builtin === false && (
                        <span className="tag border-accent/50 text-2xs text-accent">外部插件</span>
                      )}
                      {rt && rt.calls > 0 && (
                        <span
                          className={`tag num text-2xs ${
                            rt.last_ok
                              ? "border-[var(--color-ok)]/40 text-ok"
                              : "border-[var(--color-warn)] text-warn"
                          }`}
                          title={`累计 ${rt.calls} 次 · 单飞合并 ${rt.coalesced_count} 次 · 均耗 ${rt.avg_duration_ms}ms · 最近 ${rt.last_called_at}`}
                        >
                          {rt.last_duration_ms}ms · {rt.calls}次
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 text-xs text-muted">{t.description}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      size="sm"
                      variant={isEditing ? "primary" : "default"}
                      onClick={() => (isEditing ? setEditingTool(null) : openToolEditor(t))}
                      title="展开 JSON 入参编辑器与双协议对比调试"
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
                  </div>
                </div>
              );
            })}
            {filteredTools.length === 0 && (
              <div className="px-4 py-8 text-center text-xs text-faint">
                未匹配到符合条件的数据工具
              </div>
            )}
          </div>

          {/* 参数编辑器（点击「调参」后展开） */}
          {editingTool && (
            <div className="rounded-sm border border-accent/40 bg-canvas p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <Code2 className="h-3.5 w-3.5 text-accent" />
                  <span className="font-medium text-fg-strong">
                    参数调试 · {editingTool.label || editingTool.name}
                  </span>
                  <span className="num text-2xs text-accent">{editingTool.name}</span>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setArgsError("");
                      setArgsDraft(
                        JSON.stringify(
                          buildDefaultArgs(editingTool.inputSchema, activeSymbol),
                          null,
                          2
                        )
                      );
                    }}
                    className="text-2xs text-muted hover:text-accent"
                  >
                    重置默认参数
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingTool(null)}
                    className="text-faint hover:text-fg-strong"
                    aria-label="关闭参数编辑器"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
              <textarea
                value={argsDraft}
                onChange={(e) => setArgsDraft(e.target.value)}
                rows={4}
                spellCheck={false}
                className="num mt-2 w-full rounded-xs border border-line bg-panel p-2 font-mono text-2xs text-fg focus:border-accent focus:outline-none"
              />
              {argsError && <div className="mt-1 text-2xs text-danger">{argsError}</div>}
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-2xs text-faint">
                  必填字段：
                  {Array.isArray(editingTool.inputSchema?.required) &&
                  (editingTool.inputSchema.required as string[]).length > 0
                    ? (editingTool.inputSchema.required as string[]).join(", ")
                    : "无（可直接空对象调用）"}
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="primary"
                    loading={busyKey === `tool:${editingTool.name}` && protocolMode === "rest"}
                    disabled={Boolean(busyKey)}
                    onClick={() => void runEditedTool("rest")}
                  >
                    <Play className="h-3 w-3" />
                    执行 Open REST
                  </Button>
                  <Button
                    size="sm"
                    loading={busyKey === `tool:${editingTool.name}` && protocolMode === "mcp"}
                    disabled={Boolean(busyKey)}
                    onClick={() => void runEditedTool("mcp")}
                  >
                    <Terminal className="h-3 w-3" />
                    执行 MCP RPC
                  </Button>
                </div>
              </div>
            </div>
          )}

          {/* 试调 / MCP 资源 / 批量回归结果输出框 */}
          {debugOutput && (
            <div className="rounded-sm border border-line bg-canvas p-3 text-xs">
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
                  <button
                    type="button"
                    onClick={() =>
                      handleCopy(JSON.stringify(debugOutput.payload, null, 2), "试调响应 JSON ")
                    }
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
                {JSON.stringify(debugOutput.payload, null, 2)}
              </pre>
            </div>
          )}
        </div>

        {/* 右侧 5 列：多协议接入片段 + MCP 只读资源直读 + 扶摇远端六域 MCP */}
        {renderToolDebugger(state)}
      </div>
    </Panel>
  );
}
