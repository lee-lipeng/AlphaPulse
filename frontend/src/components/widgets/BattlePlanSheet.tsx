/**
 * 可交互「盘前/盘中作战计划单（BattlePlanSheet）」：
 * - 支持盘前/盘中新增、行内修改竞价预期区间、计划买点、硬止损、目标价、状态流转（待确认/达标/不及预期/已上车/止损/放弃）；
 * - 一键同步写入自选预警价，实时对比当前行情给出自动提示，彻底解决旧版盘前作战图“纯只读”痛点。
 */

import { Select } from "../ui/FormControls";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Check, ClipboardCheck, Plus, Trash2 } from "lucide-react";
import { api } from "../../lib/api";
import { refreshWatchlistAfterWrite } from "../../lib/queryClient";
import { useRefreshPolicy } from "../../hooks/useRefreshPolicy";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../../lib/format";
import { toast } from "../../stores/toast";
import type { BattlePlanStatus, DailyBattlePlanItem } from "../../types/market";
import { SecuritySearchInput } from "../ui/primitives";

const STATUS_META: Record<BattlePlanStatus, { label: string; cls: string }> = {
  pending: { label: "待竞价确认", cls: "border-line-strong text-muted" },
  auction_pass: { label: "竞价超预期", cls: "border-up/60 text-up" },
  auction_fail: { label: "不及预期放弃", cls: "border-down/60 text-down" },
  triggered: { label: "触及买点", cls: "border-accent text-accent" },
  entered: { label: "已上车持仓", cls: "border-ok text-ok bg-ok/10" },
  stopped: { label: "止损/止盈结单", cls: "border-warn text-warn" },
  abandoned: { label: "已作废", cls: "border-line text-faint line-through" },
};

const ROLE_OPTIONS = ["核心前排", "容量中军", "20cm弹性", "低位补涨", "反核博弈", "首阴反包"];

export function BattlePlanSheet({
  tradeDate,
  disableAutoRefresh = false,
}: {
  tradeDate?: string;
  disableAutoRefresh?: boolean;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const refreshPolicy = useRefreshPolicy("auction");

  const [adding, setAdding] = useState(false);
  const [importingPrev, setImportingPrev] = useState(false);
  const [symInput, setSymInput] = useState("");
  const [symName, setSymName] = useState("");
  const [roleInput, setRoleInput] = useState("核心前排");
  const [openMin, setOpenMin] = useState("1.5");
  const [openMax, setOpenMax] = useState("6.0");
  const [entryPx, setEntryPx] = useState("");
  const [stopPx, setStopPx] = useState("");
  const [targetPx, setTargetPx] = useState("");
  const [triggerTxt, setTriggerTxt] = useState("高开站稳均线/弱转强承接");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editEntry, setEditEntry] = useState("");
  const [editStop, setEditStop] = useState("");
  const [editTarget, setEditTarget] = useState("");
  const [editTrigger, setEditTrigger] = useState("");

  const planQuery = useQuery({
    queryKey: ["battle-plan", tradeDate || "today"],
    queryFn: ({ signal }) => api.getBattlePlan(tradeDate, { signal }),
    refetchInterval: tradeDate || disableAutoRefresh ? false : refreshPolicy.intervalMs,
  });

  const items = planQuery.data?.items || [];

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!symInput.trim()) {
      toast.error("请选择或输入有效的证券（支持代码 / 名称 / 拼音）");
      return;
    }
    try {
      await api.upsertBattlePlan({
        trade_date: tradeDate,
        symbol: symInput.trim(),
        ...(symName ? { name: symName } : {}),
        role: roleInput,
        auction_open_min_pct: openMin.trim() ? Number(openMin) : undefined,
        auction_open_max_pct: openMax.trim() ? Number(openMax) : undefined,
        entry_price: entryPx.trim() ? Number(entryPx) : undefined,
        stop_loss: stopPx.trim() ? Number(stopPx) : undefined,
        target_price: targetPx.trim() ? Number(targetPx) : undefined,
        entry_trigger: triggerTxt.trim(),
      });
      toast.ok(`已添加作战计划：${symName ? `${symName} (${symInput.trim()})` : symInput.trim()}`);
      setSymInput("");
      setSymName("");
      setEntryPx("");
      setStopPx("");
      setTargetPx("");
      setAdding(false);
      queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
    } catch (err) {
      toast.error((err as Error).message || "新增计划失败");
    }
  };

  const handleStatusChange = async (item: DailyBattlePlanItem, nextStatus: BattlePlanStatus) => {
    try {
      await api.patchBattlePlan(item.id, { status: nextStatus });
      queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      toast.ok(`${item.name} 状态已切换为「${STATUS_META[nextStatus].label}」`);
    } catch (err) {
      toast.error((err as Error).message || "更新状态失败");
    }
  };

  const startEdit = (item: DailyBattlePlanItem) => {
    setEditingId(item.id);
    setEditEntry(item.entry_price != null ? String(item.entry_price) : "");
    setEditStop(item.stop_loss != null ? String(item.stop_loss) : "");
    setEditTarget(item.target_price != null ? String(item.target_price) : "");
    setEditTrigger(item.entry_trigger || "");
  };

  const saveEdit = async (item: DailyBattlePlanItem) => {
    try {
      await api.patchBattlePlan(item.id, {
        entry_price: editEntry.trim() ? Number(editEntry) : null,
        stop_loss: editStop.trim() ? Number(editStop) : null,
        target_price: editTarget.trim() ? Number(editTarget) : null,
        entry_trigger: editTrigger.trim(),
      });
      toast.ok(`已实时更新 ${item.name} 作战价位与条件`);
      setEditingId(null);
      queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
    } catch (err) {
      toast.error((err as Error).message || "更新计划失败");
    }
  };

  const syncToAlert = async (item: DailyBattlePlanItem) => {
    try {
      await api.adoptTradePlan({
        symbol: item.symbol,
        entry_price: item.entry_price || item.live_price || 1,
        stop_loss: item.stop_loss || (item.live_price ? Number((item.live_price * 0.95).toFixed(2)) : 0.95),
        target_price: item.target_price,
        thesis: `[作战计划·${item.role}] ${item.entry_trigger || item.notes}`,
        strategy_tag: item.role,
        add_to_watchlist: true,
        add_to_portfolio: false,
        record_journal: false,
      });
      toast.ok(`已将 ${item.name} 买点/止损同步至盘中自选预警`);
      refreshWatchlistAfterWrite(queryClient);
    } catch (err) {
      toast.error((err as Error).message || "同步预警失败");
    }
  };

  const handleImportPrevWatch = async () => {
    setImportingPrev(true);
    try {
      const rev = await api.getDailyReview();
      const pool = (rev.next_day_watch_pool || []).slice(0, 3);
      if (pool.length === 0) {
        toast.info("昨日复盘观察池暂无可导入标的");
        return;
      }
      for (const w of pool) {
        await api.upsertBattlePlan({
          trade_date: tradeDate,
          symbol: w.symbol,
          name: w.name,
          theme: w.theme,
          role: w.role || "核心前排",
          auction_open_min_pct: 1.5,
          auction_open_max_pct: 6.0,
          entry_trigger: w.anchor_rule || "竞价达标/分时承接介入",
        });
      }
      queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      toast.ok(`已从昨日复盘观察池导入 ${pool.length} 只核心标的至作战计划单`);
    } catch (err) {
      toast.error((err as Error).message || "导入昨日观察池失败");
    } finally {
      setImportingPrev(false);
    }
  };

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ClipboardCheck className="h-3.5 w-3.5 text-accent" />
          <span className="text-xs font-semibold text-fg-strong">
            可交互作战计划单 ({items.length})
          </span>
          <span className="text-2xs text-faint">
            盘前定锚点 · 盘中行内改价 · 一键同步实时预警
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={importingPrev}
            onClick={() => void handleImportPrevWatch()}
            className="btn btn-sm inline-flex items-center gap-1 text-2xs"
            title="从昨日每日复盘的「次日竞价锚定观察池」一键导入前 3 只高标"
          >
            {importingPrev ? "导入中…" : "导入昨日高标"}
          </button>
          <button
            type="button"
            onClick={() => setAdding((v) => !v)}
            className="btn btn-primary btn-sm inline-flex items-center gap-1"
          >
            <Plus className="h-3 w-3" />
            {adding ? "收起录入" : "新增作战标的"}
          </button>
        </div>
      </div>

      {adding && (
        <form
          onSubmit={handleAdd}
          className="grid grid-cols-2 gap-2 rounded-xs border border-accent/40 bg-canvas p-2.5 text-xs md:grid-cols-6"
        >
          <SecuritySearchInput
            value={symInput}
            onChange={(nextSym, item) => {
              setSymInput(nextSym);
              setSymName(item?.name || "");
            }}
            controlSize="sm"
            placeholder="代码 / 名称 / 拼音"
            ariaLabel="作战计划证券搜索"
            required
          />
          <Select
            value={roleInput}
            onChange={(e) => setRoleInput(e.target.value)}
            className="rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          >
            {ROLE_OPTIONS.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </Select>
          <div className="flex items-center gap-1" title="期望竞价开盘涨幅区间(%)">
            <span className="shrink-0 text-2xs text-faint">开幅%</span>
            <input
              type="number"
              step="0.5"
              value={openMin}
              onChange={(e) => setOpenMin(e.target.value)}
              placeholder="下限%"
              aria-label="预期开幅下限百分比"
              className="num w-full rounded-xs border border-line bg-panel px-1 py-1 text-xs text-fg"
            />
            <span className="text-faint">~</span>
            <input
              type="number"
              step="0.5"
              value={openMax}
              onChange={(e) => setOpenMax(e.target.value)}
              placeholder="上限%"
              aria-label="预期开幅上限百分比"
              className="num w-full rounded-xs border border-line bg-panel px-1 py-1 text-xs text-fg"
            />
          </div>
          <input
            type="number"
            step="0.01"
            value={entryPx}
            onChange={(e) => setEntryPx(e.target.value)}
            placeholder="计划买价"
            className="num rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          />
          <input
            type="number"
            step="0.01"
            value={stopPx}
            onChange={(e) => setStopPx(e.target.value)}
            placeholder="硬止损价"
            className="num rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          />
          <input
            type="number"
            step="0.01"
            value={targetPx}
            onChange={(e) => setTargetPx(e.target.value)}
            placeholder="止盈目标价"
            className="num rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg"
          />
          <input
            value={triggerTxt}
            onChange={(e) => setTriggerTxt(e.target.value)}
            placeholder="触发/失效条件（如：9:25高开3%-5%爆量承接，龙头炸板即放弃）"
            className="col-span-2 rounded-xs border border-line bg-panel px-2 py-1 text-xs text-fg md:col-span-5"
          />
          <button type="submit" className="btn btn-primary btn-sm">
            加入作战单
          </button>
        </form>
      )}

      {items.length === 0 ? (
        <div className="rounded-xs border border-dashed border-line bg-canvas/50 px-3 py-4 text-center text-xs text-faint">
          今日暂无自定义作战计划单。可点右上角「新增作战标的」，或在连板天梯 / 盘后复盘观察池中点击「+计划」一键导入。
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xs border border-line">
          <table className="dt">
            <thead>
              <tr>
                <th>标的 / 角色</th>
                <th className="text-right">实时价 / 涨幅</th>
                <th>竞价预期区间</th>
                <th>买点 / 止损 / 目标</th>
                <th>触发条件与盘中提示</th>
                <th>状态流转</th>
                <th className="text-right">实时操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const digits = priceDigitsOf(item.symbol);
                const isEditing = editingId === item.id;
                const stMeta = STATUS_META[item.status] || STATUS_META.pending;
                return (
                  <tr key={item.id}>
                    <td>
                      <button
                        type="button"
                        onClick={() => navigate(`/technical/${encodeURIComponent(item.symbol)}`)}
                        className="text-left hover:text-accent"
                      >
                        <div className="font-semibold text-fg-strong">{item.name}</div>
                        <div className="num text-2xs text-faint">
                          {item.symbol} · <span className="text-accent">{item.role}</span>
                        </div>
                      </button>
                    </td>
                    <td className="num text-right">
                      <div className="font-medium text-fg-strong">
                        {item.live_price != null ? formatPrice(item.live_price, digits) : "—"}
                      </div>
                      <div className={`text-2xs ${trendClass(item.live_pct_chg ?? 0)}`}>
                        {item.live_pct_chg != null ? formatPct(item.live_pct_chg) : "—"}
                      </div>
                    </td>
                    <td className="num text-xs text-muted">
                      {item.auction_open_min_pct != null || item.auction_open_max_pct != null
                        ? `${item.auction_open_min_pct ?? "—"}% ~ ${item.auction_open_max_pct ?? "—"}%`
                        : "不限"}
                    </td>
                    <td className="num text-xs">
                      {isEditing ? (
                        <div className="flex items-center gap-1">
                          <input
                            type="number"
                            step="0.01"
                            value={editEntry}
                            onChange={(e) => setEditEntry(e.target.value)}
                            placeholder="买价"
                            className="w-16 rounded border border-accent bg-canvas px-1 py-0.5 text-2xs"
                          />
                          <input
                            type="number"
                            step="0.01"
                            value={editStop}
                            onChange={(e) => setEditStop(e.target.value)}
                            placeholder="止损"
                            className="w-16 rounded border border-danger/60 bg-canvas px-1 py-0.5 text-2xs"
                          />
                          <input
                            type="number"
                            step="0.01"
                            value={editTarget}
                            onChange={(e) => setEditTarget(e.target.value)}
                            placeholder="止盈"
                            className="w-16 rounded border border-up/60 bg-canvas px-1 py-0.5 text-2xs"
                          />
                        </div>
                      ) : (
                        <div className="space-y-0.5">
                          <div>买 {item.entry_price != null ? formatPrice(item.entry_price, digits) : "—"}</div>
                          <div className="text-2xs">
                            <span className="down">损 {item.stop_loss != null ? formatPrice(item.stop_loss, digits) : "—"}</span>
                            {" · "}
                            <span className="up">盈 {item.target_price != null ? formatPrice(item.target_price, digits) : "—"}</span>
                          </div>
                        </div>
                      )}
                    </td>
                    <td className="max-w-[220px] text-xs">
                      {isEditing ? (
                        <input
                          value={editTrigger}
                          onChange={(e) => setEditTrigger(e.target.value)}
                          className="w-full rounded border border-line bg-canvas px-1.5 py-0.5 text-xs"
                        />
                      ) : (
                        <>
                          <div className="truncate text-fg" title={item.entry_trigger}>
                            {item.entry_trigger || "—"}
                          </div>
                          {item.auto_hint && (
                            <span className="mt-0.5 inline-block rounded bg-accent-deep/70 px-1 py-0.2 text-2xs text-accent">
                              {item.auto_hint}
                            </span>
                          )}
                        </>
                      )}
                    </td>
                    <td>
                      <Select
                        value={item.status}
                        onChange={(e) => void handleStatusChange(item, e.target.value as BattlePlanStatus)}
                        className={`rounded-xs border bg-canvas px-1.5 py-0.5 text-2xs ${stMeta.cls}`}
                      >
                        {(Object.keys(STATUS_META) as BattlePlanStatus[]).map((k) => (
                          <option key={k} value={k}>
                            {STATUS_META[k].label}
                          </option>
                        ))}
                      </Select>
                    </td>
                    <td className="text-right">
                      <div className="inline-flex items-center gap-1">
                        {isEditing ? (
                          <button
                            type="button"
                            onClick={() => void saveEdit(item)}
                            className="btn btn-primary btn-sm inline-flex items-center gap-0.5 px-1.5 text-2xs"
                          >
                            <Check className="h-3 w-3" />
                            存
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => startEdit(item)}
                            className="btn btn-sm px-1.5 text-2xs"
                          >
                            改价
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => void syncToAlert(item)}
                          className="btn btn-sm inline-flex items-center gap-0.5 px-1.5 text-2xs"
                          title="同步买点与止损至盘中预警"
                        >
                          <Bell className="h-3 w-3 text-accent" />
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await api.deleteBattlePlan(item.id);
                            queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
                          }}
                          className="rounded p-1 text-faint hover:bg-raised hover:text-danger"
                          title="删除计划"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
