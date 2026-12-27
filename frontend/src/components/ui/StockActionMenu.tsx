/**
 * 全站统一标的快捷上下文动作组（StockActionMenu · v5.0）：
 * 统一所有工作台表格行/卡片的标的操作入口（极速预览 / K线分析 / 左右侧 / AI辩论 / 压异动）。
 */

import { useNavigate } from "react-router-dom";
import { BarChart3, Bot, Compass, Eye, ShieldAlert } from "lucide-react";
import { useQuickPeek } from "../../stores/quickPeek";

interface StockActionMenuProps {
  symbol: string;
  name?: string;
  onOpenRedline?: (symbol: string) => void;
  compact?: boolean;
}

export function StockActionMenu({
  symbol,
  name,
  onOpenRedline,
  compact = true,
}: StockActionMenuProps) {
  const navigate = useNavigate();
  const openPeek = useQuickPeek((s) => s.openPeek);
  const encoded = encodeURIComponent(symbol);
  const btnCls = compact
    ? "inline-flex h-6 w-6 items-center justify-center rounded-[var(--radius-xs)] text-muted transition-colors hover:bg-hover hover:text-accent"
    : "inline-flex items-center gap-1 rounded-[var(--radius-xs)] border border-line px-1.5 py-0.5 text-xs text-muted hover:border-accent/50 hover:text-accent";

  return (
    <div
      className="inline-flex items-center gap-0.5"
      onClick={(e) => e.stopPropagation()}
      role="group"
      aria-label={`${name || symbol} 快捷操作`}
    >
      <button
        type="button"
        className={btnCls}
        title="极速预览分时与日K (Space)"
        aria-label={`极速预览 ${name || symbol}`}
        onClick={() => openPeek(symbol, name)}
      >
        <Eye className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        className={btnCls}
        title="打开个股深度分析工作台"
        aria-label={`打开个股分析 ${name || symbol}`}
        onClick={() => navigate(`/stock/${encoded}`)}
      >
        <BarChart3 className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        className={btnCls}
        title="左右侧双视角评分"
        aria-label={`左右侧评测 ${name || symbol}`}
        onClick={() => navigate(`/markets?tab=trend&symbol=${encoded}`)}
      >
        <Compass className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        className={btnCls}
        title="发起 AI 多空交叉辩论"
        aria-label={`AI多空辩论 ${name || symbol}`}
        onClick={() => navigate(`/research-ai?symbol=${encoded}`)}
      >
        <Bot className="h-3.5 w-3.5" />
      </button>
      {onOpenRedline && (
        <button
          type="button"
          className={btnCls}
          title="未来 5 日压异动红线沙盘"
          aria-label={`压异动沙盘 ${name || symbol}`}
          onClick={() => onOpenRedline(symbol)}
        >
          <ShieldAlert className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}
