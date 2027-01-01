import { useRef, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { api } from "../../lib/api";
import { refreshWatchlistAfterWrite } from "../../lib/queryClient";
import { toast } from "../../stores/toast";
import type { SecuritySearchItem } from "../../types/market";
import { Button, SecuritySearchInput, type SecuritySearchResolution } from "../ui/primitives";

export function WatchlistAddForm({
  groupName,
  compact = false,
}: {
  groupName: string;
  compact?: boolean;
}) {
  const queryClient = useQueryClient();
  const [symbol, setSymbol] = useState("");
  const [selectedItem, setSelectedItem] = useState<SecuritySearchItem | null>(null);
  const [resolution, setResolution] = useState<SecuritySearchResolution | null>(null);
  const [adding, setAdding] = useState(false);
  const submitting = useRef(false);

  const resolvedSymbol = resolution?.symbol ?? (symbol.trim() || null);
  const canAdd = !adding && Boolean(resolution ? resolution.canSubmit : resolvedSymbol);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const targetSymbol = resolution?.symbol ?? symbol.trim();
    const targetItem = resolution?.item ?? selectedItem;
    if (!canAdd || !targetSymbol || submitting.current) return;
    submitting.current = true;
    setAdding(true);
    try {
      const res = await api.addWatchlist({
        symbol: targetSymbol,
        ...(targetItem ? { name: targetItem.name } : {}),
        group_name: groupName,
      });
      setSymbol("");
      setSelectedItem(null);
      await refreshWatchlistAfterWrite(queryClient);
      toast.ok(`已将 ${res.name} (${res.symbol}) 加入自选「${groupName}」`);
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
      className={"flex min-w-0 items-center gap-1.5 " + (compact ? "w-full" : "")}
    >
      <SecuritySearchInput
        value={symbol}
        onChange={(nextSym, item) => {
          setSymbol(nextSym);
          setSelectedItem(item ?? null);
        }}
        onResolutionChange={setResolution}
        controlSize="sm"
        disabled={adding}
        dropdownAlign={compact ? "right" : "left"}
        placeholder="代码 / 中文名 / 拼音"
        ariaLabel={compact ? "窄栏添加自选证券" : "添加自选证券"}
        className={compact ? "flex-1" : "w-48 max-w-full"}
      />
      <Button
        type="submit"
        size="sm"
        variant="primary"
        loading={adding}
        disabled={!canAdd}
        aria-label={compact ? "窄栏加入自选" : undefined}
        title="加入自选"
        className="shrink-0"
      >
        {!adding && <Plus className="h-3.5 w-3.5" />}
        {!compact && "添加"}
      </Button>
    </form>
  );
}
