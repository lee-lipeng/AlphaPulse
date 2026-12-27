/**
 * Ctrl+K 统一命令与证券极速检索中心（CommandPalette）：
 * - 分组展示「最近访问」「终端指令」「证券标的」，空查询秒开最近访问与高频入口；
 * - 完整支持 combobox / listbox / option 无障碍语义与键盘上下移动自动滚动跟随（scrollIntoView）；
 * - 异步搜索返回时不强行重置用户已手动移动的焦点位置；
 * - 证券项支持 Enter(K线) / Alt+Enter(左右侧) / Shift+Enter(多空辩论) 三向直达。
 */

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { CornerDownLeft, Loader2, Search, Sparkles, X } from "lucide-react";
import { useSecuritySearch } from "../../hooks/useSecuritySearch";
import { boardLabel } from "../../lib/format";
import { useCopilotContext } from "../../stores/copilotContext";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { useRecents } from "../../stores/recents";
import { useSettings } from "../../stores/settings";
import { toast } from "../../stores/toast";
import { Kbd } from "../ui/Tooltip";
import type { NavItem } from "./navConfig";

type PaletteEntry =
  | {
      kind: "command";
      group: "最近" | "指令";
      id: string;
      label: string;
      hint: string;
      action: () => void;
    }
  | {
      kind: "security";
      group: "最近" | "证券";
      item: { symbol: string; name: string; industry?: string; board?: string };
    };

interface Props {
  open: boolean;
  onClose: () => void;
  flatNavItems: NavItem[];
  lastSymbol: string;
  focusSymbol: string;
  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
  onToggleCopilot: () => void;
  onOpenShortcutHelp: () => void;
  onRefreshCurrentPage: () => void;
}

export function CommandPalette({
  open,
  onClose,
  flatNavItems,
  lastSymbol,
  focusSymbol,
  sidebarCollapsed,
  onToggleSidebar,
  onToggleCopilot,
  onOpenShortcutHelp,
  onRefreshCurrentPage,
}: Props) {
  const navigate = useNavigate();
  const listboxId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const itemRefs = useRef<Array<HTMLElement | null>>([]);
  const userMovedRef = useRef(false);

  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);

  const recentSecurities = useRecents((s) => s.securities);
  const recentRoutes = useRecents((s) => s.routes);
  const recordSecurity = useRecents((s) => s.recordSecurity);

  const density = useSettings((s) => s.density);
  const setDensity = useSettings((s) => s.setDensity);

  useOverlayDismiss("command-palette", open, onClose);
  useFocusTrap(dialogRef, open);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setActiveIdx(0);
      userMovedRef.current = false;
    }
  }, [open]);

  const { results, isFetching } = useSecuritySearch(query, open);

  const allCommands = useMemo(() => {
    const cmds: Array<{
      id: string;
      label: string;
      hint: string;
      keywords: string;
      run: () => void;
    }> = [
      ...flatNavItems.map((nav) => ({
        id: `nav-${nav.id}`,
        label: `前往 · ${nav.label}`,
        hint: `G ${nav.chordKey}`,
        keywords: `${nav.keywords} ${nav.to}`,
        run: () => navigate(nav.to),
      })),
      {
        id: "cmd-refresh",
        label: "刷新 · 当前工作台数据",
        hint: "R",
        keywords: "refresh 刷新 同步 更新 重新加载",
        run: onRefreshCurrentPage,
      },
      {
        id: "cmd-copilot",
        label: "切换 · AI 助手停靠栏",
        hint: "Ctrl+J",
        keywords: "copilot ai 助手 副驾驶 问答",
        run: onToggleCopilot,
      },
      {
        id: "cmd-density",
        label:
          density === "standard"
            ? "界面密度 · 切换为紧凑模式 (28px 行高)"
            : "界面密度 · 切换为标准模式 (34px 行高)",
        hint: density === "standard" ? "Compact" : "Standard",
        keywords: "density 密度 紧凑 标准 行高 界面",
        run: () => {
          const next = density === "standard" ? "compact" : "standard";
          setDensity(next);
          toast.ok(`已切换为${next === "compact" ? "紧凑" : "标准"}界面密度`, {
            durationMs: 2000,
          });
        },
      },
      {
        id: "cmd-sidebar",
        label: sidebarCollapsed ? "显示 · 底部实时行情脉冲带" : "隐藏 · 底部实时行情脉冲带",
        hint: "[",
        keywords: "tape bottom ticker 行情 底栏 脉冲 导航",
        run: onToggleSidebar,
      },
      {
        id: "cmd-shortcuts",
        label: "帮助 · 查看全局键盘快捷键一览",
        hint: "?",
        keywords: "help shortcut 快捷键 键盘 帮助",
        run: onOpenShortcutHelp,
      },
    ];

    const targetSym = focusSymbol || lastSymbol;
    if (targetSym) {
      cmds.push({
        id: "cmd-copy-sym",
        label: `复制代码 · ${targetSym}`,
        hint: "Clipboard",
        keywords: `copy 复制 代码 标的 ${targetSym}`,
        run: () => {
          navigator.clipboard
            ?.writeText(targetSym)
            .then(() => toast.ok(`已复制证券代码 ${targetSym}`, { durationMs: 2000 }))
            .catch(() => toast.error("复制失败，请检查浏览器剪贴板权限"));
        },
      });
    }

    return cmds;
  }, [
    flatNavItems,
    navigate,
    onRefreshCurrentPage,
    onToggleCopilot,
    density,
    setDensity,
    sidebarCollapsed,
    onToggleSidebar,
    onOpenShortcutHelp,
    focusSymbol,
    lastSymbol,
  ]);

  const entries: PaletteEntry[] = useMemo(() => {
    const q = query.trim().toLowerCase();

    if (!q) {
      const recSecEntries: PaletteEntry[] = recentSecurities.slice(0, 5).map((item) => ({
        kind: "security",
        group: "最近",
        item,
      }));
      const recRouteCmds: PaletteEntry[] = recentRoutes.slice(0, 3).map((r, i) => ({
        kind: "command",
        group: "最近",
        id: `rec-route-${i}-${r.to}`,
        label: `最近页面 · ${r.label}`,
        hint: r.to,
        action: () => navigate(r.to),
      }));
      const defaultCmdIds = [
        "cmd-refresh",
        "cmd-copilot",
        "cmd-density",
        "cmd-shortcuts",
        "cmd-copy-sym",
      ];
      const defaultCmds: PaletteEntry[] = allCommands
        .filter((c) => defaultCmdIds.includes(c.id))
        .map((c) => ({
          kind: "command",
          group: "指令",
          id: c.id,
          label: c.label,
          hint: c.hint,
          action: c.run,
        }));

      return [...recSecEntries, ...recRouteCmds, ...defaultCmds];
    }

    const matchedCommands: PaletteEntry[] = allCommands
      .filter(
        (cmd) =>
          cmd.label.toLowerCase().includes(q) ||
          cmd.keywords.toLowerCase().includes(q) ||
          cmd.hint.toLowerCase().includes(q)
      )
      .slice(0, 6)
      .map((cmd) => ({
        kind: "command",
        group: "指令",
        id: cmd.id,
        label: cmd.label,
        hint: cmd.hint,
        action: cmd.run,
      }));

    const secEntries: PaletteEntry[] = results.map((item) => ({
      kind: "security",
      group: "证券",
      item,
    }));

    const trimmedRaw = query.trim();
    const askAiEntry: PaletteEntry[] =
      trimmedRaw.length >= 2 && !/^\d{1,6}$/.test(trimmedRaw)
        ? [
            {
              kind: "command",
              group: "指令",
              id: "cmd-ask-ai-direct",
              label: `问 AI 副驾驶 · 「${trimmedRaw}」`,
              hint: "AI 直达",
              action: () => useCopilotContext.getState().requestAsk(trimmedRaw),
            },
          ]
        : [];

    const looksLikeTicker = /^\d{1,6}/.test(q);
    return looksLikeTicker
      ? [...secEntries, ...matchedCommands, ...askAiEntry]
      : [...matchedCommands, ...secEntries, ...askAiEntry];
  }, [query, recentSecurities, recentRoutes, allCommands, results, navigate]);

  // 结果变化时若越界或用户尚未手动移动焦点，归一化 activeIdx
  useEffect(() => {
    setActiveIdx((prev) => {
      if (entries.length === 0) return 0;
      if (!userMovedRef.current) return 0;
      return Math.min(prev, entries.length - 1);
    });
  }, [entries.length]);

  useEffect(() => {
    const el = itemRefs.current[activeIdx];
    el?.scrollIntoView({ block: "nearest" });
  }, [activeIdx]);

  if (!open) return null;

  const executeSecurityJump = (
    item: { symbol: string; name: string; board?: string },
    mode: "kline" | "trend" | "agents"
  ) => {
    recordSecurity({ symbol: item.symbol, name: item.name, board: item.board });
    onClose();
    const encoded = encodeURIComponent(item.symbol);
    if (mode === "trend") navigate(`/trend?symbol=${encoded}`);
    else if (mode === "agents") navigate(`/agents?symbol=${encoded}`);
    else navigate(`/technical/${encoded}`);
  };

  const activeOptionId = entries[activeIdx] ? `${listboxId}-opt-${activeIdx}` : undefined;

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-start justify-center bg-black/70 pt-16"
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="命令与证券检索中心"
        className="overlay-surface animate-overlay-in w-full max-w-lg overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 border-b border-line px-3.5 py-2.5">
          {isFetching ? (
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
          ) : (
            <Search className="h-3.5 w-3.5 shrink-0 text-accent" />
          )}
          <input
            autoFocus
            role="combobox"
            aria-expanded="true"
            aria-controls={listboxId}
            aria-activedescendant={activeOptionId}
            aria-autocomplete="list"
            value={query}
            onChange={(e) => {
              userMovedRef.current = false;
              setQuery(e.target.value);
              setActiveIdx(0);
            }}
            onKeyDown={(e) => {
              if (entries.length === 0) return;
              if (e.key === "ArrowDown") {
                e.preventDefault();
                userMovedRef.current = true;
                setActiveIdx((idx) => (idx + 1) % entries.length);
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                userMovedRef.current = true;
                setActiveIdx((idx) => (idx - 1 + entries.length) % entries.length);
              } else if (e.key === "Enter") {
                e.preventDefault();
                const picked = entries[activeIdx] || entries[0];
                if (!picked) return;
                if (picked.kind === "command") {
                  onClose();
                  picked.action();
                } else if (e.altKey) {
                  executeSecurityJump(picked.item, "trend");
                } else if (e.shiftKey) {
                  executeSecurityJump(picked.item, "agents");
                } else {
                  executeSecurityJump(picked.item, "kline");
                }
              }
            }}
            placeholder="输入代码/名称/拼音搜证券，输入指令或自然语言直接问 AI…"
            className="w-full bg-transparent text-base text-fg-strong outline-none placeholder:text-faint"
          />
          {query && (
            <button
              type="button"
              onClick={() => {
                userMovedRef.current = false;
                setQuery("");
                setActiveIdx(0);
              }}
              className="shrink-0 whitespace-nowrap text-xs text-faint hover:text-fg"
            >
              清空
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="p-0.5 text-faint hover:text-fg-strong"
            aria-label="关闭命令面板"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div id={listboxId} role="listbox" className="max-h-80 overflow-y-auto py-1">
          {entries.length === 0 ? (
            <div className="py-8 text-center text-sm text-faint">
              {isFetching
                ? "正在检索全市场证券目录…"
                : "无匹配证券或终端指令，可在「系统配置」同步全市场证券目录"}
            </div>
          ) : (
            entries.map((entry, idx) => {
              const isFocused = idx === activeIdx;
              const prevGroup = idx > 0 ? entries[idx - 1]?.group : null;
              const showGroupHeader = entry.group !== prevGroup;
              const optId = `${listboxId}-opt-${idx}`;

              return (
                <div key={entry.kind === "command" ? entry.id : `${entry.group}-${entry.item.symbol}`}>
                  {showGroupHeader && (
                    <div className="px-3.5 pt-2 pb-1 text-2xs font-medium tracking-wider text-faint">
                      {entry.group}
                    </div>
                  )}

                  {entry.kind === "command" ? (
                    <button
                      ref={(el) => {
                        itemRefs.current[idx] = el;
                      }}
                      id={optId}
                      type="button"
                      role="option"
                      aria-selected={isFocused}
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={() => {
                        onClose();
                        entry.action();
                      }}
                      className={`flex w-full items-center justify-between border-l-2 px-3.5 py-2 text-left text-sm ${
                        isFocused
                          ? "border-accent bg-raised text-fg-strong"
                          : "border-transparent text-fg hover:bg-raised/60"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="tag inline-flex items-center gap-1 text-2xs text-accent">
                          {entry.id === "cmd-ask-ai-direct" ? (
                            <>
                              <Sparkles className="h-2.5 w-2.5" />
                              AI
                            </>
                          ) : (
                            "指令"
                          )}
                        </span>
                        <span className="truncate font-medium">{entry.label}</span>
                      </div>
                      <span className="num flex shrink-0 items-center gap-1 text-xs text-faint">
                        <span>{entry.hint}</span>
                        <CornerDownLeft className="h-3 w-3 opacity-60" />
                      </span>
                    </button>
                  ) : (
                    <div
                      ref={(el) => {
                        itemRefs.current[idx] = el;
                      }}
                      id={optId}
                      role="option"
                      aria-selected={isFocused}
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={() => executeSecurityJump(entry.item, "kline")}
                      className={`flex cursor-pointer items-center justify-between border-l-2 px-3.5 py-2 text-sm ${
                        isFocused
                          ? "border-accent bg-raised text-fg-strong"
                          : "border-transparent text-fg hover:bg-raised/60"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span className="num w-[76px] shrink-0 text-muted">
                          {entry.item.symbol}
                        </span>
                        <span className="truncate font-medium text-fg-strong">
                          {entry.item.name}
                        </span>
                        {entry.item.industry && (
                          <span className="hidden truncate text-xs text-faint sm:inline">
                            {entry.item.industry}
                          </span>
                        )}
                        {entry.item.board && (
                          <span className="text-2xs text-faint">
                            {boardLabel(entry.item.board)}
                          </span>
                        )}
                      </div>

                      <div
                        className="flex shrink-0 items-center gap-1"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          onClick={() => executeSecurityJump(entry.item, "kline")}
                          className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-fg hover:border-accent hover:text-accent"
                        >
                          K线
                        </button>
                        <button
                          type="button"
                          onClick={() => executeSecurityJump(entry.item, "trend")}
                          className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                        >
                          左右侧
                        </button>
                        <button
                          type="button"
                          onClick={() => executeSecurityJump(entry.item, "agents")}
                          className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-muted hover:border-accent hover:text-accent"
                        >
                          辩论
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-canvas px-3.5 py-1.5 text-2xs text-faint">
          <span className="inline-flex flex-wrap items-center gap-1.5">
            <Kbd>↑↓</Kbd> 选择 · <Kbd>Enter</Kbd> K线/执行 · <Kbd>Alt+Enter</Kbd> 左右侧 ·{" "}
            <Kbd>Shift+Enter</Kbd> 辩论
          </span>
          <span>
            <Kbd>Esc</Kbd> 关闭
          </span>
        </div>
      </div>
    </div>
  );
}
