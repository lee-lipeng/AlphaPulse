import { Activity, AlertTriangle, RefreshCw, RotateCcw } from "lucide-react";
import { Button, Panel, SecretInput, Switch } from "../components/ui/primitives";
import { api } from "../lib/api";
import { toast } from "../stores/toast";
import { CAPABILITY_LABELS } from "./SettingsPage.state";
import type { useSettingsPageState } from "./SettingsPage.state";
import { renderDataLake } from "./SettingsPage.DataLake";

export function renderProviders(state: NonNullable<ReturnType<typeof useSettingsPageState>>) {
  const {
    fuyaoKey, setFuyaoKey, busyAction, settingsTab, healthQuery, diagnosticsQuery, diagnostics,
    handleSaveFuyao, handleSyncSecurities, providers, reloadingPlugins, plugins,
    pluginLoadErrors, pluginsDir, invalidateAfterPluginChange, handleReloadPlugins,
  } = state;
  return (<>

      {/* 3. 数据源路由与健康表格 */}
      {settingsTab === "data" && (
      <section className="panel">
        <div className="panel-head flex-wrap py-1.5">
          <span className="panel-title">零付费数据源路由</span>
          <div className="flex flex-wrap items-center gap-2">
            <form onSubmit={(e) => void handleSaveFuyao(e)} className="flex items-center gap-1.5">
              <SecretInput
                controlSize="sm"
                value={fuyaoKey}
                onChange={(e) => setFuyaoKey(e.target.value)}
                placeholder="fuyao.aicubes.cn 免费 API Key"
                className="w-64"
              />
              <Button
                type="submit"
                size="sm"
                variant="primary"
                loading={busyAction === "fuyao"}
                disabled={Boolean(busyAction)}
              >
                保存扶摇 Key
              </Button>
            </form>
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

        <div className="overflow-x-auto">
          <table className="dt">
            <thead>
              <tr>
                <th>数据源</th>
                <th>优先级</th>
                <th>状态</th>
                <th className="text-right">调用 / 成功率</th>
                <th className="text-right">均耗</th>
                <th>能力</th>
              </tr>
            </thead>
            <tbody>
              {providers.map((p) => (
                <tr key={p.provider_id}>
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
                    {(() => {
                      const isDegraded =
                        p.available &&
                        p.health.state === "closed" &&
                        p.health.total_calls >= 3 &&
                        p.health.success_rate < 60;
                      const dotBg = !p.available
                        ? "var(--color-disabled)"
                        : p.health.state !== "closed"
                          ? "var(--color-danger)"
                          : isDegraded
                            ? "var(--color-warn)"
                            : "var(--color-ok)";
                      const textCls = !p.available
                        ? "text-faint"
                        : p.health.state !== "closed"
                          ? "text-danger"
                          : isDegraded
                            ? "text-warn"
                            : "text-fg";
                      const statusText = !p.available
                        ? "待配置 Key"
                        : p.health.state !== "closed"
                          ? `熔断 (${p.health.state})`
                          : isDegraded
                            ? "部分降级"
                            : "正常";
                      return (
                        <span className="inline-flex items-center gap-1.5 text-sm">
                          <span className="dot" style={{ background: dotBg }} />
                          <span className={textCls}>{statusText}</span>
                          {p.health.state !== "closed" && (
                            <button
                              type="button"
                              onClick={() =>
                                api
                                  .resetProviderBreaker(p.provider_id)
                                  .then(() => {
                                    void healthQuery.refetch();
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
                      );
                    })()}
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
                        <span key={cap} className="tag text-2xs" title={cap}>
                          {CAPABILITY_LABELS[cap] || cap}
                        </span>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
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
                  后台定时调度器 ({diagnostics.scheduler_running ? "运行中" : "未启动"} ·{" "}
                  {diagnostics.scheduler_jobs.length} 项作业)
                </div>
                <div className="overflow-x-auto">
                  <table className="dt w-full text-2xs">
                    <thead>
                      <tr>
                        <th>作业 ID</th>
                        <th>触发器</th>
                        <th>上次状态</th>
                        <th className="text-right">上次执行 / 耗时</th>
                        <th className="text-right">下次触发时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {diagnostics.scheduler_jobs.map((job) => (
                        <tr key={job.id}>
                          <td className="num font-medium text-fg-strong">{job.id}</td>
                          <td className="num text-muted">{job.trigger}</td>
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
                              <span className="text-faint">待首次触发</span>
                            )}
                          </td>
                          <td className="num whitespace-nowrap text-right text-muted">
                            {job.last_run_at ? (
                              <>
                                <span>{job.last_run_at.slice(5)}</span>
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
                            {job.next_run_time || "—"}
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
