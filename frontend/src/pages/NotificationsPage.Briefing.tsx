import { ShieldAlert, Trash2 } from "lucide-react";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import { Button, Panel, SecuritySearchInput, Select, Switch } from "../components/ui/primitives";
import { api } from "../lib/api";
import { toast } from "../stores/toast";
import { COMPOSITE_METRICS, COMPOSITE_PRESETS, RULE_TYPE_LABELS } from "./NotificationsPage.state";
import type { useNotificationsPageState } from "./NotificationsPage.state";

export function renderBriefing(state: NonNullable<ReturnType<typeof useNotificationsPageState>>) {
  const {  rulesQuery, showBriefPreview, editingRuleId, setEditingRuleId, editRuleThr, setEditRuleThr,
    editRuleCd, setEditRuleCd, newRuleType, setNewRuleType, newRuleSym, setNewRuleSym,
    newRuleSymRes, setNewRuleSymRes, newRuleThr, setNewRuleThr, newRuleCd, setNewRuleCd,
    newRuleNote, setNewRuleNote, ruleScopeFilter, setRuleScopeFilter, cleaningStaleRules,
    compOpen, setCompOpen, compSymbol, setCompSymbol, compSymRes, setCompSymRes, compLabel,
    setCompLabel, compCd, setCompCd, compConds, setCompConds, savingComp, setSavingComp,
    briefQuery, alertRules, staleCustomRules, handleCleanStaleRules, globalRulesCount,
    customRulesCount, filteredAlertRules, handleToggleRule,
  } = state;
  return (<>

      {/* V4 个人专属战术简报实时预览 */}
      {showBriefPreview && (
        <Panel
          title="个人专属自选+持仓战术作战简报（实时预览）"
          meta={briefQuery.data ? `截至 ${briefQuery.data.as_of}` : "加载中..."}
          actions={
            <Button size="sm" onClick={() => void briefQuery.refetch()} loading={briefQuery.isFetching}>
              刷新简报
            </Button>
          }
        >
          <div className="p-3.5 text-xs">
            {briefQuery.data ? (
              <MarkdownLite text={briefQuery.data.markdown_body} />
            ) : (
              <div className="text-faint">正在聚合持仓、自选、SuperTrend 与五维周期温度...</div>
            )}
          </div>
        </Panel>
      )}

      {/* 复合结构、全球宏观与跨市场全自动预警规则中心（支持行内改阈值/冷却、新增单票规则与删除） */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <ShieldAlert className="h-3.5 w-3.5 text-accent" />
            复合结构、超短微观与跨市场预警规则中心（{alertRules.length} 项全自动守护）
          </span>
        }
        meta={`共 ${alertRules.length} 条规则（全局 ${globalRulesCount} / 单票 ${customRulesCount}）· 微观 10s + 自选 15s + 结构 60s`}
        actions={
          <div className="inline-flex flex-wrap items-center gap-1 text-2xs">
            <Button
              size="sm"
              variant={compOpen ? "primary" : "default"}
              onClick={() => setCompOpen((v) => !v)}
              title="组合 2–4 个实时盘口与分时指标创建多条件 AND 预警规则"
            >
              + 复合 AND 规则器
            </Button>
            {staleCustomRules.length > 0 && (
              <Button
                size="sm"
                loading={cleaningStaleRules}
                onClick={() => void handleCleanStaleRules()}
                title={`清理 ${staleCustomRules.length} 条已不在当前自选与持仓池中的单票规则`}
              >
                <Trash2 className="h-3 w-3 text-warn" />
                清理失效单票 ({staleCustomRules.length})
              </Button>
            )}
            {(
              [
                { k: "all", label: `全部 (${alertRules.length})` },
                { k: "global", label: `全局守护 (${globalRulesCount})` },
                { k: "custom", label: `单票定制 (${customRulesCount})` },
              ] as const
            ).map((opt) => (
              <button
                key={opt.k}
                type="button"
                onClick={() => setRuleScopeFilter(opt.k)}
                className={`rounded-xs border px-2 py-0.5 transition-colors ${
                  ruleScopeFilter === opt.k
                    ? "border-accent bg-accent-deep/60 text-accent"
                    : "border-line text-muted hover:text-fg"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        }
      >
        {compOpen && (
          <div className="space-y-2 border-b border-line bg-accent-deep/15 px-3 py-2.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-semibold text-accent">复合多条件（AND）盘中预警编排器</span>
                <span className="text-2xs text-muted">
                  同时满足全部条件才触发（10s 实时巡检，过滤假突破噪音）
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1">
                {COMPOSITE_PRESETS.map((p) => (
                  <button
                    key={p.name}
                    type="button"
                    onClick={() => {
                      setCompLabel(p.name);
                      setCompConds(p.conditions.map((c) => ({ ...c })));
                    }}
                    className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                  >
                    模板：{p.name}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <SecuritySearchInput
                mode="wildcard"
                controlSize="sm"
                value={compSymbol}
                onChange={(nextSym) => setCompSymbol(nextSym)}
                onResolutionChange={setCompSymRes}
                placeholder="代码 / 名称 / 拼音 (*=全池)"
                ariaLabel="复合预警作用证券"
                className="w-52"
              />
              <input
                value={compLabel}
                onChange={(e) => setCompLabel(e.target.value)}
                placeholder="规则名称，如 分时放量站稳均价"
                className="w-48 rounded-xs border border-line-strong bg-panel px-2 py-1 text-xs text-fg"
              />
              <span className="text-2xs text-faint">冷却</span>
              <input
                type="number"
                min={1}
                value={compCd}
                onChange={(e) => setCompCd(e.target.value)}
                className="num w-14 rounded-xs border border-line-strong bg-panel px-1.5 py-1 text-right text-xs text-fg"
              />
              <span className="text-2xs text-faint">分钟</span>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {compConds.map((cond, idx) => {
                const meta = COMPOSITE_METRICS.find((m) => m.value === cond.metric);
                return (
                  <div
                    key={idx}
                    className="inline-flex items-center gap-1 rounded-xs border border-accent/40 bg-panel px-1.5 py-1"
                  >
                    {idx > 0 && <span className="mr-0.5 font-semibold text-accent">AND</span>}
                    <Select
                      value={cond.metric}
                      onChange={(e) => {
                        const nextMetric = e.target.value;
                        const defV =
                          COMPOSITE_METRICS.find((m) => m.value === nextMetric)?.defaultVal || "0";
                        setCompConds((prev) =>
                          prev.map((c, i) =>
                            i === idx ? { metric: nextMetric, value: defV } : c
                          )
                        );
                      }}
                      className="rounded border border-line bg-canvas px-1.5 py-0.5 text-2xs text-fg"
                    >
                      {COMPOSITE_METRICS.map((m) => (
                        <option key={m.value} value={m.value}>
                          {m.label}
                        </option>
                      ))}
                    </Select>
                    <input
                      type="number"
                      step="0.1"
                      value={cond.value}
                      onChange={(e) =>
                        setCompConds((prev) =>
                          prev.map((c, i) => (i === idx ? { ...c, value: e.target.value } : c))
                        )
                      }
                      className="num w-14 rounded border border-line bg-canvas px-1 py-0.5 text-right text-2xs text-fg-strong"
                    />
                    <span className="text-2xs text-faint">{meta?.unit || ""}</span>
                    {compConds.length > 2 && (
                      <button
                        type="button"
                        onClick={() => setCompConds((prev) => prev.filter((_, i) => i !== idx))}
                        className="px-0.5 text-faint hover:text-danger"
                        title="移除此子条件"
                      >
                        ×
                      </button>
                    )}
                  </div>
                );
              })}

              {compConds.length < 4 && (
                <Button
                  size="sm"
                  onClick={() =>
                    setCompConds((prev) => [...prev, { metric: "amount_yi_ge", value: "3.0" }])
                  }
                >
                  + 加 AND 条件
                </Button>
              )}

              <Button
                size="sm"
                variant="primary"
                loading={savingComp}
                onClick={async () => {
                  if (compSymRes && !compSymRes.canSubmit) {
                    toast.error("请选择有效证券，或留空 / 输入 * 表示全监控池");
                    return;
                  }
                  const parsedConds = compConds
                    .map((c) => ({ metric: c.metric, value: Number(c.value) }))
                    .filter((c) => Number.isFinite(c.value));
                  if (parsedConds.length < 2) {
                    toast.error("复合 AND 规则至少需要 2 条有效数值条件");
                    return;
                  }
                  const summaryParts = parsedConds.map((c) => {
                    const m = COMPOSITE_METRICS.find((x) => x.value === c.metric);
                    return `${m?.label || c.metric}${c.value}${m?.unit || ""}`;
                  });
                  const humanTitle = compLabel.trim() || summaryParts.join(" 且 ");
                  const serializedNote = `${humanTitle}（${summaryParts.join(" AND ")}） || ${JSON.stringify({
                    logic: "AND",
                    conditions: parsedConds,
                  })}`;
                  setSavingComp(true);
                  try {
                    await api.upsertAlertRule({
                      rule_type: `composite_and:${Date.now().toString(36)}`,
                      symbol: compSymbol.trim() ? compSymbol.trim().toUpperCase() : "*",
                      threshold: parsedConds.length,
                      enabled: true,
                      cooldown_minutes: Math.max(1, Number(compCd) || 15),
                      note: serializedNote,
                    });
                    toast.ok(`已创建复合 AND 预警规则「${humanTitle}」`);
                    setCompOpen(false);
                    void rulesQuery.refetch();
                  } catch (err) {
                    toast.error((err as Error).message || "保存复合预警规则失败");
                  } finally {
                    setSavingComp(false);
                  }
                }}
              >
                保存复合规则
              </Button>
            </div>
          </div>
        )}

        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (newRuleSymRes && !newRuleSymRes.canSubmit) {
              toast.error("请选择有效证券，或留空 / 输入 * 表示全监控池");
              return;
            }
            try {
              await api.upsertAlertRule({
                rule_type: newRuleType,
                symbol: newRuleSym.trim() ? newRuleSym.trim().toUpperCase() : "*",
                threshold: Number(newRuleThr) || 0,
                enabled: true,
                cooldown_minutes: Math.max(1, Number(newRuleCd) || 15),
                note: newRuleNote.trim() || RULE_TYPE_LABELS[newRuleType] || newRuleType,
              });
              toast.ok("预警规则已保存并生效");
              setNewRuleSym("");
              setNewRuleNote("");
              void rulesQuery.refetch();
            } catch (err) {
              toast.error((err as Error).message || "保存预警规则失败");
            }
          }}
          className="flex flex-wrap items-center gap-2 border-b border-line bg-canvas/60 px-3 py-2 text-xs"
        >
          <Select
            value={newRuleType}
            onChange={(e) => setNewRuleType(e.target.value)}
            className="rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          >
            {[
              "limit_up_broken",
              "limit_up_reseal",
              "limit_up_seal_decay",
              "intraday_surge_or_dive",
              "holding_target_hit",
              "holding_stop_or_atr",
              "holding_below_vwap",
              "limit_down_or_open",
            ].map((rt) => (
              <option key={rt} value={rt}>
                {RULE_TYPE_LABELS[rt] || rt}
              </option>
            ))}
          </Select>
          <SecuritySearchInput
            mode="wildcard"
            controlSize="sm"
            value={newRuleSym}
            onChange={(nextSym) => setNewRuleSym(nextSym)}
            onResolutionChange={setNewRuleSymRes}
            placeholder="代码 / 名称 / 拼音 (留空=*全池)"
            ariaLabel="单票预警作用证券"
            className="w-52"
          />
          <input
            type="number"
            step="0.1"
            value={newRuleThr}
            onChange={(e) => setNewRuleThr(e.target.value)}
            placeholder="阈值"
            className="num w-20 rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          />
          <input
            type="number"
            min="1"
            value={newRuleCd}
            onChange={(e) => setNewRuleCd(e.target.value)}
            placeholder="冷却(分)"
            className="num w-20 rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          />
          <input
            value={newRuleNote}
            onChange={(e) => setNewRuleNote(e.target.value)}
            placeholder="备注说明（选填）"
            className="min-w-[140px] flex-1 rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          />
          <Button type="submit" size="sm" variant="primary">
            + 新增/覆盖单票规则
          </Button>
        </form>

        <div className="overflow-x-auto">
          <table className="dt w-full text-xs">
            <thead>
              <tr>
                <th>规则类型</th>
                <th>作用范围</th>
                <th className="text-right">触发阈值</th>
                <th className="text-right">冷却(分)</th>
                <th>规则说明</th>
                <th className="text-right">操作 / 开关</th>
              </tr>
            </thead>
            <tbody>
              {filteredAlertRules.map((r) => {
                const isComposite = r.rule_type.startsWith("composite_and:");
                const ruleLabel = isComposite
                  ? "复合 AND 规则"
                  : RULE_TYPE_LABELS[r.rule_type] || r.rule_type;
                const cleanNote = isComposite && r.note.includes("||")
                  ? r.note.split("||")[0].trim()
                  : r.note;
                const scopeLabel =
                  r.symbol === "*"
                    ? "全监控池"
                    : r.symbol === "MARKET"
                      ? "全市场"
                      : r.symbol === "GLOBAL"
                        ? "全球 / 跨市场"
                        : r.symbol;
                const isCustom = r.symbol !== "*" && r.symbol !== "MARKET" && r.symbol !== "GLOBAL";
                const isEditing = editingRuleId === r.id;
                return (
                  <tr key={r.id}>
                    <td className="font-medium text-fg-strong" title={r.rule_type}>
                      {isComposite && (
                        <span className="mr-1 rounded bg-accent-deep/60 px-1 py-0.2 text-2xs text-accent-strong">
                          AND
                        </span>
                      )}
                      {ruleLabel}
                    </td>
                    <td className="num text-muted">
                      <span>{scopeLabel}</span>
                      <span
                        className={`ml-1.5 rounded px-1 py-0.5 text-2xs ${
                          isCustom ? "bg-accent-deep/50 text-accent" : "bg-surface text-faint"
                        }`}
                      >
                        {isCustom ? "单票" : "全局"}
                      </span>
                    </td>
                    <td className="num text-right text-accent">
                      {isComposite ? (
                        <span className="text-2xs text-accent">{Math.max(2, Math.round(r.threshold))} 项AND</span>
                      ) : isEditing ? (
                        <input
                          type="number"
                          step="0.1"
                          value={editRuleThr}
                          onChange={(e) => setEditRuleThr(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Escape") setEditingRuleId(null);
                          }}
                          className="num w-16 rounded border border-accent bg-canvas px-1 py-0.5 text-right text-xs"
                        />
                      ) : Number.isFinite(r.threshold) ? (
                        Number(r.threshold.toFixed(2))
                      ) : (
                        r.threshold
                      )}
                    </td>
                    <td className="num text-right text-faint">
                      {isEditing ? (
                        <input
                          type="number"
                          min="1"
                          value={editRuleCd}
                          onChange={(e) => setEditRuleCd(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Escape") setEditingRuleId(null);
                          }}
                          className="num w-14 rounded border border-accent bg-canvas px-1 py-0.5 text-right text-xs"
                        />
                      ) : (
                        `${r.cooldown_minutes}m`
                      )}
                    </td>
                    <td className="text-muted">{cleanNote}</td>
                    <td className="text-right">
                      <div className="inline-flex items-center gap-1.5">
                        {isEditing ? (
                          <>
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  await api.upsertAlertRule({
                                    rule_type: r.rule_type,
                                    symbol: r.symbol,
                                    threshold: isComposite ? r.threshold : Number(editRuleThr),
                                    enabled: r.enabled,
                                    cooldown_minutes: Math.max(1, Number(editRuleCd) || 15),
                                    note: r.note,
                                  });
                                  setEditingRuleId(null);
                                  toast.ok("已更新规则阈值与冷却");
                                  void rulesQuery.refetch();
                                } catch (err) {
                                  toast.error((err as Error).message || "更新失败");
                                }
                              }}
                              className="btn btn-primary btn-sm px-1.5 text-2xs"
                            >
                              保存
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingRuleId(null)}
                              className="btn btn-sm px-1.5 text-2xs"
                            >
                              取消
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingRuleId(r.id);
                              setEditRuleThr(String(r.threshold));
                              setEditRuleCd(String(r.cooldown_minutes));
                            }}
                            className="btn btn-sm px-1.5 text-2xs"
                          >
                            调参
                          </button>
                        )}
                        {isCustom && (
                          <button
                            type="button"
                            onClick={async () => {
                              await api.deleteAlertRule(r.id);
                              toast.ok(`已删除单票规则 ${r.symbol}`);
                              void rulesQuery.refetch();
                            }}
                            className="rounded p-1 text-faint hover:text-danger"
                            title="删除该单票自定义规则"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        )}
                        <Switch
                          on={r.enabled}
                          onChange={() => void handleToggleRule(r)}
                          ariaLabel={`切换规则 ${ruleLabel}`}
                        />
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Panel>
    </>);
}
