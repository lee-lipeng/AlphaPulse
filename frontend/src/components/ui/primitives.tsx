/**
 * 基础界面组件与终端高密度交互原语统一出口：
 * - 页面标题、语义化提示条（图标+状态色双通道）、键盘可达分段选择器、开关、键值行；
 * - 泛型表格列排序（支持键盘触发与 sessionStorage 会话记忆）；
 * - 单元格微缩比例条（引用软色令牌，零硬编码 rgba）；
 * - 跨模块一键投研动作胶囊与骨架屏；
 * - 聚合导出 Button / Field / Select / ConfirmPopover / Panel / DataState / TickCell / Tooltip / ErrorBoundary。
 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  CheckCircle2,
  Eye,
  Info,
  X,
} from "lucide-react";
import { useQuickPeek } from "../../stores/quickPeek";
import { QuickAlertPopover } from "../widgets/QuickAlertPopover";

export * from "./Button";
export * from "./FormControls";
export * from "./SecuritySearchInput";
export * from "./ToastViewport";
export * from "./ConfirmPopover";
export * from "./Panel";
export * from "./DataState";
export * from "./TickCell";
export * from "./Tooltip";
export * from "./ErrorBoundary";
export * from "./useRowNavigation";
export * from "./feyPrimitives";

export function PageHeader({
  title,
  meta,
  children,
}: {
  title: ReactNode;
  meta?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="fey-page-header flex flex-wrap items-center justify-between gap-2.5">
      <div className="min-w-0">
        <h1 className="fey-page-header-title text-md font-semibold tracking-tight text-fg-strong">
          {title}
        </h1>
        {meta && <div className="mt-0.5 text-xs text-faint">{meta}</div>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

const NOTICE_META = {
  ok: { color: "var(--color-ok)", Icon: CheckCircle2, role: "status" as const },
  info: { color: "var(--color-info)", Icon: Info, role: "status" as const },
  warn: { color: "var(--color-warn)", Icon: AlertTriangle, role: "status" as const },
  error: { color: "var(--color-danger)", Icon: AlertCircle, role: "alert" as const },
};

export function Notice({
  tone = "info",
  children,
  action,
  onClose,
}: {
  tone?: keyof typeof NOTICE_META;
  children: ReactNode;
  action?: ReactNode;
  onClose?: () => void;
}) {
  const meta = NOTICE_META[tone];
  const Icon = meta.Icon;
  const style: CSSProperties = { borderLeftColor: meta.color };
  return (
    <div
      role={meta.role}
      style={style}
      className="flex items-start justify-between gap-3 rounded-sm border border-l-2 border-line bg-panel px-3 py-2 text-sm text-fg"
    >
      <div className="flex min-w-0 flex-1 items-start gap-2">
        <Icon
          className="mt-0.5 h-3.5 w-3.5 shrink-0"
          style={{ color: meta.color }}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 break-words">{children}</div>
      </div>
      {(action || onClose) && (
        <div className="flex shrink-0 items-center gap-2">
          {action}
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="p-0.5 text-faint transition-colors hover:text-fg-strong"
              aria-label="关闭提示"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  size = "md",
  ariaLabel,
  wrap = false,
}: {
  value: T;
  options: ReadonlyArray<{ value: T; label: string }>;
  onChange: (next: T) => void;
  size?: "md" | "sm";
  ariaLabel?: string;
  wrap?: boolean;
}) {
  const btnRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (options.length === 0) return;
    let nextIdx = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      nextIdx = (idx + 1) % options.length;
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      nextIdx = (idx - 1 + options.length) % options.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = options.length - 1;
    }
    if (nextIdx >= 0) {
      e.preventDefault();
      const target = options[nextIdx];
      if (target) {
        onChange(target.value);
        btnRefs.current[nextIdx]?.focus();
      }
    }
  };

  const activeIdx = Math.max(
    0,
    options.findIndex((o) => o.value === value)
  );

  return (
    <div
      className={`seg ${size === "sm" ? "seg-sm" : ""} ${wrap ? "max-w-full flex-wrap" : ""}`}
      role="radiogroup"
      aria-label={ariaLabel}
    >
      {options.map((opt, idx) => {
        const checked = opt.value === value;
        return (
          <button
            key={opt.value}
            ref={(el) => {
              btnRefs.current[idx] = el;
            }}
            type="button"
            role="radio"
            tabIndex={idx === activeIdx ? 0 : -1}
            aria-checked={checked}
            data-active={checked}
            onClick={() => onChange(opt.value)}
            onKeyDown={(e) => handleKeyDown(e, idx)}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export function Switch({
  on,
  onChange,
  disabled,
  title,
  ariaLabel,
}: {
  on: boolean;
  onChange: () => void;
  disabled?: boolean;
  title?: string;
  ariaLabel?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={ariaLabel || title}
      title={title}
      disabled={disabled}
      onClick={onChange}
      className={`relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors disabled:opacity-40 ${
        on ? "bg-accent" : "bg-line-strong"
      }`}
    >
      <span
        className={`absolute h-3 w-3 rounded-full bg-fg-strong transition-[left] duration-150 ${
          on ? "left-[14px]" : "left-[2px]"
        }`}
      />
    </button>
  );
}

export function Kv({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="kv">
      <span>{label}</span>
      <span className="num whitespace-nowrap text-fg">{children}</span>
    </div>
  );
}

export type SortDirection = "desc" | "asc" | null;

/**
 * 通用数据表排序 Hook：
 * - 点击或按 Enter/Space 依次切换：降序 (desc) → 升序 (asc) → 取消排序恢复原始顺序 (null)；
 * - 空值 (null / undefined / NaN) 始终沉底；
 * - 可选 persistKey 将排序偏好保存在 sessionStorage 中。
 */
export function useTableSort<T, K extends string>(
  rows: readonly T[],
  extractors: Record<K, (row: T) => number | string | null | undefined>,
  initialKey: K | null = null,
  initialDir: SortDirection = "desc",
  persistKey?: string
) {
  const storageKey = persistKey ? `alphapulse.v1.sort.${persistKey}` : "";

  const loadSortState = (key: string): { key: K | null; dir: SortDirection } => {
    if (key) {
      try {
        const raw = window.sessionStorage.getItem(key);
        if (raw) {
          const parsed = JSON.parse(raw) as { key: K | null; dir: SortDirection };
          if (parsed && (parsed.key === null || parsed.key in extractors)) {
            return parsed;
          }
        }
      } catch {
        // ignore
      }
    }
    return { key: initialKey, dir: initialKey ? initialDir : null };
  };

  const [sortState, setSortState] = useState<{ key: K | null; dir: SortDirection }>(() =>
    loadSortState(storageKey)
  );
  const prevStorageKeyRef = useRef(storageKey);

  useEffect(() => {
    if (prevStorageKeyRef.current !== storageKey) {
      prevStorageKeyRef.current = storageKey;
      setSortState(loadSortState(storageKey));
      return;
    }
    if (!storageKey) return;
    try {
      window.sessionStorage.setItem(storageKey, JSON.stringify(sortState));
    } catch {
      // ignore
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [storageKey, sortState]);

  const toggleSort = (key: K) => {
    setSortState((prev) => {
      if (prev.key !== key) return { key, dir: "desc" };
      if (prev.dir === "desc") return { key, dir: "asc" };
      if (prev.dir === "asc") return { key: null, dir: null };
      return { key, dir: "desc" };
    });
  };

  const { key: sortKey, dir: sortDir } = sortState;

  const sortedRows = useMemo(() => {
    if (!sortKey || !sortDir) return rows as T[];
    const getter = extractors[sortKey];
    if (!getter) return rows as T[];

    const isEmpty = (v: unknown) =>
      v === null || v === undefined || (typeof v === "number" && Number.isNaN(v)) || v === "";

    return [...rows].sort((a, b) => {
      const va = getter(a);
      const vb = getter(b);
      const ea = isEmpty(va);
      const eb = isEmpty(vb);
      if (ea && eb) return 0;
      if (ea) return 1;
      if (eb) return -1;

      const cmp =
        typeof va === "number" && typeof vb === "number"
          ? va - vb
          : String(va).localeCompare(String(vb), "zh-CN");
      return sortDir === "asc" ? cmp : -cmp;
    });
  }, [rows, extractors, sortKey, sortDir]);

  return { sortedRows, sortKey, sortDir, toggleSort };
}

export function SortableTh<K extends string>({
  label,
  field,
  activeKey,
  direction,
  onToggle,
  align = "right",
  className = "",
  title,
}: {
  label: string;
  field: K;
  activeKey: K | null;
  direction: SortDirection;
  onToggle: (field: K) => void;
  align?: "left" | "right";
  className?: string;
  title?: string;
}) {
  const isActive = activeKey === field && direction !== null;
  return (
    <th
      tabIndex={0}
      title={title}
      data-sortable="true"
      aria-sort={isActive ? (direction === "asc" ? "ascending" : "descending") : "none"}
      onClick={() => onToggle(field)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onToggle(field);
        }
      }}
      className={`${align === "right" ? "text-right" : "text-left"} ${className}`.trim()}
    >
      <span
        className={`inline-flex items-center gap-1 ${
          align === "right" ? "justify-end" : "justify-start"
        } ${isActive ? "text-fg-strong" : ""}`}
      >
        <span>{label}</span>
        {isActive ? (
          direction === "asc" ? (
            <ArrowUp className="h-3 w-3 shrink-0 text-accent" />
          ) : (
            <ArrowDown className="h-3 w-3 shrink-0 text-accent" />
          )
        ) : (
          <ArrowUpDown className="h-2.5 w-2.5 shrink-0 opacity-35" />
        )}
      </span>
    </th>
  );
}

/**
 * 单元格内嵌微缩比例条：引用设计令牌软底色，直观映射净流入、封单额或量比强度。
 */
export function MicroBar({
  value,
  max,
  tone = "auto",
  children,
}: {
  value: number | null | undefined;
  max: number;
  tone?: "auto" | "up" | "down" | "accent";
  children: ReactNode;
}) {
  const safeVal = value ?? 0;
  const ratio = max > 0 ? Math.min(100, Math.max(0, (Math.abs(safeVal) / max) * 100)) : 0;
  const resolvedTone = tone === "auto" ? (safeVal >= 0 ? "up" : "down") : tone;
  const bg =
    resolvedTone === "up"
      ? "var(--color-up-soft)"
      : resolvedTone === "down"
        ? "var(--color-down-soft)"
        : "var(--color-accent-soft)";

  return (
    <div className="relative inline-flex min-w-[60px] items-center justify-end whitespace-nowrap px-1 py-0.5">
      {ratio > 1 && (
        <span
          aria-hidden="true"
          style={{ width: `${ratio.toFixed(1)}%`, backgroundColor: bg }}
          className="pointer-events-none absolute inset-y-0 right-0 rounded-xs"
        />
      )}
      <span className="relative z-[1]">{children}</span>
    </div>
  );
}

export function QuickSymActions({
  symbol,
  name,
  price,
  theme,
  alwaysVisible = false,
  overlay = false,
  hideAlert = false,
  compactIconsOnly = false,
}: {
  symbol: string;
  name?: string;
  price?: number;
  theme?: string;
  alwaysVisible?: boolean;
  overlay?: boolean;
  hideAlert?: boolean;
  compactIconsOnly?: boolean;
}) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const cls = alwaysVisible
    ? "inline-flex items-center gap-1"
    : overlay
      ? "pointer-events-none absolute right-0 top-1/2 z-[2] inline-flex -translate-y-1/2 items-center gap-1 bg-raised pl-1.5 opacity-0 transition-opacity group-hover:pointer-events-auto group-hover:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100"
      : "inline-flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100";
  return (
    <span
      data-quick-symbol={symbol}
      onClick={(e) => e.stopPropagation()}
      className={cls}
    >
      <button
        type="button"
        onClick={(e) => {
          const tbody = (e.currentTarget as HTMLElement).closest("tbody");
          const list = tbody
            ? Array.from(tbody.querySelectorAll<HTMLElement>("[data-quick-symbol]"))
                .map((el) => el.dataset.quickSymbol || "")
                .filter(Boolean)
                .map((s) => ({ symbol: s }))
            : [{ symbol }];
          openPeek(symbol, "", list);
        }}
        className="inline-flex items-center rounded-xs border border-line-strong bg-canvas px-1 py-0.5 text-2xs leading-tight text-muted transition-colors hover:border-accent hover:text-accent"
        title="速览分时与日K (行聚焦按 Space)"
        aria-label={`速览 ${symbol}`}
      >
        <Eye className="h-3 w-3" />
      </button>
      {!hideAlert && (
        <QuickAlertPopover symbol={symbol} name={name} price={price} theme={theme} compact />
      )}
      {!compactIconsOnly && (
        <>
          <button
            type="button"
            onClick={() => navigate(`/trend?symbol=${encodeURIComponent(symbol)}`)}
            className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs leading-tight text-muted transition-colors hover:border-accent hover:text-accent"
            title="进入左右侧双视角评测"
          >
            左右侧
          </button>
          <button
            type="button"
            onClick={() => navigate(`/agents?symbol=${encodeURIComponent(symbol)}`)}
            className="rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs leading-tight text-muted transition-colors hover:border-accent hover:text-accent"
            title="发起7节点多角色多空辩论"
          >
            辩论
          </button>
        </>
      )}
    </span>
  );
}

export function SkeletonMetrics({ cols = 6 }: { cols?: 4 | 5 | 6 | 7 }) {
  const gridCls =
    cols === 4
      ? "sm:grid-cols-4"
      : cols === 5
        ? "sm:grid-cols-5"
        : cols === 7
          ? "sm:grid-cols-4 lg:grid-cols-7"
          : "sm:grid-cols-3 lg:grid-cols-6";
  return (
    <section className="panel overflow-hidden" aria-busy="true">
      <div className={`grid grid-cols-2 gap-px bg-line ${gridCls}`}>
        {Array.from({ length: cols }).map((_, idx) => (
          <div key={idx} className="bg-panel px-3.5 py-2.5">
            <div className="skeleton-block h-3 w-20" />
            <div className="skeleton-block mt-2 h-5 w-24" />
          </div>
        ))}
      </div>
    </section>
  );
}

export function SkeletonTable({ rows = 6, cols = 6 }: { rows?: number; cols?: number }) {
  return (
    <div className="divide-y divide-line" aria-busy="true">
      {Array.from({ length: rows }).map((_, rIdx) => (
        <div key={rIdx} className="flex items-center justify-between gap-4 px-3.5 py-2.5">
          <div className="skeleton-block h-3.5 w-28" />
          {Array.from({ length: Math.max(1, cols - 1) }).map((__, cIdx) => (
            <div key={cIdx} className="skeleton-block h-3.5 w-16" />
          ))}
        </div>
      ))}
    </div>
  );
}
