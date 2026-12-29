/**
 * 多策略选股工厂与可视化条件编排工作台（ScreenerPage, FR-13 · v2.0）：
 * - 原生下拉全面替换为统一 Select 原语；扫描支持中途一键取消（AbortController）；
 * - 自定义策略删除接入 ConfirmPopover 二次确认，杜绝误删；
 * - 命中结果大表启用 DataTable 虚拟滚动与键盘 ↑/↓/Enter 行导航。
 */

import { AlertTriangle, ChevronDown, ChevronUp, Play, Square } from "lucide-react";
import { Button, PageHeader, Segmented } from "../components/ui/primitives";
import { StrategyBacktestPanel } from "../components/widgets/StrategyBacktestPanel";
import { toast } from "../stores/toast";
import { SCOPE_STORAGE_KEY } from "./ScreenerPage.state";
import { renderScreeningDesk } from "./ScreenerPage.ScreeningDesk";
import { useScreenerPageState } from "./ScreenerPage.state";

export function ScreenerPage() {
  const state = useScreenerPageState();
  const { activeId, activeStrategy, customStrategies, moduleStrategies, screenerTab, dsl, saveName,
    nlMeta, savingCustom, universeScope, setUniverseScope, excludeSt, setExcludeSt,
    excludeBse, setExcludeBse, running, setRunning, tiltCollapsed, setTiltCollapsed, scanAbortRef,
    tiltAlert, currentScreenTarget, executeScreen, handleSelectStrategy, handleSaveCustom,
    requestCopilotAsk,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="条件选股与回测"
        meta="经典条件筛选 + 中文一句话 AI 选股 + 多指标打分与历史胜率回测"
      >
        <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted">
          <input
            type="checkbox"
            checked={excludeSt}
            onChange={(e) => {
              const v = e.target.checked;
              setExcludeSt(v);
              void executeScreen({ ...currentScreenTarget(), nextExcludeSt: v });
            }}
            className="accent-[var(--color-accent)]"
          />
          剔除ST
        </label>
        <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted">
          <input
            type="checkbox"
            checked={excludeBse}
            onChange={(e) => {
              const v = e.target.checked;
              setExcludeBse(v);
              void executeScreen({ ...currentScreenTarget(), nextExcludeBse: v });
            }}
            className="accent-[var(--color-accent)]"
          />
          剔除北交
        </label>
        <Segmented<"core" | "watchlist" | "lake">
          size="sm"
          ariaLabel="扫描股票池范围"
          value={universeScope}
          onChange={(nextScope) => {
            setUniverseScope(nextScope);
            try {
              window.localStorage.setItem(SCOPE_STORAGE_KEY, nextScope);
            } catch {
              // ignore
            }
            void executeScreen({ ...currentScreenTarget(), scope: nextScope });
          }}
          options={[
            { value: "core", label: "核心龙头池" },
            { value: "watchlist", label: "自选股池" },
            { value: "lake", label: "全数据湖池" },
          ]}
        />
        {running ? (
          <Button
            size="sm"
            onClick={() => {
              scanAbortRef.current?.abort();
              setRunning(false);
              toast.info("已取消当前扫描任务", { durationMs: 1800 });
            }}
          >
            <Square className="h-3 w-3 text-danger" />
            取消扫描
          </Button>
        ) : (
          <Button
            size="sm"
            variant="primary"
            onClick={() => void executeScreen(currentScreenTarget())}
          >
            <Play className="h-3 w-3" />
            按当前条件扫描
          </Button>
        )}
      </PageHeader>

      {/* OPT-26：交易员日内回撤/连亏冷静熔断可折叠风控横幅 */}
      {tiltAlert?.triggered && (
        <section
          role="alert"
          className="rounded-sm border bg-panel px-3.5 py-2 text-xs"
          style={{ borderColor: "var(--color-warn)" }}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-medium text-warn">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>交易员冷静熔断提醒（Tilt Circuit Breaker）</span>
            </div>
            <button
              type="button"
              onClick={() => setTiltCollapsed((v) => !v)}
              className="inline-flex items-center gap-1 text-muted hover:text-fg-strong"
            >
              {tiltCollapsed ? "展开" : "收起"}
              {tiltCollapsed ? (
                <ChevronDown className="h-3 w-3" />
              ) : (
                <ChevronUp className="h-3 w-3" />
              )}
            </button>
          </div>
          {!tiltCollapsed && (
            <p className="mt-1.5 leading-relaxed text-fg">{tiltAlert.message}</p>
          )}
        </section>
      )}{renderScreeningDesk(state)}<div className={screenerTab === "backtest" ? "" : "hidden"}>
        <StrategyBacktestPanel
          strategyId={activeId}
          activeStrategy={activeStrategy}
          customStrategies={customStrategies}
          moduleStrategies={moduleStrategies}
          customDsl={activeStrategy?.source === "plugin" ? undefined : dsl}
          strategyLabel={
            activeStrategy?.name ||
            nlMeta?.name ||
            saveName.trim() ||
            "当前临时/自然语言策略"
          }
          draftName={saveName || nlMeta?.name || ""}
          draftOrigin={nlMeta ? "nl_screener" : "manual"}
          draftNlPrompt={nlMeta?.prompt || activeStrategy?.nl_prompt || ""}
          draftDescription={nlMeta?.explanation || activeStrategy?.description || ""}
          savingCustom={savingCustom}
          onSelectStrategy={(s) => handleSelectStrategy(s, { openBacktest: true })}
          onSaveCustomStrategy={(opts) => handleSaveCustom(opts)}
          onAskCopilot={requestCopilotAsk}
        />
      </div>
    </div>
  );
}
