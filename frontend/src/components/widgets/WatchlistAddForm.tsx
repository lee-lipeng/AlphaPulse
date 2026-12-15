import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useSecuritySearch } from "../../hooks/useSecuritySearch";
import { api } from "../../lib/api";
import { validateSymbolCode } from "../../lib/validation";
import { toast } from "../../stores/toast";
import type { SecuritySearchItem } from "../../types/market";
import { Button, Input } from "../ui/primitives";

export function WatchlistAddForm({
  groupName,
  compact = false,
}: { groupName: string; compact?: boolean }) {
  const id = useId();
  const queryClient = useQueryClient();
  const [input, setInput] = useState("");
  const [opened, setOpened] = useState(false);
  const [composing, setComposing] = useState(false);
  const [active, setActive] = useState(-1);
  const [selected, setSelected] = useState<SecuritySearchItem | null>(null);
  const [adding, setAdding] = useState(false);
  const submitting = useRef(false);
  const field = useRef<HTMLInputElement | null>(null);
  const key = input.trim();
  const search = useSecuritySearch(input, !composing && !selected && !adding);
  const options = search.results;
  const expanded = opened && !!key && !selected && !composing && !adding;
  const exact = options.filter((item) =>
    [item.symbol, item.code, item.name].some((value) => value.toLowerCase() === key.toLowerCase()),
  );
  // 多个市场可能共用同一个 6 位代码；不替用户猜选。
  const candidate = selected ?? (exact.length === 1 ? exact[0] : options.length === 1 ? options[0] : null);
  const directCode = !options.length && !search.isFetching && !validateSymbolCode(key) ? key : null;
  const canAdd = !adding && !composing && (!!candidate || !!directCode);

  function choose(item: SecuritySearchItem) {
    setSelected(item);
    setInput(item.name + " · " + item.symbol);
    setOpened(false);
    setActive(-1);
    field.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (composing || event.nativeEvent.isComposing || event.keyCode === 229) {
      if (event.key === "Enter") event.preventDefault();
      return;
    }
    if (event.key === "Escape" && expanded) {
      event.preventDefault();
      event.stopPropagation();
      setOpened(false);
      setActive(-1);
    } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && options.length) {
      event.preventDefault();
      setOpened(true);
      const next = event.key === "ArrowDown"
        ? (active + 1) % options.length
        : active > 0 ? active - 1 : options.length - 1;
      setActive(next);
      document.getElementById(id + "-" + next)?.scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter" && expanded && options[active]) {
      event.preventDefault();
      choose(options[active]);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const symbol = candidate?.symbol ?? directCode;
    if (!canAdd || !symbol || submitting.current) return;
    submitting.current = true;
    setAdding(true);
    setOpened(false);
    try {
      const res = await api.addWatchlist({
        symbol,
        ...(candidate ? { name: candidate.name } : {}),
        group_name: groupName,
      });
      setInput("");
      setSelected(null);
      setActive(-1);
      await queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok("已将 " + res.name + " (" + res.symbol + ") 加入自选观察");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "添加自选失败");
    } finally {
      submitting.current = false;
      setAdding(false);
    }
  }

  return (
    <form
      onSubmit={(event) => void submit(event)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpened(false);
      }}
      className={"flex min-w-0 items-center gap-1.5 " + (compact ? "w-full" : "")}
    >
      <div className={"relative min-w-0 " + (compact ? "flex-1" : "w-48 max-w-full")}>
        <Input
          ref={field}
          controlSize="sm"
          role="combobox"
          aria-label={compact ? "窄栏添加自选证券" : "添加自选证券"}
          aria-autocomplete="list"
          aria-expanded={expanded}
          aria-controls={expanded ? id : undefined}
          aria-activedescendant={expanded && options[active] ? id + "-" + active : undefined}
          autoComplete="off"
          disabled={adding}
          value={input}
          placeholder="代码 / 中文名 / 拼音"
          onFocus={() => setOpened(true)}
          onCompositionStart={() => setComposing(true)}
          onCompositionEnd={(event) => {
            setComposing(false);
            setInput(event.currentTarget.value);
            setOpened(true);
          }}
          onChange={(event) => {
            setInput(event.target.value);
            setSelected(null);
            setActive(-1);
            setOpened(true);
          }}
          onKeyDown={onKeyDown}
          className="w-full"
        />
        {expanded && (
          <div className="absolute left-0 right-0 top-full z-30 mt-1 rounded border border-line bg-panel shadow-lg">
            {options.length > 0 ? (
              <div id={id} role="listbox" aria-label="匹配证券" className="max-h-64 overflow-y-auto py-1">
                {options.map((item, index) => (
                  <button
                    key={item.symbol}
                    id={id + "-" + index}
                    type="button"
                    tabIndex={-1}
                    role="option"
                    aria-selected={active === index}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => choose(item)}
                    className={"flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left text-xs hover:bg-raised "
                      + (active === index ? "bg-raised text-fg-strong" : "text-fg")}
                  >
                    <span className="min-w-0 truncate">{item.name}</span>
                    <span className="num shrink-0 text-faint">{item.symbol}</span>
                  </button>
                ))}
              </div>
            ) : (
              <div id={id} role="listbox" aria-label="匹配证券">
                <div role="status" className="px-2 py-2 text-xs text-faint">
                  {search.isFetching ? "搜索中…" : search.failed
                    ? "搜索失败，请重试" : directCode ? "未在目录中匹配，可按代码尝试添加" : "没有匹配的证券"}
                </div>
                {search.failed && (
                  <button type="button" className="px-2 pb-2 text-xs text-accent" onClick={() => void search.retry()}>
                    重试搜索
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>
      <Button type="submit" size="sm" variant="primary" loading={adding} disabled={!canAdd}
        aria-label={compact ? "窄栏加入自选" : undefined} title="加入自选" className="shrink-0">
        {!adding && <Plus className="h-3.5 w-3.5" />}
        {!compact && "添加"}
      </Button>
    </form>
  );
}
