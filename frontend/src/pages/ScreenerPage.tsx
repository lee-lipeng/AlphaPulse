/**
 * 多策略选股工厂与可视化条件编排工作台（ScreenerPage, FR-13 · v2.0）：
 * - 原生下拉全面替换为统一 Select 原语；扫描支持中途一键取消（AbortController）；
 * - 自定义策略删除接入 ConfirmPopover 二次确认，杜绝误删；
 * - 命中结果大表启用 dt-virtual 离屏渲染优化与键盘 ↑/↓/Enter 行导航。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronUp, Download, Play, Plus, Save, Square, Trash2 } from "lucide-react";
import {
  Button,
  ConfirmPopover,
  Input,
  MicroBar,
  PageHeader,
  Panel,
  QuickSymActions,
  Segmented,
  Select,
  SortableTh,
  interactiveRowProps,
  useTableSort,
} from "../components/ui/primitives";
import { api } from "../lib/api";
import { MultiFactorPanel } from "../components/widgets/MultiFactorPanel";
import { StrategyBacktestPanel } from "../components/widgets/StrategyBacktestPanel";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { useCopilotContext } from "../stores/copilotContext";
import { toast } from "../stores/toast";
import type {
  DslRule,
  ScreenerMatchItem,
  ScreenerRunResponse,
  StrategyDefinition,
  StrategyDsl,
} from "../types/market";

const OPS: Array<DslRule["op"]> = [">=", ">", "<=", "<", "==", "!="];

const NL_EXAMPLES = [
  {
    label: "欧奈尔 RPS+口袋支点",
    prompt: "筛选RPS20大于80且触发口袋支点、站上20日线的强势领涨股",
  },
  {
    label: "均线多头放量强势",
    prompt: "找出均线多头排列且站上60日线、量比大于1.2、RSI在45到75之间的趋势股",
  },
  {
    label: "低估值高安全垫",
    prompt: "筛选市盈率小于22且市净率小于2.5、站上20日线的低估值标的",
  },
];

type MatchSortField = "price" | "pct_chg" | "ret_20d" | "vol_ratio" | "score";

const SCOPE_STORAGE_KEY = "alphapulse:screener:scope";

function loadSavedScope(): "core" | "watchlist" | "lake" {
  try {
    const raw = window.localStorage.getItem(SCOPE_STORAGE_KEY);
    if (raw === "core" || raw === "watchlist" || raw === "lake") return raw;
  } catch {
    // 忽略隐私模式读取异常
  }
  return "core";
}

export function ScreenerPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [activeId, setActiveId] = useState<string>("builtin_right_ma_bull");
  const [screenerTab, setScreenerTab] = useState<"dsl" | "multifactor" | "backtest">("dsl");
  const [dsl, setDsl] = useState<StrategyDsl>({
    logic: "AND",
    rules: [
      { field: "ma_bullish", op: "==", value: 1 },
      { field: "above_ma60", op: "==", value: 1 },
      { field: "macd_hist", op: ">", value: 0 },
    ],
  });
  const [saveName, setSaveName] = useState("");
  const [nlPrompt, setNlPrompt] = useState("");
  const [nlLoading, setNlLoading] = useState(false);
  const [universeScope, setUniverseScope] = useState<"core" | "watchlist" | "lake">(loadSavedScope);
  const [excludeSt, setExcludeSt] = useState(true);
  const [excludeBse, setExcludeBse] = useState(false);
  const [result, setResult] = useState<ScreenerRunResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [tiltCollapsed, setTiltCollapsed] = useState(false);

  const scanAbortRef = useRef<AbortController | null>(null);

  const catalogQuery = useQuery({
    queryKey: ["screener-strategies"],
    queryFn: ({ signal }) => api.getScreenerStrategies({ signal }),
    staleTime: 60_000,
  });

  // OPT-26：联动盘中红绿灯总闸门与持仓/交易日志检测交易员连亏回撤冷静熔断提醒
  const tiltQuery = useQuery({
    queryKey: ["intraday-tilt-alert"],
    queryFn: ({ signal }) => api.getIntradayOverview(undefined, true, { signal }),
    staleTime: 30_000,
  });
  const tiltAlert = tiltQuery.data?.tilt_alert;

  const catalog = catalogQuery.data;
  const activeStrategy = useMemo(
    () => catalog?.strategies.find((s) => s.strategy_id === activeId) ?? null,
    [catalog?.strategies, activeId]
  );
  const currentScreenTarget = () =>
    activeStrategy && !activeStrategy.dsl ? { strategy_id: activeId } : { dsl };

  const executeScreen = async (opts: {
    strategy_id?: string;
    dsl?: StrategyDsl;
    scope?: "core" | "watchlist" | "lake";
    nextExcludeSt?: boolean;
    nextExcludeBse?: boolean;
    validateHistory?: boolean;
  }) => {
    scanAbortRef.current?.abort();
    const ctrl = new AbortController();
    scanAbortRef.current = ctrl;

    setRunning(true);
    try {
      const res = await api.runScreener(
        {
          strategy_id: opts.strategy_id,
          dsl: opts.dsl,
          run_backtest: opts.validateHistory ?? false,
          universe_scope: opts.scope || universeScope,
          exclude_st: opts.nextExcludeSt ?? excludeSt,
          exclude_bse: opts.nextExcludeBse ?? excludeBse,
        },
        { signal: ctrl.signal }
      );
      if (scanAbortRef.current !== ctrl || ctrl.signal.aborted) return;
      setResult(res);
      if (res.dsl) {
        setDsl(res.dsl);
      }
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        toast.error((err as Error).message || "策略扫描执行失败");
      }
    } finally {
      if (scanAbortRef.current === ctrl) {
        setRunning(false);
      }
    }
  };

  const setCopilotExtras = useCopilotContext((s) => s.setPageExtras);
  const clearCopilotExtras = useCopilotContext((s) => s.clearPageExtras);

  useEffect(() => {
    if (!result) return;
    setCopilotExtras("/screener", {
      strategy_id: result.strategy_id,
      strategy_name: result.strategy_name,
      universe_scope: universeScope,
      matched_count: result.matched_count,
      scanned_count: result.scanned_count,
      top_matches: (result.matches || []).slice(0, 15).map((m) => ({
        symbol: m.symbol,
        name: m.name,
        price: m.price,
        pct_chg: m.pct_chg,
        score: m.score,
        theme: m.theme,
      })),
    });
  }, [result, universeScope, setCopilotExtras]);

  useEffect(() => {
    void executeScreen({ strategy_id: "builtin_right_ma_bull" });
    return () => {
      scanAbortRef.current?.abort();
      clearCopilotExtras("/screener");
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleAddToWatchlist = async (symbol: string, name: string) => {
    try {
      await api.addWatchlist({ symbol, name, group_name: "策略精选" });
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.ok(`已将 ${name} (${symbol}) 加入自选分组「策略精选」`);
    } catch (err) {
      toast.error((err as Error).message || "加入自选失败");
    }
  };

  const handleExportCsv = () => {
    if (!result || result.matches.length === 0) return;
    const headers = [
      "代码",
      "名称",
      "题材",
      "最新价",
      "当日涨跌%",
      "20日涨跌%",
      "量比",
      "RSI14",
      "BIAS20%",
      "评分",
      "命中理由",
    ];
    const rows = result.matches.map((m) => [
      m.symbol,
      m.name,
      m.theme,
      m.price,
      m.pct_chg,
      m.ret_20d,
      m.volume_ratio,
      m.rsi14,
      m.bias20,
      m.score,
      m.reasons.join("; "),
    ]);
    const csvContent =
      "\uFEFF" +
      [headers, ...rows]
        .map((line) => line.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(","))
        .join("\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `alphapulse_screener_${result.as_of}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.ok(`已导出 ${result.matches.length} 条选股结果 CSV`);
  };

  const handleSelectStrategy = (s: StrategyDefinition) => {
    setActiveId(s.strategy_id);
    if (s.dsl) {
      setDsl(s.dsl);
    }
    void executeScreen({ strategy_id: s.strategy_id });
  };

  const handleAddRule = () => {
    setActiveId("adhoc_dsl");
    setDsl((prev) => ({
      ...prev,
      rules: [...prev.rules, { field: "volume_ratio", op: ">=", value: 1.1 }],
    }));
  };

  const handleUpdateRule = (index: number, patch: Partial<DslRule>) => {
    setActiveId("adhoc_dsl");
    setDsl((prev) => ({
      ...prev,
      rules: prev.rules.map((r, i) => (i === index ? { ...r, ...patch } : r)),
    }));
  };

  const handleRemoveRule = (index: number) => {
    setActiveId("adhoc_dsl");
    setDsl((prev) => ({
      ...prev,
      rules: prev.rules.length > 1 ? prev.rules.filter((_, i) => i !== index) : prev.rules,
    }));
  };

  const handleSaveCustom = async () => {
    const cleanName = saveName.trim();
    if (!cleanName) {
      toast.error("请先输入自定义策略名称再保存");
      return;
    }
    try {
      const res = await api.saveCustomStrategy({
        name: cleanName,
        category: "自定义策略",
        description: `可视化条件组合 (${dsl.logic}, ${dsl.rules.length} 条因子规则)`,
        dsl,
      });
      setSaveName("");
      setActiveId(res.strategy_id);
      await catalogQuery.refetch();
      toast.ok(`自定义策略「${res.name}」已保存`);
    } catch (err) {
      toast.error((err as Error).message || "保存策略失败");
    }
  };

  const handleDeleteCustom = async (sid: string, name: string) => {
    try {
      await api.deleteCustomStrategy(sid);
      await catalogQuery.refetch();
      toast.ok(`自定义策略「${name}」已删除`);
    } catch (err) {
      toast.error((err as Error).message || "删除策略失败");
    }
  };

  const runNlCompile = async (rawPrompt: string) => {
    const q = rawPrompt.trim();
    if (!q) return;
    setNlPrompt(q);
    setNlLoading(true);
    try {
      const parsed = await api.parseNaturalLanguageScreen(q, true);
      setDsl(parsed.dsl);
      setActiveId("adhoc_dsl");
      setSaveName(parsed.name.slice(0, 24));
      toast.ok(
        `${parsed.explanation}（${parsed.parser_mode === "llm" ? "AI 模型编译" : "量化语法编译"}）`
      );
      await executeScreen({ dsl: parsed.dsl });
    } catch (err) {
      toast.error((err as Error).message || "自然语言选股解析失败");
    } finally {
      setNlLoading(false);
    }
  };

  const matchSort = useTableSort<ScreenerMatchItem, MatchSortField>(
    result?.matches || [],
    useMemo(
      () => ({
        price: (m) => m.price,
        pct_chg: (m) => m.pct_chg,
        ret_20d: (m) => m.ret_20d,
        vol_ratio: (m) => m.volume_ratio,
        score: (m) => m.score,
      }),
      []
    ),
    "score",
    "desc",
    "screener-matches"
  );

  const fields = catalog?.field_catalog || [];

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
          className="rounded-[3px] border bg-panel px-3.5 py-2 text-xs"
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
      )}

      {/* 工作台三模式分段切换：避免单页长滚动，按使用流程聚焦 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segmented<"dsl" | "multifactor" | "backtest">
          ariaLabel="选股功能切换"
          value={screenerTab}
          onChange={setScreenerTab}
          options={[
            {
              value: "dsl",
              label: result ? `条件与 AI 选股 (${result.matches.length})` : "条件与 AI 选股",
            },
            { value: "multifactor", label: "多指标综合打分" },
            { value: "backtest", label: "历史策略回测" },
          ]}
        />
        <span className="text-2xs text-faint">
          {screenerTab === "dsl"
            ? "输入中文条件自动转为透明筛选规则，并统计历史 T+1/3/5/10 胜率"
            : screenerTab === "multifactor"
              ? "按动量、估值、筹码等多项指标综合权重打分排序"
              : "模拟真实 A 股 T+1、涨跌停与交易税费，检验策略历史收益与回撤"}
        </span>
      </div>

      {/* AI 自然语言转透明 JSON DSL 选股条 */}
      {screenerTab === "dsl" && (
      <>
      <section className="panel space-y-2 p-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void runNlCompile(nlPrompt);
          }}
          className="flex flex-wrap items-center gap-2"
        >
          <span className="whitespace-nowrap text-sm font-medium text-accent">AI 自然语言选股</span>
          <Input
            value={nlPrompt}
            onChange={(e) => setNlPrompt(e.target.value)}
            placeholder="输入中文条件，例如：站上20日线且均线多头排列、量比大于1.2、RSI在45到70之间…"
            aria-label="自然语言选股条件"
            className="min-w-[240px] flex-1"
          />
          <Button
            type="submit"
            variant="primary"
            loading={nlLoading}
            disabled={running}
            className="shrink-0"
          >
            {nlLoading ? "编译中…" : "转为透明 DSL 并扫描"}
          </Button>
        </form>
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-faint">常用范式一键填入：</span>
          {NL_EXAMPLES.map((ex) => (
            <button
              key={ex.label}
              type="button"
              disabled={nlLoading || running}
              onClick={() => void runNlCompile(ex.prompt)}
              className="rounded-[2px] border border-line-strong bg-canvas px-2 py-0.5 text-muted transition-colors hover:border-accent hover:text-fg-strong"
            >
              {ex.label}
            </button>
          ))}
        </div>
      </section>

      {/* 顶部紧凑策略模板网格（首屏直达 DSL 条件编排器与扫描结果，消除左侧整屏竖长列表） */}
      <Panel
        title="策略模板库"
        meta={
          catalogQuery.isLoading
            ? "加载模板中…"
            : `${catalog?.strategies.length ?? 0} 套策略${
                catalog?.lake_hydration && catalog.lake_hydration.covered_count > 0
                  ? ` · 数据湖完整历史 ${catalog.lake_hydration.mature_count}/${catalog.lake_hydration.covered_count} 只 (${catalog.lake_hydration.progress_pct.toFixed(0)}%)`
                  : ""
              }`
        }
        bodyClassName="p-2.5"
      >
        {catalogQuery.isLoading && !catalog ? (
          <div className="grid grid-cols-2 gap-2 @[760px]/main:grid-cols-4">
            {[0, 1, 2, 3].map((idx) => (
              <div key={idx} className="h-14 animate-pulse rounded-[4px] bg-raised/70" />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2 @[560px]/main:grid-cols-2 @[920px]/main:grid-cols-4">
            {(catalog?.strategies || []).map((s) => {
              const selected = s.strategy_id === activeId;
              return (
                <div
                  key={s.strategy_id}
                  role="button"
                  tabIndex={0}
                  onClick={() => handleSelectStrategy(s)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      handleSelectStrategy(s);
                    }
                  }}
                  title={s.description}
                  className={`cursor-pointer rounded-[4px] border px-2.5 py-2 transition-colors ${
                    selected
                      ? "border-accent bg-accent-deep/60"
                      : "border-line-strong bg-canvas/60 hover:border-line-hover hover:bg-raised"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-sm font-semibold text-fg-strong">{s.name}</span>
                    <div className="flex shrink-0 items-center gap-1">
                      <span className="tag text-2xs">{s.category}</span>
                      {s.source === "custom" && (
                        <ConfirmPopover
                          title={`删除策略「${s.name}」？`}
                          description="删除后无法恢复该自定义因子组合。"
                          onConfirm={() => handleDeleteCustom(s.strategy_id, s.name)}
                        >
                          {(triggerProps) => (
                            <button
                              type="button"
                              {...triggerProps}
                              aria-label={`删除自定义策略 ${s.name}`}
                              className="p-0.5 text-faint hover:text-danger"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          )}
                        </ConfirmPopover>
                      )}
                    </div>
                  </div>
                  <p className="mt-1 line-clamp-1 text-2xs text-muted">{s.description}</p>
                </div>
              );
            })}
          </div>
        )}
      </Panel>

      {/* 可视化条件编排器 + T+N 历史验证 + 选股命中列表（全宽直达） */}
      <div className="space-y-4">
        <div className="space-y-4">
          <section className="panel">
            <div className="panel-head flex-wrap gap-2 py-1.5">
              <div className="flex items-center gap-2.5">
                <span className="panel-title">可视化条件编排器 (DSL)</span>
                <Segmented<"AND" | "OR">
                  size="sm"
                  ariaLabel="条件组合逻辑"
                  value={dsl.logic}
                  onChange={(logic) => {
                    setActiveId("adhoc_dsl");
                    setDsl((prev) => ({ ...prev, logic }));
                  }}
                  options={[
                    { value: "AND", label: "全部满足 (AND)" },
                    { value: "OR", label: "任一满足 (OR)" },
                  ]}
                />
              </div>
              <Button size="sm" onClick={handleAddRule}>
                <Plus className="h-3 w-3" />
                新增因子条件
              </Button>
            </div>

            <div className="space-y-2 p-3.5">
              {dsl.rules.map((rule, idx) => (
                <div key={idx} className="flex flex-wrap items-center gap-2">
                  <Select
                    aria-label={`条件 ${idx + 1} 因子字段`}
                    value={rule.field}
                    onChange={(e) => handleUpdateRule(idx, { field: e.target.value })}
                    className="min-w-[200px] flex-1"
                  >
                    {fields.map((f) => (
                      <option key={f.field} value={f.field}>
                        {f.label}
                      </option>
                    ))}
                  </Select>
                  <Select
                    aria-label={`条件 ${idx + 1} 比较符`}
                    value={rule.op}
                    onChange={(e) =>
                      handleUpdateRule(idx, { op: e.target.value as DslRule["op"] })
                    }
                    className="num w-24"
                  >
                    {OPS.map((op) => (
                      <option key={op} value={op}>
                        {op}
                      </option>
                    ))}
                  </Select>
                  <Input
                    mono
                    type="number"
                    step="0.1"
                    aria-label={`条件 ${idx + 1} 阈值`}
                    value={rule.value}
                    onChange={(e) => {
                      const n = Number(e.target.value);
                      if (Number.isFinite(n)) handleUpdateRule(idx, { value: n });
                    }}
                    className="w-28"
                  />
                  <Button
                    onClick={() => handleRemoveRule(idx)}
                    disabled={dsl.rules.length <= 1}
                    aria-label="移除该条件"
                    title="移除该条件"
                    className="px-2 text-faint"
                  >
                    <Trash2 className="h-3 w-3" />
                  </Button>
                </div>
              ))}

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
                <div className="flex items-center gap-1.5">
                  <Input
                    value={saveName}
                    onChange={(e) => setSaveName(e.target.value)}
                    placeholder="输入名称保存为个人策略…"
                    aria-label="自定义策略名称"
                    className="w-52"
                  />
                  <Button onClick={() => void handleSaveCustom()}>
                    <Save className="h-3 w-3" />
                    保存策略
                  </Button>
                </div>
                <Button
                  variant="primary"
                  loading={running}
                  onClick={() => void executeScreen({ dsl })}
                >
                  {!running && <Play className="h-3 w-3" />}
                  {running ? "扫描验证中…" : "立即扫描并回测"}
                </Button>
              </div>
            </div>
          </section>

          {/* 轻量化历史信号验证 */}
          {result && !result.validation && (
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
              <Button
                size="sm"
                variant="default"
                disabled={running}
                onClick={() => void executeScreen({ ...currentScreenTarget(), validateHistory: true })}
              >
                运行历史验证
              </Button>
              <span>重新扫描当前条件并验证历史信号，耗时长于普通扫描。</span>
            </div>
          )}
          {result?.validation && (
            <section className="panel">
              <div className="panel-head">
                <span className="panel-title">轻量化历史信号验证（{result.strategy_name}）</span>
                <span className="num panel-meta">
                  {result.validation.lookback_window} · 累计信号 {result.validation.total_signals} 次
                </span>
              </div>
              <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-4">
                {result.validation.horizons.map((h) => (
                  <div key={h.horizon} className="bg-panel px-3.5 py-2.5">
                    <div className="flex items-center justify-between text-xs text-faint">
                      <span className="num font-semibold text-fg-strong">{h.horizon} 持仓</span>
                      <span className="num">{h.samples} 样本</span>
                    </div>
                    <div className="num mt-1.5 text-md font-semibold text-accent">
                      胜率 {h.samples > 0 ? `${h.win_rate.toFixed(1)}%` : "—"}
                    </div>
                    <div className="num mt-1 flex items-center justify-between text-xs">
                      <span className={trendClass(h.avg_return)}>
                        扣费净收 {formatPct(h.avg_return)}
                      </span>
                      {h.alpha_vs_hs300 != null ? (
                        <span className={trendClass(h.alpha_vs_hs300)}>
                          超额 {formatPct(h.alpha_vs_hs300)}
                          {h.benchmark_samples != null && h.benchmark_samples < h.samples && ` (${h.benchmark_samples}/${h.samples})`}
                        </span>
                      ) : (
                        <span className="text-faint">基准不足</span>
                      )}
                    </div>
                    {!!h.unclosed_samples && <div className="text-2xs text-warn">期末未平仓 {h.unclosed_samples} 笔</div>}
                    <div className="num mt-0.5 flex items-center justify-between text-2xs text-faint">
                      <span>赔率 {h.profit_loss_ratio ?? "—"}:1</span>
                      <span className="down">回撤 {h.max_drawdown.toFixed(1)}%</span>
                    </div>
                  </div>
                ))}
              </div>
              {result.validation.regime_slices && result.validation.regime_slices.length > 0 && (
                <div className="flex flex-wrap items-center gap-4 border-t border-line px-3.5 py-1.5 text-xs text-muted">
                  <span className="text-faint">市场环境切面验证(T+5)：</span>
                  {result.validation.regime_slices.map((rs) => (
                    <span key={rs.regime} className="num">
                      {rs.regime} 胜率 <strong className="text-fg-strong">{rs.win_rate}%</strong> (
                      <span className={trendClass(rs.avg_net_return_t5)}>
                        {formatPct(rs.avg_net_return_t5)}
                      </span>
                      , {rs.samples}次)
                    </span>
                  ))}
                </div>
              )}
              <div className="border-t border-line bg-canvas px-3.5 py-1.5 text-xs text-faint">
                {result.validation.note}
              </div>
            </section>
          )}

          {/* 当日选股扫描结果明细表 */}
          <section className="panel">
            <div className="panel-head">
              <div className="flex items-center gap-3">
                <span className="panel-title">策略命中标的池</span>
                <span className="num panel-meta">
                  扫描 {result?.scanned_count ?? 0} 只 · 命中 {result?.matched_count ?? 0} 只
                </span>
              </div>
              <Button
                size="sm"
                disabled={!result || result.matches.length === 0}
                onClick={handleExportCsv}
              >
                <Download className="h-3 w-3" />
                导出 CSV
              </Button>
            </div>
            <div className="overflow-x-auto">
              <table className="dt dt-virtual">
                <thead>
                  <tr>
                    <th>标的 / 命中依据</th>
                    <SortableTh
                      label="最新价"
                      field="price"
                      activeKey={matchSort.sortKey}
                      direction={matchSort.sortDir}
                      onToggle={matchSort.toggleSort}
                    />
                    <SortableTh
                      label="当日%"
                      field="pct_chg"
                      activeKey={matchSort.sortKey}
                      direction={matchSort.sortDir}
                      onToggle={matchSort.toggleSort}
                    />
                    <SortableTh
                      label="20日%"
                      field="ret_20d"
                      activeKey={matchSort.sortKey}
                      direction={matchSort.sortDir}
                      onToggle={matchSort.toggleSort}
                    />
                    <SortableTh
                      label="量比"
                      field="vol_ratio"
                      activeKey={matchSort.sortKey}
                      direction={matchSort.sortDir}
                      onToggle={matchSort.toggleSort}
                    />
                    <th className="text-right">RSI / BIAS</th>
                    <SortableTh
                      label="评分"
                      field="score"
                      activeKey={matchSort.sortKey}
                      direction={matchSort.sortDir}
                      onToggle={matchSort.toggleSort}
                    />
                    <th className="text-right">联动</th>
                  </tr>
                </thead>
                <tbody>
                  {matchSort.sortedRows.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-faint">
                        {running
                          ? "正在扫描全池因子并执行历史回测…"
                          : "当前股票池与策略条件下无命中标的，可切换股票池或适当放宽阈值重新扫描。"}
                      </td>
                    </tr>
                  ) : (
                    matchSort.sortedRows.map((m) => (
                      <tr
                        key={m.symbol}
                        {...interactiveRowProps(() =>
                          navigate(`/technical/${encodeURIComponent(m.symbol)}`)
                        )}
                        className="group cursor-pointer"
                      >
                        <td className="max-w-[215px]">
                          <div className="flex items-baseline gap-1.5 whitespace-nowrap">
                            <span className="font-medium text-fg-strong">{m.name}</span>
                            <span className="num text-xs text-faint">{m.symbol}</span>
                            <span className="text-2xs text-muted">· {m.theme}</span>
                          </div>
                          <div
                            className="truncate text-2xs text-faint"
                            title={m.reasons.join(" · ")}
                          >
                            {m.reasons.slice(0, 2).join(" · ")}
                          </div>
                        </td>
                        <td className="num whitespace-nowrap text-right text-fg">
                          {formatPrice(m.price, priceDigitsOf(m.symbol))}
                        </td>
                        <td
                          className={`num whitespace-nowrap text-right font-medium ${trendClass(
                            m.pct_chg
                          )}`}
                        >
                          {formatPct(m.pct_chg)}
                        </td>
                        <td className={`num whitespace-nowrap text-right ${trendClass(m.ret_20d)}`}>
                          {formatPct(m.ret_20d)}
                        </td>
                        <td className="num whitespace-nowrap text-right text-fg">
                          {m.volume_ratio.toFixed(2)}x
                        </td>
                        <td className="num whitespace-nowrap text-right text-xs text-muted">
                          {m.rsi14.toFixed(0)} / {m.bias20 > 0 ? "+" : ""}
                          {m.bias20.toFixed(1)}%
                        </td>
                        <td className="num whitespace-nowrap text-right font-semibold text-accent">
                          <MicroBar value={m.score} max={100} tone="accent">
                            {m.score.toFixed(1)}
                          </MicroBar>
                        </td>
                        <td
                          className="whitespace-nowrap text-right"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="inline-flex items-center justify-end gap-1">
                            <QuickSymActions symbol={m.symbol} alwaysVisible />
                            <button
                              type="button"
                              onClick={() => void handleAddToWatchlist(m.symbol, m.name)}
                              className="rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs leading-tight text-accent transition-colors hover:border-accent"
                              title="加入自选分组「策略精选」"
                            >
                              +自选
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </div>
      </>
      )}

      {/* P1-3：横截面多因子加权复合打分选股 */}
      {screenerTab === "multifactor" && (
        <MultiFactorPanel
          fieldCatalog={catalog?.field_catalog || []}
          presets={catalog?.multifactor_presets}
          universeScope={universeScope}
          excludeSt={excludeSt}
          excludeBse={excludeBse}
        />
      )}

      {/* V4 组合级事件驱动回测实验室 */}
      {screenerTab === "backtest" && (
        <StrategyBacktestPanel
          strategyId={activeId}
          customDsl={
            catalog?.strategies.find((s) => s.strategy_id === activeId)?.source === "plugin"
              ? undefined
              : dsl
          }
          strategyLabel={
            catalog?.strategies.find((s) => s.strategy_id === activeId)?.name || activeId
          }
        />
      )}
    </div>
  );
}
