/**
 * 全局证券右键上下文菜单（StockContextMenu · Fey Atelier）：
 * - 在任意页面右键点击带 data-peek-symbol / data-quick-symbol 的表格行、自选卡片或指数卡时唤起；
 * - 零静态界面噪音，支持极速预览、个股深度分析、一键 AI 副驾驶诊股、复制代码、自选增删与板块联动；
 * - 支持 ↑/↓/Enter 键盘选择、视口边缘自动防裁切，以及 Esc / 点击空白安全关闭。
 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  BarChart3,
  Bot,
  Compass,
  Copy,
  Eye,
  Radar,
  Sparkles,
  Star,
} from "lucide-react";
import { api } from "../../lib/api";
import { refreshWatchlistAfterWrite } from "../../lib/queryClient";
import { useCopilotContext } from "../../stores/copilotContext";
import { useLinkageDrawer } from "../../stores/linkageDrawer";
import { useOverlayDismiss } from "../../stores/overlayStack";
import { useQuickPeek, type PeekItem } from "../../stores/quickPeek";
import { toast } from "../../stores/toast";
import type { WatchlistEntry } from "../../types/market";

interface ContextTarget {
  symbol: string;
  name: string;
  list: PeekItem[];
  x: number;
  y: number;
}

function collectSiblingSymbols(anchor: HTMLElement, fallbackSym: string, fallbackName: string): PeekItem[] {
  const container = anchor.closest("tbody") || anchor.closest("[data-peek-group]");
  if (!container) return [{ symbol: fallbackSym, name: fallbackName }];
  const nodes = Array.from(
    container.querySelectorAll<HTMLElement>("[data-peek-symbol], [data-quick-symbol]")
  );
  const seen = new Set<string>();
  const items: PeekItem[] = [];
  for (const el of nodes) {
    const sym = (el.dataset.peekSymbol || el.dataset.quickSymbol || "").trim().toUpperCase();
    if (!sym || seen.has(sym)) continue;
    seen.add(sym);
    items.push({ symbol: sym, name: (el.dataset.peekName || "").trim() });
  }
  return items.length > 0 ? items : [{ symbol: fallbackSym, name: fallbackName }];
}

export function StockContextMenu() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);
  const requestAsk = useCopilotContext((s) => s.requestAsk);

  const [target, setTarget] = useState<ContextTarget | null>(null);
  const [pos, setPos] = useState<{ left: number; top: number }>({ left: 0, top: 0 });
  const [activeIdx, setActiveIdx] = useState(0);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const close = useCallback(() => setTarget(null), []);
  useOverlayDismiss("stock-context-menu", Boolean(target), close);

  useEffect(() => {
    const onContextMenu = (e: MouseEvent) => {
      const el = e.target as HTMLElement | null;
      if (!el) return;
      const inEditable =
        el.tagName === "INPUT" ||
        el.tagName === "TEXTAREA" ||
        el.isContentEditable;
      if (inEditable) return;

      const host = el.closest<HTMLElement>("[data-peek-symbol], [data-quick-symbol]");
      if (!host) {
        setTarget(null);
        return;
      }

      const rawSym = (
        host.dataset.peekSymbol ||
        host.dataset.quickSymbol ||
        host.querySelector<HTMLElement>("[data-quick-symbol]")?.dataset.quickSymbol ||
        ""
      )
        .trim()
        .toUpperCase();
      if (!rawSym) return;

      e.preventDefault();
      const rawName = (host.dataset.peekName || "").trim();
      const list = collectSiblingSymbols(host, rawSym, rawName);
      setActiveIdx(0);
      setPos({ left: e.clientX, top: e.clientY });
      setTarget({
        symbol: rawSym,
        name: rawName,
        list,
        x: e.clientX,
        y: e.clientY,
      });
    };

    window.addEventListener("contextmenu", onContextMenu);
    return () => window.removeEventListener("contextmenu", onContextMenu);
  }, []);

  // 根据菜单实际尺寸做视口边界防溢出夹紧
  useLayoutEffect(() => {
    if (!target || !menuRef.current) return;
    const rect = menuRef.current.getBoundingClientRect();
    const pad = 10;
    const maxLeft = Math.max(pad, window.innerWidth - rect.width - pad);
    const maxTop = Math.max(pad, window.innerHeight - rect.height - pad);
    setPos({
      left: Math.min(Math.max(pad, target.x), maxLeft),
      top: Math.min(Math.max(pad, target.y), maxTop),
    });
  }, [target]);

  useEffect(() => {
    if (!target) return;
    const onPointerDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        close();
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("scroll", close, true);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("scroll", close, true);
    };
  }, [target, close]);

  if (!target) return null;

  const watchCache = queryClient.getQueryData<{ items?: WatchlistEntry[] }>(["watchlist"]);
  const matchedWatch = (watchCache?.items || []).find(
    (w) => w.symbol.toUpperCase() === target.symbol
  );
  const displayName = target.name || matchedWatch?.name || target.symbol;
  const encoded = encodeURIComponent(target.symbol);

  const actions = [
    {
      id: "peek",
      label: "极速预览分时与日K",
      hint: "Space",
      icon: Eye,
      run: () => openPeek(target.symbol, displayName, target.list),
    },
    {
      id: "stock",
      label: "打开个股深度分析",
      hint: "Enter",
      icon: BarChart3,
      run: () => navigate(`/stock/${encoded}`),
    },
    {
      id: "ai-ask",
      label: "问 AI 副驾驶实时诊股",
      hint: "Ctrl+J",
      icon: Sparkles,
      accent: true,
      run: () =>
        requestAsk(
          `请结合最新实时行情、筹码分布、买卖参考价位与公告风险，深度诊断 ${displayName} (${target.symbol}) 的短期走势与操作建议。`
        ),
    },
    {
      id: "copy",
      label: `复制代码 ${target.symbol}`,
      hint: "",
      icon: Copy,
      run: () => {
        navigator.clipboard
          ?.writeText(target.symbol)
          .then(() => toast.ok(`已复制证券代码 ${target.symbol}`, { durationMs: 1800 }))
          .catch(() => toast.error("复制失败，请检查浏览器剪贴板权限"));
      },
    },
    {
      id: "watchlist",
      label: matchedWatch ? "移出自选观察" : "加入自选观察",
      hint: matchedWatch ? matchedWatch.group_name : "自选股",
      icon: Star,
      run: () => {
        if (matchedWatch) {
          void api
            .deleteWatchlist(matchedWatch.id)
            .then(() => {
              void refreshWatchlistAfterWrite(queryClient);
              toast.ok(`已将 ${displayName} (${target.symbol}) 移出自选`);
            })
            .catch((err: Error) => toast.error(err.message || "移出自选失败"));
        } else {
          void api
            .addWatchlist({
              symbol: target.symbol,
              name: displayName,
              group_name: "自选股",
            })
            .then(() => {
              void refreshWatchlistAfterWrite(queryClient);
              toast.ok(`已将 ${displayName} (${target.symbol}) 加入自选观察`);
            })
            .catch((err: Error) => toast.error(err.message || "加入自选失败"));
        }
      },
    },
    {
      id: "linkage",
      label: "同板块联动分时对比",
      hint: "",
      icon: Radar,
      run: () => openLinkage({ symbol: target.symbol }),
    },
    {
      id: "trend",
      label: "左右侧双视角评测",
      hint: "",
      icon: Compass,
      run: () => navigate(`/markets?tab=trend&symbol=${encoded}`),
    },
    {
      id: "debate",
      label: "发起 AI 多空交叉辩论",
      hint: "",
      icon: Bot,
      run: () => navigate(`/research-ai?symbol=${encoded}`),
    },
  ];

  return (
    <div
      ref={menuRef}
      role="menu"
      aria-label={`${displayName} 快捷菜单`}
      tabIndex={-1}
      style={{ zIndex: "var(--z-popover)", left: pos.left, top: pos.top }}
      onKeyDown={(e) => {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          setActiveIdx((i) => (i + 1) % actions.length);
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          setActiveIdx((i) => (i - 1 + actions.length) % actions.length);
        } else if (e.key === "Enter") {
          e.preventDefault();
          const item = actions[activeIdx];
          if (item) {
            close();
            item.run();
          }
        }
      }}
      className="fey-glass animate-overlay-in fixed w-56 overflow-hidden rounded-[var(--radius-panel)] py-1 shadow-xl outline-none"
    >
      <div className="flex items-center justify-between border-b border-line px-3 py-1.5">
        <span className="truncate text-xs font-semibold text-fg-strong">{displayName}</span>
        <span className="num ml-2 shrink-0 text-2xs text-faint">{target.symbol}</span>
      </div>
      <div className="py-1">
        {actions.map((item, idx) => {
          const Icon = item.icon;
          const focused = idx === activeIdx;
          return (
            <button
              key={item.id}
              type="button"
              role="menuitem"
              onMouseEnter={() => setActiveIdx(idx)}
              onClick={() => {
                close();
                item.run();
              }}
              className={`flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs transition-colors ${
                focused
                  ? "bg-hover/85 text-fg-strong"
                  : "text-fg hover:bg-hover/70 hover:text-fg-strong"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2">
                <Icon
                  className={`h-3.5 w-3.5 shrink-0 ${
                    item.accent ? "text-accent" : "text-muted"
                  }`}
                />
                <span className="truncate">{item.label}</span>
              </span>
              {item.hint && (
                <span className="num shrink-0 text-2xs text-faint">{item.hint}</span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
