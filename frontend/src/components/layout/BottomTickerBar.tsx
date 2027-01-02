/**
 * Fey Atelier 底部 28px 静默实时行情脉冲带（BottomTickerBar · v6.0）：
 * - 承接原挤占顶栏的 4 大核心指数磁带、小盘剪刀差与全市场涨跌家数，确保跨工作台常驻可见；
 * - 右侧聚合数据源在线脉搏、DuckDB 数据湖覆盖数、当前 LLM 模型网关与快捷键帮助入口；
 * - 移动端 (<sm) 自动隐藏节省视窗，桌面端可在外观设置或主题浮层一键开关。
 */

import { useNavigate } from "react-router-dom";
import { Keyboard } from "lucide-react";
import { useSettings } from "../../stores/settings";
import type { SystemHealth } from "../../types/market";
import { MarketTape } from "./MarketTape";

interface Props {
  health?: SystemHealth | null;
  onOpenShortcutHelp: () => void;
}

export function BottomTickerBar({ health, onOpenShortcutHelp }: Props) {
  const navigate = useNavigate();
  const showBottomTape = useSettings((s) => s.showBottomTape);

  if (!showBottomTape) return null;

  const activeProvidersCount =
    health?.providers.filter((p) => p.enabled && p.available && p.health.state !== "open").length ??
    0;

  return (
    <footer
      aria-label="底部实时行情与系统脉冲条"
      className="relative z-[15] hidden h-7 shrink-0 select-none items-center justify-between gap-3 border-t border-line px-4 text-2xs backdrop-blur-md sm:flex"
      style={{ background: "var(--fey-glass-bg)" }}
    >
      <MarketTape placement="bottom" />

      <div className="flex shrink-0 items-center gap-3 text-faint">
        <button
          type="button"
          onClick={() => navigate("/settings")}
          className="inline-flex items-center gap-1.5 transition-colors hover:text-fg-strong"
          title={`可用免费数据源 ${activeProvidersCount} 个 · 本地数据湖覆盖 ${health?.lake_stats.covered_symbols ?? 0} 只标的`}
        >
          <span
            className="dot"
            style={{
              background: activeProvidersCount > 0 ? "var(--color-ok)" : "var(--color-disabled)",
            }}
          />
          <span className="num text-fg">{activeProvidersCount}源</span>
          <span className="hidden lg:inline num">
            · 湖 {health?.lake_stats.covered_symbols ?? 0}
          </span>
        </button>

        <span className="hidden h-3 w-px bg-line-strong md:inline-block" />

        <button
          type="button"
          onClick={() => navigate("/settings")}
          className="hidden max-w-[180px] items-center gap-1 transition-colors hover:text-fg-strong md:inline-flex"
          title={`当前模型网关: ${health?.llm_default_model || "未配置"}（点击进入系统设置）`}
        >
          <span className="shrink-0 text-faint">
            {health?.llm_mode === "magpie" ? "Magpie" : "LLM"}
          </span>
          <span className="num truncate text-muted">
            {health?.llm_default_model?.replace(/^openai\//, "") || "未配置"}
          </span>
        </button>

        <button
          type="button"
          onClick={onOpenShortcutHelp}
          className="inline-flex items-center gap-1 rounded-xs px-1 py-0.5 text-faint transition-colors hover:bg-raised hover:text-fg-strong"
          title="查看全局键盘快捷键 (?)"
          aria-label="查看键盘快捷键帮助 (?)"
        >
          <Keyboard className="h-3 w-3" />
          <span className="num hidden xl:inline">?</span>
        </button>
      </div>
    </footer>
  );
}
