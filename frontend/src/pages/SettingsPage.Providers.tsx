import { Fragment } from "react";
import { Activity, AlertTriangle, CheckCircle2, KeyRound, RefreshCw, RotateCcw, Trash2 } from "lucide-react";
import { Button, ConfirmPopover, Panel, SecretInput, Switch } from "../components/ui/primitives";
import { api } from "../lib/api";
import { formatSchedule } from "../lib/format";
import { toast } from "../stores/toast";
import { CAPABILITY_LABELS } from "../lib/dataCatalog";
import type { useSettingsPageState } from "./SettingsPage.state";
import { renderDataLake } from "./SettingsPage.DataLake";

export function renderProviders(state: NonNullable<ReturnType<typeof useSettingsPageState>>) {
  const {
    providerKeyDrafts, setProviderKeyDraft, editingKeyProviderId, toggleProviderKeyEditor,
    closeProviderKeyEditor, busyAction, settingsTab, healthQuery, providersQuery, diagnosticsQuery,
    diagnostics, handleSaveProviderKey, handleClearProviderKey, handleSyncSecurities, providers,
    reloadingPlugins, plugins, pluginLoadErrors, pluginsDir, invalidateAfterPluginChange,
    handleReloadPlugins,
  } = state;

  const keyProviders = providers.filter((p) => p.requires_api_key);
  const configuredKeyCount = keyProviders.filter(
    (p) => p.has_api_key ?? (p.available || Boolean(p.daily_limited))
  ).length;
  const pendingKeyCount = keyProviders.length - configuredKeyCount;

  return (<>

      {/* 3. 数据源路由与健康表格（各需 Key 数据源在对应行内一一配置） */}
      {settingsTab === "data" && (
      <section className="panel">
        <div className="panel-head flex-wrap py-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="panel-title">零付费数据源路由</span>
            {providers.length > 0 && (
              <span className="num panel-meta">共 {providers.length} 源</span>
            )}
            {keyProviders.length > 0 && (
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-2xs font-medium ${
                  pendingKeyCount > 0
                    ? "border-warn/40 bg-warn/10 text-warn"
                    : "border-ok/35 bg-ok/10 text-ok"
                }`}
              >
                <KeyRound className="h-3 w-3 shrink-0" aria-hidden="true" />
                {pendingKeyCount > 0
                  ? `${pendingKeyCount} 源待配置 Key`
                  : `需 Key 源 ${configuredKeyCount}/${keyProviders.length} 已就绪`}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              loading={busyAction === "sync-sec"}
              disabled={Boolean(busyAction)}
              onClick={() => void handleSyncSecurities()}
            >
              {busyAction !== "sync-sec" && <RefreshCw className="h-3 w-3" />}
              同步证券目录
            </Button>
          </div>
        </div>

        <div className="@container/providers overflow-x-auto">
          <table className="dt">
            <thead>
              <tr>
                <th>数据源</th>
                <th>优先级</th>
                <th>状态</th>
                <th>凭据</th>
                <th className="text-right">调用 / 成功率</th>
                <th className="text-right">均耗</th>
                <th>能力</th>
              </tr>
            </thead>
            <tbody>
              {providers.map((p) => {
                const hasKey = p.has_api_key ?? (p.available || Boolean(p.daily_limited));
                const isEditingKey = editingKeyProviderId === p.provider_id;
                const isSavingThisKey = busyAction === `provider-key:${p.provider_id}`;
                const draftValue = providerKeyDrafts[p.provider_id] ?? "";
                const needsKeySetup = p.requires_api_key && !hasKey;
                const isDegraded =
                  p.available &&
                  p.health.state === "closed" &&
                  p.health.total_calls >= 3 &&
                  p.health.success_rate < 60;
                const dotBg = !p.enabled
                  ? "var(--color-disabled)"
                  : needsKeySetup
                    ? "var(--color-warn)"
                    : p.daily_limited
                      ? "var(--color-warn)"
                      : !p.available
                        ? "var(--color-disabled)"
                        : p.health.state !== "closed"
                          ? "var(--color-danger)"
                          : isDegraded
                            ? "var(--color-warn)"
                            : "var(--color-ok)";
                const textCls = !p.enabled
                  ? "text-faint"
                  : needsKeySetup || p.daily_limited
                    ? "text-warn"
                    : !p.available
                      ? "text-faint"
                      : p.health.state !== "closed"
                        ? "text-danger"
                        : isDegraded
                          ? "text-warn"
                          : "text-fg";
                const statusText = !p.enabled
                  ? "已停用"
                  : needsKeySetup
                    ? "待配置 Key"
                    : p.daily_limited
                      ? "今日限额"
                      : !p.available
                        ? "暂不可用"
                        : p.health.state !== "closed"
                          ? `熔断 (${p.health.state})`
                          : isDegraded
                            ? "部分降级"
                            : "正常";

                return (
                  <Fragment key={p.provider_id}>
                    <tr className={isEditingKey ? "bg-surface/40" : ""}>
                      <td className="whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="font-medium text-fg-strong">{p.name}</span>
                          {p.health.last_error && (
                            <span
                              className="max-w-[180px] truncate rounded-xs border border-danger/35 bg-danger/10 px-1.5 py-0.2 text-2xs text-danger"
                              title={p.health.last_error}
                            >
                              最近报错（悬停看详情）
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="num whitespace-nowrap text-muted">P{p.priority}</td>
                      <td className="whitespace-nowrap">
                        <span
                          className="inline-flex items-center gap-1.5 text-sm"
                          title={
                            p.daily_limited
                              ? "当日免费额度已用尽，次日自动恢复"
                              : undefined
                          }
                        >
                          <span className="dot" style={{ background: dotBg }} />
                          {needsKeySetup ? (
                            <button
                              type="button"
                              onClick={() => toggleProviderKeyEditor(p.provider_id)}
                              className="text-warn underline-offset-2 hover:underline"
                            >
                              {statusText}
                            </button>
                          ) : (
                            <span className={textCls}>{statusText}</span>
                          )}
                          {p.health.state !== "closed" && (
                            <button
                              type="button"
                              onClick={() =>
                                api
                                  .resetProviderBreaker(p.provider_id)
                                  .then(() => {
                                    void healthQuery.refetch();
                                    void providersQuery.refetch();
                                    toast.ok(`已重置 ${p.name} 熔断器并恢复探测`);
                                  })
                                  .catch((err: unknown) =>
                                    toast.error((err as Error).message || "重置失败")
                                  )
                              }
                              aria-label={`重置 ${p.name} 熔断器`}
                              className="inline-flex items-center gap-1 rounded-xs border border-warn/60 bg-warn/10 px-1.5 py-0.5 text-2xs font-medium text-warn hover:bg-warn/20"
                              title="手动重置熔断状态，立即允许下次行情请求重新探测该数据源"
                            >
                              <RotateCcw className="h-3 w-3" />
                              重置熔断
                            </button>
                          )}
                        </span>
                      </td>
                      <td className="whitespace-nowrap">
                        {!p.requires_api_key ? (
                          <span className="text-2xs text-faint">免 Key</span>
                        ) : !hasKey ? (
                          <button
                            type="button"
                            aria-expanded={isEditingKey}
                            aria-label={`配置 ${p.name} API Key`}
                            onClick={() => toggleProviderKeyEditor(p.provider_id)}
                            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-2xs font-medium transition-colors ${
                              isEditingKey
                                ? "border-accent bg-accent-soft text-accent-strong"
                                : "border-warn/45 bg-warn/10 text-warn hover:bg-warn/20"
                            }`}
                          >
                            <KeyRound className="h-3 w-3 shrink-0" aria-hidden="true" />
                            <span>{isEditingKey ? "收起配置" : "配置 Key"}</span>
                          </button>
                        ) : (
                          <div className="inline-flex items-center gap-1.5">
                            <span
                              className="num inline-flex items-center gap-1 rounded-full border border-ok/35 bg-ok/10 px-2 py-0.5 text-2xs font-medium text-ok"
                              title={
                                p.api_key_masked
                                  ? `已配置加密凭据：${p.api_key_masked}`
                                  : "已配置加密凭据"
                              }
                            >
                              <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
                              <span>{p.api_key_masked || "已配置"}</span>
                            </span>
                            <button
                              type="button"
                              aria-expanded={isEditingKey}
                              aria-label={`修改 ${p.name} API Key`}
                              onClick={() => toggleProviderKeyEditor(p.provider_id)}
                              className={`rounded-xs border px-1.5 py-0.5 text-2xs transition-colors ${
                                isEditingKey
                                  ? "border-accent bg-accent-soft text-accent-strong"
                                  : "border-line bg-surface/70 text-muted hover:border-line-hover hover:text-fg-strong"
                              }`}
                            >
                              {isEditingKey ? "收起" : "修改"}
                            </button>
                          </div>
                        )}
                      </td>
                      <td className="num whitespace-nowrap text-right text-fg">
                        {p.health.total_calls} / {p.health.success_rate}%
                      </td>
                      <td className="num whitespace-nowrap text-right text-muted">
                        {p.health.avg_latency_ms}ms
                      </td>
                      <td>
                        <div className="flex max-w-[260px] flex-wrap gap-1">
                          {p.capabilities.map((cap) => (
                            <span key={cap} className="tag text-2xs" title={CAPABILITY_LABELS[cap] || cap}>
                              {CAPABILITY_LABELS[cap] || cap}
                            </span>
                          ))}
                        </div>
                      </td>
                    </tr>

                    {p.requires_api_key && isEditingKey && (
                      <tr className="bg-canvas/45 hover:!bg-canvas/45">
                        <td colSpan={7} className="!h-auto !px-3.5 !py-2.5">
                          <div className="sticky left-3.5 flex w-[min(76rem,calc(100cqw-1.75rem))] flex-wrap items-center whitespace-normal @min-[56rem]/providers:mx-auto gap-x-5 gap-y-2.5 rounded-[var(--radius-md)] border border-accent/30 bg-panel px-4 py-3">
                            <div className="min-w-0 flex-[1_1_24rem] space-y-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-fg-strong">
                                  <KeyRound className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                                  <span>{p.name} · API Key</span>
                                </span>
                                {hasKey && p.api_key_masked && (
                                  <span className="num rounded-full border border-ok/30 bg-ok/10 px-2 py-px text-2xs text-ok">
                                    当前：{p.api_key_masked}
                                  </span>
                                )}
                              </div>
                              <p className="text-2xs leading-relaxed text-muted">
                                {p.api_key_hint ||
                                  "API Key 将采用本地 AES-256 加密存储，保存后即时热生效并自动重置熔断状态。"}
                              </p>
                            </div>

                            <form
                              onSubmit={(e) => void handleSaveProviderKey(p, e)}
                              className="flex min-w-0 flex-[1.25_1_31rem] flex-wrap items-center gap-2 [&>div:first-child]:min-w-0 [&>div:first-child]:flex-[1_1_16rem]"
                            >
                              <SecretInput
                                controlSize="sm"
                                autoFocus
                                aria-label={`${p.name} API Key`}
                                value={draftValue}
                                onChange={(e) =>
                                  setProviderKeyDraft(p.provider_id, e.target.value)
                                }
                                placeholder={
                                  hasKey
                                    ? "输入新 Key 覆盖当前配置"
                                    : p.api_key_placeholder || `输入 ${p.name} API Key`
                                }
                                className="w-full min-w-0"
                              />
                              <Button
                                type="submit"
                                size="sm"
                                variant="primary"
                                loading={isSavingThisKey}
                                disabled={Boolean(busyAction) || !draftValue.trim()}
                              >
                                保存 Key
                              </Button>
                              {hasKey && (
                                <ConfirmPopover
                                  align="right"
                                  confirmVariant="danger"
                                  title={`确定清除 ${p.name} API Key？`}
                                  description="清除后将停用该数据源依赖 Key 的通道，行情自动回退至其他零付费数据源。"
                                  confirmLabel="确定清除"
                                  cancelLabel="取消"
                                  onConfirm={() => handleClearProviderKey(p)}
                                >
                                  {(triggerProps) => (
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      disabled={Boolean(busyAction)}
                                      className="hover:text-danger"
                                      {...triggerProps}
                                    >
                                      <Trash2 className="h-3 w-3" />
                                      清除
                                    </Button>
                                  )}
                                </ConfirmPopover>
                              )}
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={isSavingThisKey}
                                onClick={closeProviderKeyEditor}
                              >
                                取消
                              </Button>
                            </form>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      )}

      {/* 4. 插件管理与实时运行态诊断 */}
      {settingsTab === "plugins" && (
      <>
      <Panel
        title="已注册插件"
        meta={`${plugins.length} 项 · 覆盖数据源 / 策略 / 推送 / 指标 / 工具`}
        actions={
          <div className="flex items-center gap-2">
            <span className="num panel-meta hidden truncate sm:inline">外部目录：{pluginsDir}</span>
            <Button
              size="sm"
              loading={reloadingPlugins}
              onClick={() => void handleReloadPlugins()}
              title="重新扫描 plugins/ 目录热重载外部插件，无需重启服务"
            >
              {!reloadingPlugins && <RefreshCw className="h-3 w-3" />}
              热重载插件
            </Button>
          </div>
        }
      >
        {pluginLoadErrors.length > 0 && (
          <div className="space-y-1.5 border-b border-line bg-danger/5 px-3.5 py-2.5 text-xs">
            <div className="flex items-center gap-1.5 font-medium text-danger">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              检测到 {pluginLoadErrors.length} 个外部插件加载失败（已自动隔离，不影响主服务）
            </div>
            {pluginLoadErrors.map((err, idx) => (
              <div key={`${err.category}-${err.file}-${idx}`} className="num text-2xs text-muted">
                [{err.category}] {err.file}：{err.error}
              </div>
            ))}
          </div>
        )}
        <div className="grid grid-cols-1 gap-px bg-line @[560px]/main:grid-cols-2 @[1020px]/main:grid-cols-3">
          {plugins.map((plg) => (
            <div
              key={`${plg.category}-${plg.plugin_id}`}
              className="flex items-start justify-between gap-3 bg-panel px-3.5 py-2.5"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="truncate text-sm font-medium text-fg-strong">{plg.name}</span>
                  <span className="tag num shrink-0">{plg.category}</span>
                </div>
                {plg.description && (
                  <p className="mt-1 line-clamp-2 text-2xs leading-relaxed text-muted">
                    {plg.description}
                  </p>
                )}
                <div className="mt-1 flex items-center gap-2 text-2xs text-faint">
                  <span>{plg.builtin ? "内置" : "外部插件"}</span>
                  <span>·</span>
                  <span className="num">v{plg.version}</span>
                  {plg.author && (
                    <>
                      <span>·</span>
                      <span className="truncate">{plg.author}</span>
                    </>
                  )}
                </div>
              </div>
              <Switch
                on={plg.enabled}
                onChange={() => {
                  api
                    .togglePlugin(plg.category, plg.plugin_id, !plg.enabled)
                    .then(async () => {
                      await invalidateAfterPluginChange();
                      toast.ok(`插件「${plg.name}」已${!plg.enabled ? "启用" : "停用"}并持久化`, {
                        durationMs: 1800,
                      });
                    })
                    .catch((err: unknown) =>
                      toast.error((err as Error).message || "切换插件状态失败")
                    );
                }}
                title={plg.enabled ? "停用插件" : "启用插件"}
              />
            </div>
          ))}
        </div>
      </Panel>

      {/* 运行态性能与资源诊断面板 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Activity className="h-3.5 w-3.5 text-accent" />
            系统运行状态
          </span>
        }
        meta={
          diagnostics
            ? `v${diagnostics.version} · ${diagnostics.today_cn} · ${diagnostics.is_trading_day ? "交易日" : "休市日"}`
            : "加载中..."
        }
        actions={
          <Button
            size="sm"
            onClick={() => void diagnosticsQuery.refetch()}
            loading={diagnosticsQuery.isFetching}
          >
            {!diagnosticsQuery.isFetching && <RefreshCw className="h-3 w-3" />}
            刷新诊断
          </Button>
        }
      >
        {diagnostics ? (
          <div className="space-y-3 p-3.5 text-xs">
            <div className="grid grid-cols-2 gap-2.5 md:grid-cols-4">
              <div className="rounded-sm border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">L1 内存缓存命中率</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.cache.hit_rate_pct.toFixed(1)}%
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  键 {diagnostics.cache.entries}/{diagnostics.cache.max_items} · 并发{" "}
                  {diagnostics.cache.inflight}
                </div>
              </div>
              <div className="rounded-sm border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">WebSocket 广播枢纽</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.websocket_hub.active_connections} 连接
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  合集 {diagnostics.websocket_hub.unique_subscribed_symbols} 标的 · 推送{" "}
                  {diagnostics.websocket_hub.broadcast_ticks} 帧
                </div>
              </div>
              <div className="rounded-sm border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">当日 LLM Token 消耗</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.llm_usage.tokens_used.toLocaleString("zh-CN")}
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  {diagnostics.llm_usage.requests} 次请求 · 占比{" "}
                  {diagnostics.llm_usage.utilization_pct.toFixed(1)}%
                </div>
              </div>
              <div className="rounded-sm border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">DuckDB 数据湖快照</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.lake_stats.covered_symbols.toLocaleString("zh-CN")} 标的
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  日线 {diagnostics.lake_stats.daily_bar_rows.toLocaleString("zh-CN")} 行
                </div>
              </div>
            </div>

            {diagnostics.scheduler_jobs.length > 0 && (
              <div>
                <div className="mb-1.5 text-2xs font-medium text-muted">
                  后台定时任务 ({diagnostics.scheduler_running ? "运行中" : "未启动"} ·{" "}
                  {diagnostics.scheduler_jobs.length} 项任务)
                </div>
                <div className="overflow-x-auto">
                  <table className="dt w-full text-2xs">
                    <thead>
                      <tr>
                        <th>任务内容</th>
                        <th>执行频率</th>
                        <th>上次状态</th>
                        <th className="text-right">上次执行 / 耗时</th>
                        <th className="text-right">下次执行时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {diagnostics.scheduler_jobs.map((job) => (
                        <tr key={job.id}>
                          <td className="font-medium text-fg-strong">{job.description || "后台定时任务"}</td>
                          <td className="whitespace-nowrap text-muted">{formatSchedule(job)}</td>
                          <td className="whitespace-nowrap">
                            {job.last_status === "ok" ? (
                              <span className="rounded-xs border border-ok/40 bg-ok/10 px-1.5 py-0.2 text-2xs text-ok">
                                正常{job.run_count ? ` (${job.run_count})` : ""}
                              </span>
                            ) : job.last_status === "error" ? (
                              <span
                                className="rounded-xs border border-danger/40 bg-danger/10 px-1.5 py-0.2 text-2xs text-danger"
                                title={job.last_error || "最近一次执行失败"}
                              >
                                异常（悬停详情）
                              </span>
                            ) : (
                              <span className="text-faint">等待首次执行</span>
                            )}
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            {job.last_run_at ? (
                              <>
                                <span>{job.last_run_at.slice(5, 19).replace("T", " ")}</span>
                                {job.last_duration_ms != null && (
                                  <span className="ml-1 text-faint">
                                    ({job.last_duration_ms >= 1000
                                      ? `${(job.last_duration_ms / 1000).toFixed(1)}s`
                                      : `${job.last_duration_ms}ms`})
                                  </span>
                                )}
                              </>
                            ) : (
                              "—"
                            )}
                          </td>
                          <td className="num text-right text-faint">
                            {job.next_run_time?.slice(5, 19).replace("T", " ") || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="p-4 text-xs text-faint">正在采集引擎缓存、WS 枢纽与调度器指标…</div>
        )}
      </Panel>
      </>
      )}

      {/* 5. V4 本地 DuckDB 数据湖 12 表健康体检与一键补齐 */}
      {renderDataLake(state)}
    </>);
}
