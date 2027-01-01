import { Copy } from "lucide-react";
import { Button, Segmented } from "../ui/primitives";
import { useOpenApiCenterPanelState } from "./OpenApiCenterPanel.state";

export function renderToolDebugger(state: ReturnType<typeof useOpenApiCenterPanelState>) {
  const {
    activeSymbol, mcpStatus, integrationTab, setIntegrationTab, busyKey, fuyaoProbe,
    fuyaoLocal, snippetText, handleCopy, runReadResource,
  } = state;
  return (
    <div className="space-y-3 xl:col-span-5">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm font-medium text-fg-strong">
            外部项目 / AI 客户端接入配置
          </span>
          <div className="flex items-center gap-1.5">
            <Segmented<"http" | "stdio" | "rest" | "curl">
              size="sm"
              value={integrationTab}
              onChange={setIntegrationTab}
              options={[
                { value: "http", label: "MCP HTTP" },
                { value: "stdio", label: "Stdio" },
                { value: "rest", label: "REST" },
                { value: "curl", label: "cURL" },
              ]}
            />
            <Button
              size="sm"
              onClick={() => handleCopy(snippetText, "接入配置")}
              title="复制当前接入配置"
            >
              <Copy className="h-3 w-3" />
            </Button>
          </div>
        </div>
        <pre className="num max-h-56 overflow-auto rounded-sm border border-line bg-canvas p-3 text-2xs text-muted">
          {snippetText}
        </pre>
        {mcpStatus?.tools_rest_endpoint && (
          <div className="num space-y-0.5 rounded-sm border border-line bg-canvas px-2.5 py-2 text-2xs text-muted">
            <div>MCP JSON-RPC：{mcpStatus.rpc_endpoint}</div>
            <div>Open REST 网关：{mcpStatus.tools_rest_endpoint}</div>
            <div className="flex items-center justify-between gap-2">
              <span className="truncate">REST 批量读取 · {mcpStatus.tools_rest_endpoint}/batch</span>
              <span className="tag shrink-0 text-2xs">
                {mcpStatus.auth_required ? "需 Bearer/API-Key" : "本机免密直连"}
              </span>
            </div>
          </div>
        )}
      </div>

      {/* MCP 只读资源直读面板 */}
      {(mcpStatus?.resources?.length || 0) > 0 && (
        <div className="rounded-sm border border-line bg-canvas p-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium text-fg-strong">
              MCP 只读数据资源 URI（{mcpStatus?.resources?.length || 0} 项 +{" "}
              {mcpStatus?.resource_templates?.length || 0} 模板）
            </span>
            <span className="text-2xs text-faint">点击直接触发 resources/read</span>
          </div>
          <div className="mt-2 max-h-44 space-y-1 overflow-y-auto">
            {(mcpStatus?.resources || []).map((r) => {
              const isReading = busyKey === `res:${r.uri}`;
              return (
                <div
                  key={r.uri}
                  className="flex items-center justify-between gap-2 rounded-xs px-1.5 py-1 text-2xs hover:bg-panel"
                >
                  <div className="min-w-0 flex-1">
                    <div className="num truncate text-accent">{r.uri}</div>
                    <div className="truncate text-muted">{r.name}</div>
                  </div>
                  <Button
                    size="sm"
                    loading={isReading}
                    disabled={Boolean(busyKey && !isReading)}
                    onClick={() => void runReadResource(r.uri, r.name)}
                    className="h-6 shrink-0 px-2 text-2xs"
                  >
                    读取
                  </Button>
                </div>
              );
            })}
            {(mcpStatus?.resource_templates || []).map((rt) => {
              const resolvedUri = rt.uriTemplate
                .replace("{symbol}", encodeURIComponent(activeSymbol))
                .replace("{page_id}", "sentiment");
              const isReading = busyKey === `res:${resolvedUri}`;
              return (
                <div
                  key={rt.uriTemplate}
                  className="flex items-center justify-between gap-2 rounded-xs px-1.5 py-1 text-2xs hover:bg-panel"
                >
                  <div className="min-w-0 flex-1">
                    <div className="num truncate text-ok">{rt.uriTemplate}</div>
                    <div className="truncate text-muted">{rt.name}</div>
                  </div>
                  <Button
                    size="sm"
                    loading={isReading}
                    disabled={Boolean(busyKey && !isReading)}
                    onClick={() => void runReadResource(resolvedUri, rt.name)}
                    className="h-6 shrink-0 px-2 text-2xs"
                  >
                    试读
                  </Button>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 扶摇远端六域 MCP 卡片（始终展示本地配置状态，探测后补充六域工具与耗时） */}
      <div className="rounded-sm border border-line bg-canvas p-3 text-xs">
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium text-fg-strong">同花顺·扶摇远端六域 MCP</span>
          <span
            className={`tag text-2xs ${
              fuyaoProbe
                ? fuyaoProbe.online
                  ? "border-[var(--color-ok)] text-ok"
                  : "border-[var(--color-warn)] text-warn"
                : fuyaoLocal?.configured && !fuyaoLocal.daily_limited
                  ? "border-[var(--color-ok)]/60 text-ok"
                  : "border-line text-muted"
            }`}
          >
            {fuyaoProbe
              ? fuyaoProbe.online
                ? `在线 · ${fuyaoProbe.tools.length} 工具`
                : fuyaoProbe.configured
                  ? "未连通"
                  : "未配置 Key"
              : fuyaoLocal?.daily_limited
                ? "今日限额"
                : fuyaoLocal?.configured
                  ? fuyaoLocal.cached_online
                    ? `已缓存连通 · ${fuyaoLocal.cached_tool_count} 工具`
                    : "已配置 Key（待探测）"
                  : "未配置 Key"}
          </span>
        </div>
        <p className="mt-1 text-2xs text-muted">
          {fuyaoProbe
            ? fuyaoProbe.message
            : fuyaoLocal?.configured
              ? `已挂载免费开发者 Key（${fuyaoLocal.endpoint}），支持 a-share / index / fund / meta / futures / options 六域直连。`
              : "尚未配置免费 API Key，可在系统配置页填入。其他本地数据源和工具不受影响。"}
        </p>
        {fuyaoProbe?.domains && Object.keys(fuyaoProbe.domains).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {Object.entries(fuyaoProbe.domains).map(([dom, cnt]) => {
              const lat = fuyaoProbe.domain_latencies_ms?.[dom];
              return (
                <span
                  key={dom}
                  className={`tag num text-2xs ${
                    cnt > 0 ? "border-accent/60 text-fg" : "border-line text-faint"
                  }`}
                >
                  {dom}: {cnt}
                  {lat !== undefined ? ` (${lat}ms)` : ""}
                </span>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
