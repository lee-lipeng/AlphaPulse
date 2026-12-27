/**
 * L1 运行时配置中心管理面板（RuntimeConfigPanel · Phase 1/4）：
 * 将原先分散硬编码的交易摩擦成本、9 大黑天鹅阈值与 27 项后台定时任务开放为在线热配置。
 */

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, RotateCcw, Save, ShieldAlert, Sliders } from "lucide-react";
import { api } from "../../lib/api";
import { queryKeys } from "../../lib/queryKeys";
import { toast } from "../../stores/toast";
import { Button, ConfirmPopover, DataState, NumberInput, Panel } from "../ui/primitives";

export function RuntimeConfigPanel() {
  const queryClient = useQueryClient();
  const cfgQuery = useQuery({
    queryKey: queryKeys.runtimeConfig(),
    queryFn: ({ signal }) => api.getRuntimeConfig({ signal }),
    staleTime: 30_000,
  });

  const effective = cfgQuery.data?.effective;

  const [commissionBps, setCommissionBps] = useState("2.5");
  const [stampBps, setStampBps] = useState("5.0");
  const [slippageBps, setSlippageBps] = useState("10.0");
  const [vixWarn, setVixWarn] = useState("28");
  const [hyOas, setHyOas] = useState("5.0");
  const [tipsPct, setTipsPct] = useState("2.4");
  const [jobToggles, setJobToggles] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!effective) return;
    setCommissionBps(String(Number((effective.trading_cost.commission_rate * 10000).toFixed(2))));
    setStampBps(String(Number((effective.trading_cost.stamp_tax_rate * 10000).toFixed(2))));
    setSlippageBps(String(effective.trading_cost.default_slippage_bps));
    setVixWarn(String(effective.black_swan.vix_warn));
    setHyOas(String(effective.black_swan.hy_oas_pct));
    setTipsPct(String(effective.black_swan.real_10y_tips_pct));
    const map: Record<string, boolean> = {};
    for (const [jid, jcfg] of Object.entries(effective.scheduler_jobs || {})) {
      map[jid] = Boolean(jcfg.enabled);
    }
    setJobToggles(map);
  }, [effective]);

  const saveMut = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateRuntimeConfig(patch),
    onSuccess: () => {
      toast.ok("L1 运行时配置已热生效并持久化（调度任务已同步重排）");
      void queryClient.invalidateQueries({ queryKey: queryKeys.runtimeConfig() });
    },
    onError: (e: Error) => toast.error(e.message || "保存运行时配置失败"),
  });

  const resetMut = useMutation({
    mutationFn: () => api.resetRuntimeConfig(),
    onSuccess: () => {
      toast.ok("已恢复 L1 运行时配置至出厂默认基线");
      void queryClient.invalidateQueries({ queryKey: queryKeys.runtimeConfig() });
    },
    onError: (e: Error) => toast.error(e.message || "重置失败"),
  });

  const handleSaveAll = () => {
    const schedulerPatch: Record<string, { enabled: boolean }> = {};
    for (const [jid, enabled] of Object.entries(jobToggles)) {
      schedulerPatch[jid] = { enabled };
    }
    saveMut.mutate({
      trading_cost: {
        commission_rate: Math.max(0, Number(commissionBps.trim() || "2.5")) / 10000,
        stamp_tax_rate: Math.max(0, Number(stampBps.trim() || "5")) / 10000,
        default_slippage_bps: Math.max(0, Number(slippageBps.trim() || "10")),
      },
      black_swan: {
        vix_warn: Math.max(18, Number(vixWarn) || 28),
        hy_oas_pct: Math.max(3, Number(hyOas) || 5.0),
        real_10y_tips_pct: Math.max(1, Number(tipsPct) || 2.4),
      },
      scheduler_jobs: schedulerPatch,
    });
  };

  return (
    <DataState
      loading={cfgQuery.isLoading && !effective}
      error={cfgQuery.error}
      onRetry={() => void cfgQuery.refetch()}
    >
      {effective && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-panel px-3.5 py-2.5">
            <div>
              <h2 className="text-sm font-semibold text-fg-strong">
                L1 统一运行时配置中心（去硬编码 · 支持热生效）
              </h2>
              <p className="text-xs text-muted">
                集中管理全站单源宽基 ETF 目录（{effective.broad_etf_catalog.length} 只）、统一交易摩擦成本、黑天鹅预警红线与{" "}
                {Object.keys(effective.scheduler_jobs).length} 项后台定时任务开关。
              </p>
            </div>
            <div className="flex items-center gap-2">
              <ConfirmPopover
                title="重置全部 L1 运行时配置？"
                description="将交易成本、黑天鹅阈值与定时任务开关恢复为出厂默认值。"
                confirmLabel="确认重置"
                onConfirm={() => resetMut.mutate()}
              >
                {(triggerProps) => (
                  <Button {...triggerProps} size="sm" loading={resetMut.isPending}>
                    <RotateCcw className="h-3.5 w-3.5" />
                    恢复默认
                  </Button>
                )}
              </ConfirmPopover>
              <Button variant="primary" size="sm" loading={saveMut.isPending} onClick={handleSaveAll}>
                <Save className="h-3.5 w-3.5" />
                保存并热生效
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 @[960px]/main:grid-cols-2">
            <Panel
              title="统一 A 股交易摩擦成本（回测 · 选股 · 自进化同口径）"
              meta={<Sliders className="h-3.5 w-3.5 text-accent" />}
            >
              <div className="grid grid-cols-3 gap-3 p-3">
                <label className="space-y-1 text-xs text-muted">
                  <span>双向佣金 (万分之)</span>
                  <NumberInput value={commissionBps} onChange={setCommissionBps} step={0.5} min={0} max={30} />
                </label>
                <label className="space-y-1 text-xs text-muted">
                  <span>卖出印花税 (万分之)</span>
                  <NumberInput value={stampBps} onChange={setStampBps} step={0.5} min={0} max={30} />
                </label>
                <label className="space-y-1 text-xs text-muted">
                  <span>默认单边滑点 (bps)</span>
                  <NumberInput value={slippageBps} onChange={setSlippageBps} step={1} min={0} max={100} />
                </label>
              </div>
            </Panel>

            <Panel
              title="全球宏观黑天鹅核心预警阈值"
              meta={<ShieldAlert className="h-3.5 w-3.5 text-warn" />}
            >
              <div className="grid grid-cols-3 gap-3 p-3">
                <label className="space-y-1 text-xs text-muted">
                  <span>VIX 警戒线</span>
                  <NumberInput value={vixWarn} onChange={setVixWarn} step={1} min={18} max={50} />
                </label>
                <label className="space-y-1 text-xs text-muted">
                  <span>美高收益利差 (%)</span>
                  <NumberInput value={hyOas} onChange={setHyOas} step={0.2} min={3} max={12} />
                </label>
                <label className="space-y-1 text-xs text-muted">
                  <span>10Y TIPS 警戒 (%)</span>
                  <NumberInput value={tipsPct} onChange={setTipsPct} step={0.1} min={1} max={5} />
                </label>
              </div>
            </Panel>
          </div>

          <Panel
            title={`后台定时任务调度总控（共 ${Object.keys(effective.scheduler_jobs).length} 项）`}
            meta={<Clock className="h-3.5 w-3.5 text-accent" />}
          >
            <div className="overflow-x-auto">
              <table className="dt">
                <thead>
                  <tr>
                    <th className="w-16">状态</th>
                    <th>任务 ID</th>
                    <th>功能说明</th>
                    <th>触发规则</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(effective.scheduler_jobs).map(([jid, jcfg]) => {
                    const enabled = jobToggles[jid] ?? jcfg.enabled;
                    return (
                      <tr key={jid}>
                        <td>
                          <input
                            type="checkbox"
                            checked={enabled}
                            onChange={(e) =>
                              setJobToggles((prev) => ({ ...prev, [jid]: e.target.checked }))
                            }
                            aria-label={`启用任务 ${jid}`}
                            className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                          />
                        </td>
                        <td className="num text-xs text-fg">{jid}</td>
                        <td className="text-xs text-muted">{jcfg.description || "—"}</td>
                        <td className="num text-xs text-faint">
                          {jcfg.trigger === "cron"
                            ? `CRON ${jcfg.cron_expr || ""}`
                            : `每 ${jcfg.interval_seconds || 60}s`}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
      )}
    </DataState>
  );
}
