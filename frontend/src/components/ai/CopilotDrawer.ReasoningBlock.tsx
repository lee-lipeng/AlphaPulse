import { useState } from "react";
import { Brain, ChevronDown, ChevronRight, Loader2 } from "lucide-react";

interface Props {
  reasoning: string;
  isThinking: boolean;
  hasContent: boolean;
}

/**
 * 推理模型（Kimi / DeepSeek-R1 / Qwen3 等）实时思考过程折叠面板：
 * - 仅思考阶段默认展开预览最新思考脉络，一旦正文开始输出自动折叠（若用户未手动操作）。
 */
export function ReasoningBlock({ reasoning, isThinking, hasContent }: Props) {
  const [manualToggle, setManualToggle] = useState<boolean | null>(null);

  if (!reasoning.trim()) return null;

  const expanded = manualToggle !== null ? manualToggle : isThinking && !hasContent;
  const charCount = reasoning.trim().length;

  return (
    <div className="mb-2 rounded-sm border border-accent/25 bg-accent/5 text-xs">
      <button
        type="button"
        onClick={() => setManualToggle(!expanded)}
        className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left transition-colors hover:bg-accent/10"
      >
        <div className="flex min-w-0 items-center gap-1.5">
          {isThinking && !hasContent ? (
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
          ) : (
            <Brain className="h-3.5 w-3.5 shrink-0 text-accent" />
          )}
          <span className="truncate font-medium text-fg-strong">
            {isThinking && !hasContent ? "深度思考中…" : "思考过程"}
          </span>
          <span className="num shrink-0 text-2xs text-faint">{charCount} 字</span>
        </div>
        <span className="inline-flex shrink-0 items-center gap-1 text-2xs text-faint">
          {expanded ? "收起" : "展开"}
          {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        </span>
      </button>

      {expanded && (
        <div className="max-h-52 overflow-y-auto border-t border-accent/20 px-2.5 py-2 text-xs leading-relaxed whitespace-pre-wrap text-muted">
          {reasoning}
        </div>
      )}
    </div>
  );
}
