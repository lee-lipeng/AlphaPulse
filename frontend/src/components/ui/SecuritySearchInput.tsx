/**
 * 全站统一证券联想输入框（SecuritySearchInput）：
 * - 统一支持 6 位证券代码（含/不含交易所后缀）、中文简称、拼音首字母与全拼实时检索；
 * - 使用 Portal + 动态视口贴边定位，彻底避免被祖先面板 overflow-hidden 或窄列宽度裁切；
 * - 完整实现 combobox / listbox / option 无障碍语义、IME 中文输入法保护、方向键滚动跟随与重码防误猜；
 * - 支持三种业务模式：
 *   - strict（默认）：必须解析为标准证券代码（选定项 / 唯一精确匹配 / 目录外合法 6 位代码）；
 *   - wildcard：额外允许留空或 "*" 表示全监控池（适用于盘中预警规则）；
 *   - hybrid：既支持下拉选定个股，也允许直接输入板块名/自由关键词提交（适用于个股/板块联合检索）。
 */

import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FocusEvent,
  type KeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import { Loader2, Search } from "lucide-react";
import { getCachedSecurity, useSecuritySearch } from "../../hooks/useSecuritySearch";
import { validateSymbolCode } from "../../lib/validation";
import type { SecuritySearchItem } from "../../types/market";
import { Input } from "./FormControls";
import type { SecuritySearchResolution, SecuritySearchInputProps } from "./SecuritySearchInput.types";

export type { SecuritySearchMode, SecuritySearchResolution, SecuritySearchInputProps } from "./SecuritySearchInput.types";

interface DropdownRect {
  left: number;
  width: number;
  top?: number;
  bottom?: number;
  maxHeight: number;
}

const ASCII_CODE_OR_PINYIN_RE = /^[a-z0-9.\s'-]+$/i;

function formatSecurityLabel(
  item: SecuritySearchItem,
  displayFormat: "name_symbol" | "symbol"
): string {
  return displayFormat === "symbol" ? item.symbol : `${item.name} · ${item.symbol}`;
}

export const SecuritySearchInput = forwardRef<HTMLInputElement, SecuritySearchInputProps>(
  function SecuritySearchInput(
    {
      value,
      onChange,
      onSelect,
      onResolutionChange,
      mode = "strict",
      displayFormat = "name_symbol",
      clearOnSelect = false,
      showSearchIcon = false,
      dropdownAlign = "left",
      controlSize = "sm",
      className = "",
      inputClassName = "",
      directCodeHint = "未在目录中匹配，可按代码尝试添加",
      placeholder = "代码 / 名称 / 拼音",
      disabled = false,
      required = false,
      invalid = false,
      autoFocus = false,
      ariaLabel = "搜索证券（支持代码、名称或拼音）",
      onBlur,
    },
    forwardedRef
  ) {
    const listboxId = useId();
    const containerRef = useRef<HTMLDivElement | null>(null);
    const portalRef = useRef<HTMLDivElement | null>(null);
    const localInputRef = useRef<HTMLInputElement | null>(null);

    const setMergedRef = useCallback(
      (node: HTMLInputElement | null) => {
        localInputRef.current = node;
        if (typeof forwardedRef === "function") {
          forwardedRef(node);
        } else if (forwardedRef) {
          forwardedRef.current = node;
        }
      },
      [forwardedRef]
    );

    const [inputText, setInputText] = useState<string>(() => {
      const trimmed = value.trim();
      if (!trimmed || (mode === "wildcard" && trimmed === "*")) return trimmed;
      const cached = getCachedSecurity(trimmed);
      return cached ? formatSecurityLabel(cached, displayFormat) : trimmed;
    });
    const [selected, setSelected] = useState<SecuritySearchItem | null>(() => {
      const trimmed = value.trim();
      if (!trimmed || (mode === "wildcard" && trimmed === "*")) return null;
      return getCachedSecurity(trimmed) ?? null;
    });
    const [dirty, setDirty] = useState(false);
    const [opened, setOpened] = useState(false);
    const [composing, setComposing] = useState(false);
    const [active, setActive] = useState(-1);
    const [dropdownRect, setDropdownRect] = useState<DropdownRect | null>(null);

    // 记录最近一次向上回传的 value，避免受控回流覆写用户正在输入的拼音/简称
    const lastEmittedRef = useRef<string>(value);
    const selectedRef = useRef<SecuritySearchItem | null>(selected);
    selectedRef.current = selected;
    const onChangeRef = useRef(onChange);
    onChangeRef.current = onChange;
    const onResolutionRef = useRef(onResolutionChange);
    onResolutionRef.current = onResolutionChange;

    // 同步父组件外部主动修改的 value（如提交后清空、快捷选股按钮、URL 参数变化或草稿回填）
    useEffect(() => {
      if (value === lastEmittedRef.current) return;
      lastEmittedRef.current = value;
      const trimmed = value.trim();
      setDirty(false);
      setOpened(false);
      setActive(-1);
      if (!trimmed) {
        setInputText("");
        setSelected(null);
        return;
      }
      if (mode === "wildcard" && trimmed === "*") {
        setInputText("*");
        setSelected(null);
        return;
      }
      const curSelected = selectedRef.current;
      if (curSelected && curSelected.symbol.toUpperCase() === trimmed.toUpperCase()) {
        setInputText(formatSecurityLabel(curSelected, displayFormat));
        return;
      }
      const cached = getCachedSecurity(trimmed);
      if (cached) {
        setSelected(cached);
        setInputText(formatSecurityLabel(cached, displayFormat));
      } else {
        setSelected(null);
        setInputText(trimmed);
      }
    }, [value, mode, displayFormat]);

    const key = inputText.trim();
    const isWildcardInput = mode === "wildcard" && (!key || key === "*");
    const searchEnabled =
      !disabled && !composing && !selected && !!key && !isWildcardInput && (dirty || opened);

    const search = useSecuritySearch(inputText, searchEnabled);
    const options = search.results;
    const expanded = opened && !!key && !isWildcardInput && !selected && !composing && !disabled;

    const resolution = useMemo<SecuritySearchResolution>(() => {
      if (isWildcardInput) {
        return {
          raw: key,
          item: null,
          symbol: key,
          isDirectCode: false,
          composing,
          isFetching: false,
          ambiguous: false,
          canSubmit: !disabled && !composing,
        };
      }

      if (selected) {
        return {
          raw: key,
          item: selected,
          symbol: selected.symbol,
          isDirectCode: false,
          composing,
          isFetching: false,
          ambiguous: false,
          canSubmit: !disabled && !composing,
        };
      }

      // 外部回显了合法代码但用户尚未编辑，直接视为有效值，避免初始挂载被清空
      if (!dirty && key && (mode === "hybrid" || !validateSymbolCode(key))) {
        return {
          raw: key,
          item: null,
          symbol: mode === "hybrid" && !ASCII_CODE_OR_PINYIN_RE.test(key) ? key : key.toUpperCase(),
          isDirectCode: !validateSymbolCode(key),
          composing,
          isFetching: false,
          ambiguous: false,
          canSubmit: !disabled && !composing,
        };
      }

      const lowerKey = key.toLowerCase();
      const exact = options.filter((item) =>
        [item.symbol, item.code, item.name].some((v) => v.toLowerCase() === lowerKey)
      );
      // 多个市场可能共用同一个 6 位代码（如 000001.SH 上证指数与 000001.SZ 平安银行），绝不替用户猜选
      const candidate = search.isAuthoritative
        ? exact.length === 1
          ? exact[0]
          : options.length === 1
            ? options[0]
            : null
        : null;
      const directCode =
        !options.length &&
        search.isAuthoritative &&
        !search.isFetching &&
        !validateSymbolCode(key)
          ? key.toUpperCase()
          : null;
      const ambiguous = options.length > 1 && exact.length !== 1;

      if (mode === "hybrid") {
        // hybrid 模式下，输入代码或拼音并命中唯一证券时解析为证券代码；中文板块名未点选时保持原文本以兼容板块诊断
        const preferCandidate = candidate && ASCII_CODE_OR_PINYIN_RE.test(key);
        const symbol = preferCandidate
          ? candidate.symbol
          : directCode ?? (key || null);
        return {
          raw: key,
          item: preferCandidate ? candidate : null,
          symbol,
          isDirectCode: Boolean(directCode),
          composing,
          isFetching: search.isFetching,
          ambiguous: ambiguous && ASCII_CODE_OR_PINYIN_RE.test(key),
          canSubmit: !disabled && !composing && Boolean(symbol),
        };
      }

      const symbol = candidate?.symbol ?? directCode;
      return {
        raw: key,
        item: candidate,
        symbol,
        isDirectCode: Boolean(directCode),
        composing,
        isFetching: search.isFetching,
        ambiguous,
        canSubmit: !disabled && !composing && Boolean(symbol),
      };
    }, [
      isWildcardInput,
      key,
      composing,
      disabled,
      selected,
      dirty,
      mode,
      options,
      search.isAuthoritative,
      search.isFetching,
    ]);

    // 同步解析后的值与完整解析状态给父组件
    useEffect(() => {
      onResolutionRef.current?.(resolution);
    }, [resolution]);

    useEffect(() => {
      if (!dirty && !selected) return;
      const nextEmit = resolution.symbol ?? "";
      if (nextEmit !== lastEmittedRef.current) {
        lastEmittedRef.current = nextEmit;
        onChangeRef.current(nextEmit, resolution.item);
      }
    }, [dirty, selected, resolution.symbol, resolution.item]);

    // 当候选项数量变化时修正高亮索引
    useEffect(() => {
      if (active >= options.length) {
        setActive(options.length > 0 ? 0 : -1);
      }
    }, [options.length, active]);

    // Portal 动态计算弹层位置，确保永不被 overflow-hidden 裁切且永不溢出视口
    const updateDropdownRect = useCallback(() => {
      const el = localInputRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const width = Math.min(vw - 16, Math.min(340, Math.max(rect.width, 236)));
      let left = dropdownAlign === "right" ? rect.right - width : rect.left;
      left = Math.max(8, Math.min(left, vw - width - 8));

      const spaceBelow = vh - rect.bottom - 8;
      const spaceAbove = rect.top - 8;
      if (spaceBelow < 180 && spaceAbove > spaceBelow) {
        setDropdownRect({
          left,
          width,
          bottom: vh - rect.top + 4,
          maxHeight: Math.min(256, Math.max(120, spaceAbove - 4)),
        });
      } else {
        setDropdownRect({
          left,
          width,
          top: rect.bottom + 4,
          maxHeight: Math.min(256, Math.max(120, spaceBelow - 4)),
        });
      }
    }, [dropdownAlign]);

    useLayoutEffect(() => {
      if (!expanded) return;
      updateDropdownRect();
      const onViewportChange = () => updateDropdownRect();
      window.addEventListener("resize", onViewportChange);
      window.addEventListener("scroll", onViewportChange, true);
      return () => {
        window.removeEventListener("resize", onViewportChange);
        window.removeEventListener("scroll", onViewportChange, true);
      };
    }, [expanded, updateDropdownRect]);

    const choose = useCallback(
      (item: SecuritySearchItem) => {
        setOpened(false);
        setActive(-1);
        setDirty(false);
        if (clearOnSelect) {
          setSelected(null);
          setInputText("");
          lastEmittedRef.current = "";
          onChangeRef.current("", null);
        } else {
          setSelected(item);
          setInputText(formatSecurityLabel(item, displayFormat));
          lastEmittedRef.current = item.symbol;
          onChangeRef.current(item.symbol, item);
        }
        onSelect?.(item);
        localInputRef.current?.focus();
      },
      [clearOnSelect, displayFormat, onSelect]
    );

    const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
      if (composing || event.nativeEvent.isComposing || event.keyCode === 229) {
        if (event.key === "Enter") event.preventDefault();
        return;
      }

      if (event.key === "Escape" && expanded) {
        event.preventDefault();
        event.stopPropagation();
        setOpened(false);
        setActive(-1);
        return;
      }

      if ((event.key === "ArrowDown" || event.key === "ArrowUp") && options.length > 0) {
        event.preventDefault();
        setOpened(true);
        const next =
          event.key === "ArrowDown"
            ? (active + 1) % options.length
            : active > 0
              ? active - 1
              : options.length - 1;
        setActive(next);
        document.getElementById(`${listboxId}-${next}`)?.scrollIntoView({ block: "nearest" });
        return;
      }

      if (event.key === "Enter" && expanded) {
        if (active >= 0 && options[active]) {
          event.preventDefault();
          choose(options[active]);
          return;
        }
        // 存在多个候选且无唯一匹配时，阻止盲目提交并高亮首项引导选择
        if (resolution.ambiguous && options.length > 0) {
          event.preventDefault();
          setActive(0);
          document.getElementById(`${listboxId}-0`)?.scrollIntoView({ block: "nearest" });
          return;
        }
        // 唯一命中或合法值直接回车提交时，同步收起下拉并规整展示文本，避免浮层遮挡提交结果
        if (resolution.canSubmit) {
          setOpened(false);
          setActive(-1);
          if (resolution.item && !clearOnSelect) {
            setSelected(resolution.item);
            setInputText(formatSecurityLabel(resolution.item, displayFormat));
            setDirty(false);
          }
        }
      }
    };

    const handleContainerBlur = (event: FocusEvent<HTMLDivElement>) => {
      const nextFocus = event.relatedTarget as Node | null;
      if (
        (nextFocus && containerRef.current?.contains(nextFocus)) ||
        (nextFocus && portalRef.current?.contains(nextFocus))
      ) {
        return;
      }
      if (mode !== "hybrid" && !selected && resolution.item && !clearOnSelect) {
        setSelected(resolution.item);
        setInputText(formatSecurityLabel(resolution.item, displayFormat));
        setDirty(false);
      }
      setOpened(false);
      setActive(-1);
      onBlur?.();
    };

    const activeDescendant =
      expanded && active >= 0 && options[active] ? `${listboxId}-${active}` : undefined;

    return (
      <div
        ref={containerRef}
        onBlur={handleContainerBlur}
        className={`relative min-w-0 ${className}`.trim()}
      >
        {showSearchIcon && (
          <span className="pointer-events-none absolute top-1/2 left-2 z-[1] -translate-y-1/2 text-faint">
            {search.isFetching ? (
              <Loader2 className="h-3 w-3 animate-spin text-accent" />
            ) : (
              <Search className="h-3 w-3" />
            )}
          </span>
        )}
        <Input
          ref={setMergedRef}
          controlSize={controlSize}
          invalid={invalid}
          role="combobox"
          aria-label={ariaLabel}
          aria-autocomplete="list"
          aria-expanded={expanded}
          aria-controls={expanded ? listboxId : undefined}
          aria-activedescendant={activeDescendant}
          autoComplete="off"
          autoFocus={autoFocus}
          disabled={disabled}
          required={required}
          value={inputText}
          placeholder={placeholder}
          onFocus={() => {
            if (!selected && !isWildcardInput) setOpened(true);
          }}
          onCompositionStart={() => setComposing(true)}
          onCompositionEnd={(event) => {
            setComposing(false);
            setInputText(event.currentTarget.value);
            setSelected(null);
            setDirty(true);
            setActive(-1);
            setOpened(true);
          }}
          onChange={(event) => {
            const nextVal = event.target.value;
            setInputText(nextVal);
            setSelected(null);
            setDirty(true);
            setActive(-1);
            setOpened(true);
          }}
          onKeyDown={handleKeyDown}
          className={`w-full ${showSearchIcon ? "pl-6" : ""} ${inputClassName}`.trim()}
        />

        {expanded &&
          dropdownRect &&
          typeof document !== "undefined" &&
          createPortal(
            <div
              ref={portalRef}
              style={{
                position: "fixed",
                left: dropdownRect.left,
                width: dropdownRect.width,
                top: dropdownRect.top,
                bottom: dropdownRect.bottom,
                zIndex: 80,
              }}
              className="rounded border border-line bg-panel shadow-lg"
            >
              {options.length > 0 ? (
                <div
                  id={listboxId}
                  role="listbox"
                  aria-label="匹配证券"
                  style={{ maxHeight: dropdownRect.maxHeight }}
                  className="overflow-y-auto py-1"
                >
                  {options.map((item, index) => (
                    <button
                      key={item.symbol}
                      id={`${listboxId}-${index}`}
                      type="button"
                      tabIndex={-1}
                      role="option"
                      aria-selected={active === index}
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => choose(item)}
                      className={`flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-raised ${
                        active === index ? "bg-raised text-fg-strong" : "text-fg"
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-1.5">
                        <span className="truncate">{item.name}</span>
                        {item.is_index && (
                          <span className="shrink-0 rounded-xs border border-line-strong px-1 text-2xs text-faint">
                            指数
                          </span>
                        )}
                      </span>
                      <span className="num shrink-0 text-faint">{item.symbol}</span>
                    </button>
                  ))}
                </div>
              ) : (
                <div id={listboxId} role="listbox" aria-label="匹配证券">
                  <div role="status" className="px-2.5 py-2 text-xs text-faint">
                    {search.isFetching
                      ? "搜索中…"
                      : search.failed
                        ? "搜索失败，请重试"
                        : resolution.isDirectCode
                          ? directCodeHint
                          : mode === "hybrid"
                            ? `未匹配证券，按 Enter 直接按「${key}」检索板块/关键词`
                            : "没有匹配的证券"}
                  </div>
                  {search.failed && (
                    <button
                      type="button"
                      onMouseDown={(event) => event.preventDefault()}
                      className="px-2.5 pb-2 text-xs text-accent hover:underline"
                      onClick={() => void search.retry()}
                    >
                      重试搜索
                    </button>
                  )}
                </div>
              )}
            </div>,
            document.body
          )}
      </div>
    );
  }
);
