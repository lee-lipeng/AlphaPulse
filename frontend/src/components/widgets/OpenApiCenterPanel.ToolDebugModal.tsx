/**
 * 统一数据工具参数调试弹窗（OpenApiToolDebugModal）：
 * - 采用全站统一的居中毛玻璃浮层（overlay-surface + Esc 栈 + 焦点陷阱 + Portal 挂载），避免在工具目录底部展开导致首屏遮挡与整页滚动；
 * - 桌面端双栏布局：左侧集中呈现 Schema 入参说明、JSON 参数编辑与双协议触发，右侧实时输出响应 JSON 与耗时状态，支持同屏对照调参。
 */

import { useEffect, useMemo, useRef } from "react";
import { createPortal } from "react-dom";
import {
  Braces,
  Code2,
  Copy,
  Loader2,
  Play,
  Plus,
  RotateCcw,
  Terminal,
  X,
} from "lucide-react";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { Button } from "../ui/primitives";
import {
  TOOL_CATEGORY_LABELS,
  extractSchemaFields,
  type useOpenApiCenterPanelState,
} from "./OpenApiCenterPanel.state";

interface OpenApiToolDebugModalProps {
  state: ReturnType<typeof useOpenApiCenterPanelState>;
}

export function OpenApiToolDebugModal({ state }: OpenApiToolDebugModalProps) {
  const {
    editingTool,
    argsDraft,
    setArgsDraft,
    argsError,
    setArgsError,
    protocolMode,
    busyKey,
    busyChannel,
    debugOutput,
    debugOutputJson,
    setDebugOutput,
    handleCopy,
    closeToolEditor,
    resetArgsDraft,
    formatArgsDraft,
    insertSchemaField,
    fillAllSchemaFields,
    runEditedTool,
  } = state;

  const dialogRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const open = Boolean(editingTool);
  const editingToolName = editingTool?.name ?? "";
  useOverlayDismiss("openapi-tool-debug-modal", open, closeToolEditor);
  useFocusTrap(dialogRef, open);

  // 切换或打开调试弹窗时将焦点落入 JSON 编辑器，方便直接编辑或 Ctrl+Enter 执行
  useEffect(() => {
    if (!editingToolName) return;
    const rafId = window.requestAnimationFrame(() => {
      textareaRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(rafId);
  }, [editingToolName]);

  const schemaFields = useMemo(
    () => extractSchemaFields(editingTool?.inputSchema),
    [editingTool]
  );

  const presentKeys = useMemo(() => {
    try {
      const parsed = JSON.parse(argsDraft || "{}");
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        return new Set(Object.keys(parsed as Record<string, unknown>));
      }
    } catch {
      // 编辑过程中允许临时非合法 JSON
    }
    return new Set<string>();
  }, [argsDraft]);

  if (!editingTool || typeof document === "undefined") return null;

  const rt = editingTool.runtime;
  const requiredCount = schemaFields.filter((f) => f.required).length;
  const hasMissingFields = schemaFields.some((f) => !presentKeys.has(f.name));
  const isRunningThisTool = busyKey === `tool:${editingTool.name}`;
  const isRunningRest = isRunningThisTool && busyChannel === "rest";
  const isRunningMcp = isRunningThisTool && busyChannel === "mcp";
  const toolOutput =
    debugOutput && debugOutput.toolName === editingTool.name ? debugOutput : null;

  return createPortal(
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-center justify-center bg-black/65 p-4 backdrop-blur-[1px]"
      onClick={closeToolEditor}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={`参数调试 · ${editingTool.label || editingTool.name}`}
        className="overlay-surface animate-overlay-in flex max-h-[86dvh] w-full max-w-4xl flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 顶栏：工具标题、标识符、分类、运行态遥测与关闭按钮 */}
        <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line bg-surface/70 px-4 py-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Code2 className="h-4 w-4 shrink-0 text-accent" />
              <h3 className="text-sm font-semibold text-fg-strong">
                参数调试 · {editingTool.label || editingTool.name}
              </h3>
              <span className="num min-w-0 break-all text-xs text-accent">{editingTool.name}</span>
              <span className="tag text-2xs text-muted">
                {TOOL_CATEGORY_LABELS[editingTool.category || "market"] || editingTool.category}
              </span>
              {editingTool.builtin === false && (
                <span className="tag border-accent/50 text-2xs text-accent">外部插件</span>
              )}
              {rt && rt.calls > 0 && (
                <span
                  className={`tag num text-2xs ${
                    rt.last_ok
                      ? "border-[var(--color-ok)]/40 text-ok"
                      : "border-[var(--color-warn)] text-warn"
                  }`}
                >
                  {rt.last_duration_ms}ms · {rt.calls}次
                </span>
              )}
            </div>
            {editingTool.description && (
              <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-muted">
                {editingTool.description}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={closeToolEditor}
            aria-label="关闭参数调试弹窗"
            className="shrink-0 rounded p-1 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* 主体：桌面端左右双栏（左：Schema 提示 + JSON 编辑器 + 执行；右：实时响应输出） */}
        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-line overflow-y-auto lg:grid-cols-12 lg:grid-rows-[minmax(0,1fr)] lg:divide-x lg:divide-y-0 lg:overflow-hidden">
          {/* 左侧 5 列：入参 Schema 与 JSON 编辑器 */}
          <div className="flex min-h-0 flex-col gap-3 bg-canvas/35 p-4 lg:col-span-5 lg:overflow-y-auto">
            {/* Schema 入参字段说明（支持点击快速插入未填写字段） */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-fg-strong">
                  入参字段说明{" "}
                  <span className="num font-normal text-faint">
                    ({schemaFields.length === 0 ? "无参" : `必填 ${requiredCount} / 共 ${schemaFields.length}`})
                  </span>
                </span>
                {hasMissingFields && (
                  <button
                    type="button"
                    onClick={fillAllSchemaFields}
                    className="text-2xs text-accent hover:underline"
                  >
                    填入全部字段
                  </button>
                )}
              </div>

              {schemaFields.length === 0 ? (
                <div className="rounded-xs border border-line bg-panel/60 px-2.5 py-2 text-2xs text-muted">
                  该工具无需入参，可直接以空对象 <code className="num text-fg">{"{}"}</code> 发起调用。
                </div>
              ) : (
                <div className="max-h-36 divide-y divide-line overflow-y-auto rounded-xs border border-line bg-panel/70">
                  {schemaFields.map((field) => {
                    const inserted = presentKeys.has(field.name);
                    return (
                      <button
                        key={field.name}
                        type="button"
                        onClick={() => {
                          insertSchemaField(field);
                          textareaRef.current?.focus();
                        }}
                        title={
                          inserted
                            ? `字段 ${field.name} 已在当前 JSON 中`
                            : `点击将 ${field.name} 插入 JSON 入参`
                        }
                        className="flex w-full items-start justify-between gap-2 px-2.5 py-1.5 text-left transition-colors hover:bg-raised/60"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="num text-2xs font-medium text-fg-strong">
                              {field.name}
                            </span>
                            <span className="num text-2xs text-faint">{field.type}</span>
                            {field.required && (
                              <span className="rounded-xs border border-[var(--color-warn)]/60 px-1 text-[10px] leading-4 text-warn">
                                必填
                              </span>
                            )}
                            {field.defaultValue !== undefined && (
                              <span className="num text-[10px] text-faint">
                                默认 {JSON.stringify(field.defaultValue)}
                              </span>
                            )}
                          </div>
                          {field.description && (
                            <div className="mt-0.5 text-2xs leading-snug text-muted">
                              {field.description}
                            </div>
                          )}
                          {field.enumValues && field.enumValues.length > 0 && (
                            <div className="num mt-0.5 text-[10px] text-faint">
                              可选值：{field.enumValues.map((v) => String(v)).join(" / ")}
                            </div>
                          )}
                        </div>
                        <span
                          className={`mt-0.5 inline-flex shrink-0 items-center gap-0.5 text-[10px] ${
                            inserted ? "text-ok" : "text-accent"
                          }`}
                        >
                          {inserted ? (
                            "已填入"
                          ) : (
                            <>
                              <Plus className="h-3 w-3" />
                              插入
                            </>
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            {/* JSON 入参编辑区 */}
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="openapi-tool-args-editor"
                  className="text-xs font-medium text-fg-strong"
                >
                  JSON 入参
                </label>
                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    onClick={formatArgsDraft}
                    className="inline-flex items-center gap-1 text-2xs text-muted hover:text-accent"
                  >
                    <Braces className="h-3 w-3" />
                    格式化
                  </button>
                  <button
                    type="button"
                    onClick={resetArgsDraft}
                    className="inline-flex items-center gap-1 text-2xs text-muted hover:text-accent"
                  >
                    <RotateCcw className="h-3 w-3" />
                    重置默认
                  </button>
                </div>
              </div>

              <textarea
                ref={textareaRef}
                id="openapi-tool-args-editor"
                value={argsDraft}
                onChange={(e) => {
                  setArgsDraft(e.target.value);
                  if (argsError) setArgsError("");
                }}
                onKeyDown={(e) => {
                  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                    e.preventDefault();
                    if (!busyKey) void runEditedTool(protocolMode);
                  }
                }}
                rows={7}
                spellCheck={false}
                className="num mt-1.5 min-h-[140px] w-full flex-1 resize-none rounded-xs border border-line bg-panel p-2.5 font-mono text-xs leading-relaxed text-fg focus:border-accent focus:outline-none"
              />
              {argsError && <div className="mt-1.5 text-2xs text-danger">{argsError}</div>}
            </div>

            {/* 底部双协议触发按钮 */}
            <div className="space-y-1.5 border-t border-line pt-3">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  loading={isRunningRest}
                  disabled={Boolean(busyKey)}
                  onClick={() => void runEditedTool("rest")}
                  className="flex-1 justify-center"
                >
                  {!isRunningRest && <Play className="h-3 w-3" />}
                  执行 Open REST
                </Button>
                {editingTool.mcp_exposed && <Button
                  size="sm"
                  loading={isRunningMcp}
                  disabled={Boolean(busyKey)}
                  onClick={() => void runEditedTool("mcp")}
                  className="flex-1 justify-center"
                >
                  {!isRunningMcp && <Terminal className="h-3 w-3" />}
                  执行 MCP RPC
                </Button>}
              </div>
              <div className="flex items-center justify-between text-[11px] text-faint">
                <span>
                  快捷键 <code className="num text-muted">Ctrl+Enter</code> 按当前默认通道（
                  {protocolMode === "rest" ? "Open REST" : "MCP RPC"}）执行
                </span>
                <span>
                  <code className="num text-muted">Esc</code> 关闭
                </span>
              </div>
            </div>
          </div>

          {/* 右侧 7 列：双协议实时响应结果 */}
          <div className="flex min-h-0 flex-col p-4 lg:col-span-7 lg:overflow-hidden">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-xs font-medium text-fg-strong">实时响应输出</span>
                {toolOutput && (
                  <>
                    <span className="tag border-accent/50 text-2xs text-accent">
                      {toolOutput.channel}
                    </span>
                    <span
                      className={`tag num text-2xs ${
                        toolOutput.ok
                          ? "border-[var(--color-ok)] text-ok"
                          : "border-[var(--color-danger)] text-danger"
                      }`}
                    >
                      {toolOutput.ok
                        ? `成功 ${toolOutput.durationMs}ms`
                        : `异常 ${toolOutput.durationMs}ms`}
                    </span>
                  </>
                )}
              </div>
              {toolOutput && (
                <div className="flex items-center gap-2.5">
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
                    清空
                  </button>
                </div>
              )}
            </div>

            {isRunningThisTool ? (
              <div className="mt-3 flex min-h-[240px] flex-1 flex-col items-center justify-center gap-2 rounded-xs border border-line bg-canvas/60 px-4 py-8 text-xs text-muted">
                <Loader2 className="h-5 w-5 animate-spin text-accent" />
                <div>
                  正在通过{" "}
                  <span className="font-medium text-fg-strong">
                    {busyChannel === "mcp" ? "MCP JSON-RPC 2.0" : "Open REST Gateway"}
                  </span>{" "}
                  执行 <code className="num text-accent">{editingTool.name}</code>…
                </div>
              </div>
            ) : toolOutput ? (
              <div className="mt-2.5 flex min-h-0 flex-1 flex-col gap-2">
                <div className="shrink-0 space-y-1 rounded-xs border border-line bg-canvas/60 px-2.5 py-2 text-2xs">
                  <div className="num text-faint">{toolOutput.endpoint}</div>
                  {toolOutput.summary && (
                    <p className="text-xs leading-relaxed text-fg">{toolOutput.summary}</p>
                  )}
                </div>
                <pre className="num max-h-[45vh] min-h-[220px] flex-1 overflow-auto rounded-xs border border-line bg-panel p-3 font-mono text-2xs leading-relaxed text-fg lg:max-h-none">
                  {debugOutputJson}
                </pre>
              </div>
            ) : (
              <div className="mt-3 flex min-h-[240px] flex-1 flex-col items-center justify-center gap-3 rounded-xs border border-dashed border-line bg-canvas/40 px-6 py-8 text-center">
                <div className="space-y-1">
                  <div className="text-xs font-medium text-fg-strong">等待试调</div>
                  <p className="text-2xs text-muted">
                    {editingTool.mcp_exposed ? "编辑参数后，选择 Open REST 或 MCP RPC 查看结果。" : "此扩展仅支持 Open REST 调用。"}
                  </p>
                </div>
                <div className="num w-full max-w-md space-y-1 rounded-xs border border-line bg-panel/70 px-3 py-2 text-left text-2xs text-muted">
                  <div className="truncate">
                    <span className="text-accent">REST</span> · POST /api/v1/extensions/{editingTool.name}/read
                  </div>
                  {editingTool.mcp_exposed && <div className="truncate">
                    <span className="text-ok">MCP</span> · POST /api/v1/mcp/rpc [tools/call]
                  </div>}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
