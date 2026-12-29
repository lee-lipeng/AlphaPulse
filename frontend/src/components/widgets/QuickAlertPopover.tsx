/**
 * 全站通用「1 步极速下预警 / 改自选组 / 加作战计划 / 加联盯」弹层（QuickAlertPopover）：
 * - 在任意表格行、个股速览、自选窄栏、资讯快讯中点击铃铛即可快速设定突破/止损价位或一键加入计划/联盯；
 * - 预设 +3% / +5% / -3% / 涨停 / 跌停 快捷填充按钮，零跳转完成盘中决策落库。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Check, ClipboardPlus, Plus, Radar } from "lucide-react";
import { api } from "../../lib/api";
import { priceDigitsOf } from "../../lib/format";
import { toast } from "../../stores/toast";
import { useMarketSocketStore } from "../../stores/marketSocket";

export const DEFAULT_WATCHLIST_GROUP = "自选股";

interface QuickAlertPopoverProps {
  symbol: string;
  name?: string;
  price?: number;
  theme?: string;
  watchlistId?: number;
  initialGroup?: string;
  initialNote?: string;
  initialAbove?: number | null;
  initialBelow?: number | null;
  compact?: boolean;
  onSaved?: () => void;
}

export function QuickAlertPopover({
  symbol,
  name = "",
  price,
  theme = "",
  watchlistId,
  initialGroup = DEFAULT_WATCHLIST_GROUP,
  initialNote = "",
  initialAbove = null,
  initialBelow = null,
  compact = true,
  onSaved,
}: QuickAlertPopoverProps) {
  const queryClient = useQueryClient();
  const socketQuote = useMarketSocketStore((s) => s.quotes[symbol]);
  const livePrice = price && price > 0 ? price : socketQuote?.price || 0;
  const digits = priceDigitsOf(symbol);

  const [open, setOpen] = useState(false);
  const [group, setGroup] = useState(initialGroup || DEFAULT_WATCHLIST_GROUP);
  const [addingGroup, setAddingGroup] = useState(false);
  const [newGroupInput, setNewGroupInput] = useState("");
  const [above, setAbove] = useState(initialAbove != null ? String(initialAbove) : "");
  const [below, setBelow] = useState(initialBelow != null ? String(initialBelow) : "");
  const [note, setNote] = useState(initialNote || "");
  const [busy, setBusy] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);

  const wlQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    enabled: open,
    staleTime: 30_000,
  });

  const availableGroups = useMemo(() => {
    const ordered: string[] = [DEFAULT_WATCHLIST_GROUP];
    const seen = new Set<string>([DEFAULT_WATCHLIST_GROUP]);
    const push = (g?: string | null) => {
      const clean = (g || "").trim();
      if (!clean || clean === "ALL" || clean === "全部" || seen.has(clean)) return;
      seen.add(clean);
      ordered.push(clean);
    };
    for (const g of wlQuery.data?.groups || []) push(g);
    for (const it of wlQuery.data?.items || []) push(it.group_name);
    push(initialGroup);
    push(group);
    return ordered;
  }, [wlQuery.data?.groups, wlQuery.data?.items, initialGroup, group]);

  const updatePos = useCallback(() => {
    const el = boxRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const popW = 280;
    const popH = 264;
    const pad = 10;
    const left = Math.max(pad, Math.min(window.innerWidth - popW - pad, rect.right - popW));
    const belowSpace = window.innerHeight - rect.bottom;
    const rawTop = belowSpace > popH + 8 ? rect.bottom + 6 : rect.top - popH - 6;
    const top = Math.max(pad, Math.min(window.innerHeight - popH - pad, rawTop));
    setPos({ top, left });
  }, []);

  useEffect(() => {
    if (!open) return;
    setGroup(initialGroup || DEFAULT_WATCHLIST_GROUP);
    setAddingGroup(false);
    setNewGroupInput("");
    setAbove(initialAbove != null ? String(initialAbove) : "");
    setBelow(initialBelow != null ? String(initialBelow) : "");
    setNote(initialNote || "");
    updatePos();
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        boxRef.current &&
        !boxRef.current.contains(target) &&
        (!popRef.current || !popRef.current.contains(target))
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onReposition = () => updatePos();
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onReposition, true);
    window.addEventListener("resize", onReposition);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onReposition, true);
      window.removeEventListener("resize", onReposition);
    };
  }, [open, initialGroup, initialAbove, initialBelow, initialNote, updatePos]);

  const applyPctPreset = (which: "above" | "below", pct: number) => {
    if (livePrice <= 0) {
      toast.error("暂缺当前基准价，请直接手填价格");
      return;
    }
    const target = (livePrice * (1 + pct / 100)).toFixed(digits);
    if (which === "above") setAbove(target);
    else setBelow(target);
  };

  const handleSaveAlert = async () => {
    setBusy(true);
    try {
      const aboveNum = above.trim() ? Number(above) : null;
      const belowNum = below.trim() ? Number(below) : null;
      if (watchlistId) {
        await api.updateWatchlistItem(watchlistId, {
          group_name: group,
          note: note.trim(),
          alert_above: aboveNum,
          alert_below: belowNum,
          clear_alert_above: aboveNum === null,
          clear_alert_below: belowNum === null,
        });
      } else {
        try {
          await api.addWatchlist({
            symbol,
            name: name || socketQuote?.name || symbol,
            group_name: group,
            note: note.trim(),
            alert_above: aboveNum,
            alert_below: belowNum,
          });
        } catch (err) {
          // 若已存在同组，则查找并原地更新
          const msg = (err as Error).message || "";
          if (msg.includes("已在分组") || msg.includes("409")) {
            const wl = await api.getWatchlist();
            const found = wl.items.find((x) => x.symbol === symbol && x.group_name === group) || wl.items.find((x) => x.symbol === symbol);
            if (found) {
              await api.updateWatchlistItem(found.id, {
                group_name: group,
                note: note.trim() || found.note,
                alert_above: aboveNum,
                alert_below: belowNum,
                clear_alert_above: aboveNum === null,
                clear_alert_below: belowNum === null,
              });
            }
          } else {
            throw err;
          }
        }
      }
      toast.ok(`已保存 ${name || symbol} 预警与分组 [${group}]`);
      queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      onSaved?.();
      setOpen(false);
    } catch (err) {
      toast.error((err as Error).message || "保存预警失败");
    } finally {
      setBusy(false);
    }
  };

  const handleAddBattlePlan = async () => {
    setBusy(true);
    try {
      await api.upsertBattlePlan({
        symbol,
        name: name || socketQuote?.name || symbol,
        theme,
        role: "备选观察",
        entry_price: above.trim() ? Number(above) : livePrice > 0 ? Number(livePrice.toFixed(digits)) : null,
        stop_loss: below.trim() ? Number(below) : livePrice > 0 ? Number((livePrice * 0.95).toFixed(digits)) : null,
        entry_trigger: note.trim() || "竞价达标/分时承接介入",
      });
      toast.ok(`已加入今日/明日作战计划单：${name || symbol}`);
      queryClient.invalidateQueries({ queryKey: ["battle-plan"] });
      setOpen(false);
    } catch (err) {
      toast.error((err as Error).message || "写入作战计划单失败");
    } finally {
      setBusy(false);
    }
  };

  const handlePinCompare = async () => {
    setBusy(true);
    try {
      const res = await api.getCompareGroups();
      const groups = [...(res.groups || [])];
      if (groups.length === 0) {
        groups.push({ id: "core_dragons", name: "核心龙头联盯", symbols: [symbol] });
      } else {
        const g0 = { ...groups[0] };
        if (!g0.symbols.includes(symbol)) {
          g0.symbols = [...g0.symbols.slice(-8), symbol];
        }
        groups[0] = g0;
      }
      await api.saveCompareGroups(groups);
      toast.ok(`已加入联盯组「${groups[0].name}」：${name || symbol}`);
      queryClient.invalidateQueries({ queryKey: ["compare-groups"] });
      setOpen(false);
    } catch (err) {
      toast.error((err as Error).message || "加入联盯失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div ref={boxRef} className="relative inline-block" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        onClick={() => {
          if (!open) updatePos();
          setOpen((v) => !v);
        }}
        className={
          compact
            ? "inline-flex items-center rounded-xs border border-line-strong bg-canvas px-1 py-0.5 text-2xs leading-tight text-muted transition-colors hover:border-accent hover:text-accent"
            : "btn btn-sm inline-flex items-center gap-1"
        }
        title="一键设预警 / 改自选组 / 加作战计划 / 加联盯"
        aria-label={`快捷设预警 ${symbol}`}
      >
        <Bell className="h-3 w-3" />
        {!compact && <span>设预警</span>}
      </button>

      {open &&
        pos &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={popRef}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSaveAlert();
              }
            }}
            style={{
              zIndex: "var(--z-modal)",
              position: "fixed",
              top: `${pos.top}px`,
              left: `${pos.left}px`,
            }}
            className="overlay-surface animate-overlay-in w-[280px] space-y-2.5 p-3 text-left shadow-xl"
          >
          <div className="flex items-center justify-between border-b border-line pb-1.5">
            <span className="truncate text-xs font-semibold text-fg-strong">
              {name || symbol} <span className="num font-normal text-faint">{symbol}</span>
            </span>
            {livePrice > 0 && (
              <span className="num text-2xs text-accent">现 ¥{livePrice.toFixed(digits)}</span>
            )}
          </div>

          <div className="space-y-1.5 text-2xs">
            <div className="flex flex-wrap items-center gap-1">
              {availableGroups.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGroup(g)}
                  className={`rounded-xs border px-1.5 py-0.5 ${
                    group === g
                      ? "border-accent bg-accent-deep text-accent-strong"
                      : "border-line bg-canvas text-muted hover:text-fg"
                  }`}
                >
                  {g}
                </button>
              ))}
              {addingGroup ? (
                <span className="inline-flex items-center gap-1">
                  <input
                    type="text"
                    maxLength={24}
                    autoFocus
                    value={newGroupInput}
                    onChange={(e) => setNewGroupInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        e.stopPropagation();
                        const clean = newGroupInput.trim();
                        if (clean && clean !== "全部" && clean !== "ALL") {
                          setGroup(clean);
                          setAddingGroup(false);
                          setNewGroupInput("");
                        }
                      } else if (e.key === "Escape") {
                        e.stopPropagation();
                        setAddingGroup(false);
                        setNewGroupInput("");
                      }
                    }}
                    placeholder="新分组名"
                    className="w-20 rounded-xs border border-accent bg-canvas px-1.5 py-0.5 text-2xs text-fg outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      const clean = newGroupInput.trim();
                      if (clean && clean !== "全部" && clean !== "ALL") {
                        setGroup(clean);
                      }
                      setAddingGroup(false);
                      setNewGroupInput("");
                    }}
                    className="rounded-xs border border-accent bg-accent-deep px-1.5 py-0.5 text-2xs text-accent-strong"
                  >
                    定
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => setAddingGroup(true)}
                  className="inline-flex items-center gap-0.5 rounded-xs border border-dashed border-line-strong px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                  title="新建自选分组"
                >
                  <Plus className="h-2.5 w-2.5" />
                  新分组
                </button>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2 pt-1">
              <label className="space-y-1">
                <span className="block text-faint">上破预警价</span>
                <input
                  type="number"
                  step="0.01"
                  value={above}
                  onChange={(e) => setAbove(e.target.value)}
                  placeholder="留空不设"
                  className="num w-full rounded-xs border border-line bg-canvas px-2 py-1 text-xs text-fg"
                />
                <div className="flex gap-1">
                  <button type="button" onClick={() => applyPctPreset("above", 3)} className="rounded bg-surface px-1 py-0.5 text-2xs text-up hover:bg-raised">+3%</button>
                  <button type="button" onClick={() => applyPctPreset("above", 5)} className="rounded bg-surface px-1 py-0.5 text-2xs text-up hover:bg-raised">+5%</button>
                  <button type="button" onClick={() => applyPctPreset("above", 9.8)} className="rounded bg-surface px-1 py-0.5 text-2xs text-up hover:bg-raised">冲板</button>
                </div>
              </label>

              <label className="space-y-1">
                <span className="block text-faint">下穿止损/警价</span>
                <input
                  type="number"
                  step="0.01"
                  value={below}
                  onChange={(e) => setBelow(e.target.value)}
                  placeholder="留空不设"
                  className="num w-full rounded-xs border border-line bg-canvas px-2 py-1 text-xs text-fg"
                />
                <div className="flex gap-1">
                  <button type="button" onClick={() => applyPctPreset("below", -2)} className="rounded bg-surface px-1 py-0.5 text-2xs text-down hover:bg-raised">-2%</button>
                  <button type="button" onClick={() => applyPctPreset("below", -4)} className="rounded bg-surface px-1 py-0.5 text-2xs text-down hover:bg-raised">-4%</button>
                  <button type="button" onClick={() => applyPctPreset("below", -7)} className="rounded bg-surface px-1 py-0.5 text-2xs text-down hover:bg-raised">-7%</button>
                </div>
              </label>
            </div>

            <input
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="盘中计划/止损条件备注（可选）"
              className="w-full rounded-xs border border-line bg-canvas px-2 py-1 text-xs text-fg"
            />
          </div>

          <div className="flex items-center justify-between gap-1.5 border-t border-line pt-2">
            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleAddBattlePlan()}
                className="btn btn-sm inline-flex items-center gap-1 px-1.5 text-2xs"
                title="加入今日/明日作战计划单"
              >
                <ClipboardPlus className="h-3 w-3 text-accent" />
                +计划
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handlePinCompare()}
                className="btn btn-sm inline-flex items-center gap-1 px-1.5 text-2xs"
                title="加入跨板块多股分时联盯组"
              >
                <Radar className="h-3 w-3 text-accent" />
                +联盯
              </button>
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSaveAlert()}
              className="btn btn-primary btn-sm inline-flex items-center gap-1 px-2 text-2xs"
            >
              <Check className="h-3 w-3" />
              保存
            </button>
          </div>
        </div>,
          document.body
        )}
    </div>
  );
}
