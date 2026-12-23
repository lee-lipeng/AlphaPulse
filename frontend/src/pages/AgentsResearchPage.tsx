/**
 * 多角色多空辩论投研与双向 MCP 生态工作台（AgentsResearchPage, FR-14 · v2.0）：
 * - 新增 7 节点 DAG 状态时间线（等待 / 进行中 / 完成 / 失败），统一图标+语义色表达；
 * - 流式推演期间已完成专家节点支持单独折叠收起，方便聚焦对抗辩论与终审结论；
 * - 修正远端 MCP 在线状态徽章为系统语义色（ok / warn），替代原误用的上涨红。
 */

import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  BarChart3,
  CheckCircle2,
  Clock,
  Compass,
  Copy,
  Download,
  Loader2,
  Play,
  RefreshCw,
  Square,
} from "lucide-react";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import {
  Button,
  Input,
  PageHeader,
  Panel,
  Segmented,
  Select,
  interactiveRowProps,
} from "../components/ui/primitives";
import { api, streamMultiAgentDebate } from "../lib/api";
import {
  buildAiDebateMarkdown,
  downloadTextFile,
  markdownToStandaloneHtml,
} from "../lib/exportDoc";
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { validateSymbolCode } from "../lib/validation";
import { toast } from "../stores/toast";
import type {
  AgentReportEvent,
  DataToolInvokeResponse,
  DebateDossierMeta,
  FuyaoMcpProbeResponse,
} from "../types/market";

const TOOL_CATEGORY_LABELS: Record<string, string> = {
  ALL: "全部",
  market: "市场全景",
  stock: "个股深度",
  short_term: "连板短线",
  intraday: "盘中策略",
  macro: "全球宏观与融合",
  research: "国内宽基与期权",
  news: "消息催化",
  screener: "策略选股",
  portfolio: "自选持仓",
  review: "复盘研报",
  system: "系统治理",
  external: "外部扩展",
};

const PRESET_TARGETS = [
  { symbol: "688981.SH", name: "中芯国际" },
  { symbol: "600519.SH", name: "贵州茅台" },
  { symbol: "300750.SZ", name: "宁德时代" },
  { symbol: "300308.SZ", name: "中际旭创" },
  { symbol: "510300.SH", name: "沪深300ETF" },
];

const DAG_NODES: Array<{ id: string; short: string }> = [
  { id: "technical_analyst", short: "技术面" },
  { id: "capital_analyst", short: "资金面" },
  { id: "sentiment_analyst", short: "情绪面" },
  { id: "news_analyst", short: "消息催化" },
  { id: "bull_advocate", short: "多头立论" },
  { id: "bear_advocate", short: "空头压测" },
  { id: "chief_strategist", short: "风控终审" },
];

export function AgentsResearchPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const querySymbol = searchParams.get("symbol")?.trim() || "";

  const [symbol, setSymbol] = useState(querySymbol || "688981.SH");
  const [engineMode, setEngineMode] = useState<"llm" | "quant">("llm");
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");
  const [running, setRunning] = useState(false);
  const [failed, setFailed] = useState(false);
  const [stageText, setStageText] = useState("");
  const [dossier, setDossier] = useState<DebateDossierMeta | null>(null);
  const [reports, setReports] = useState<Record<string, AgentReportEvent>>({});
  const [doneMode, setDoneMode] = useState("");

  const [fuyaoProbe, setFuyaoProbe] = useState<FuyaoMcpProbeResponse | null>(null);
  const [probingFuyao, setProbingFuyao] = useState(false);
  const [toolCatFilter, setToolCatFilter] = useState("ALL");
  const [toolKeyword, setToolKeyword] = useState("");
  const [integrationTab, setIntegrationTab] = useState<"http" | "stdio" | "rest">("http");
  const [testingTool, setTestingTool] = useState<string>("");
  const [toolTestResult, setToolTestResult] = useState<DataToolInvokeResponse | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const mcpQuery = useQuery({
    queryKey: ["mcp-status"],
    queryFn: ({ signal }) => api.getMcpStatus({ signal }),
    staleTime: 60_000,
  });

  const archivedQuery = useQuery({
    queryKey: ["archived-reports"],
    queryFn: ({ signal }) => api.getArchivedReports("", 12, { signal }),
    staleTime: 30_000,
  });

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  useEffect(() => {
    if (querySymbol && querySymbol !== symbol) {
      abortRef.current?.abort();
      setRunning(false);
      setFailed(false);
      setSymbol(querySymbol);
      if (dossier && dossier.symbol !== querySymbol) {
        setDossier(null);
        setReports({});
        setDoneMode("");
        setStageText("");
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [querySymbol]);

  const startDebate = async (targetSym = symbol) => {
    const clean = targetSym.trim();
    const symErr = validateSymbolCode(clean);
    if (symErr) {
      toast.error(symErr);
      return;
    }

    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setSymbol(clean);
    setSearchParams({ symbol: clean }, { replace: true });
    setRunning(true);
    setFailed(false);
    setDossier(null);
    setReports({});
    setDoneMode("");
    setStageText("正在汇总本地实时行情、筹码与催化剂事实底座…");

    try {
      await streamMultiAgentDebate(
        { symbol: clean, tier, use_llm: engineMode === "llm" },
        {
          onStage: (_s, msg) => {
            if (abortRef.current !== ctrl) return;
            setStageText(msg);
          },
          onDossier: (meta) => {
            if (abortRef.current !== ctrl) return;
            setDossier(meta);
            setSymbol(meta.symbol);
            setSearchParams({ symbol: meta.symbol }, { replace: true });
          },
          onReport: (rep) => {
            if (abortRef.current !== ctrl) return;
            setReports((prev) => ({
              ...prev,
              [rep.role_id]: rep,
            }));
          },
          onDone: (mode) => {
            if (abortRef.current !== ctrl) return;
            setRunning(false);
            setStageText("多角色辩论与终审裁决已完成（已自动归档至本地研报库）");
            setDoneMode(mode);
            void archivedQuery.refetch();
          },
          onError: (msg) => {
            if (abortRef.current !== ctrl) return;
            setRunning(false);
            setFailed(true);
            toast.error(msg);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if (abortRef.current !== ctrl) return;
      if ((err as Error).name !== "AbortError") {
        setFailed(true);
        toast.error((err as Error).message || "多角色推演中断");
      }
      setRunning(false);
    }
  };

  const handleProbeFuyao = async () => {
    setProbingFuyao(true);
    try {
      const res = await api.probeFuyaoMcp();
      setFuyaoProbe(res);
      if (res.online) toast.ok("同花顺·扶摇远端 MCP 连通正常");
      else toast.warn(res.message);
    } catch (err) {
      toast.error((err as Error).message || "扶摇 MCP 探测失败");
    } finally {
      setProbingFuyao(false);
    }
  };

  const handleCopySnippet = () => {
    if (!mcpQuery.data) return;
    const payload =
      integrationTab === "stdio"
        ? mcpQuery.data.stdio_snippet || mcpQuery.data.client_snippet
        : integrationTab === "rest"
          ? mcpQuery.data.rest_examples || mcpQuery.data.client_snippet
          : mcpQuery.data.client_snippet;
    navigator.clipboard
      ?.writeText(JSON.stringify(payload, null, 2))
      .then(() => toast.ok("外部接入配置 JSON 已复制到剪贴板"))
      .catch(() => toast.error("复制失败"));
  };

  const handleQuickTestTool = async (toolName: string, inputSchema: Record<string, unknown>) => {
    setTestingTool(toolName);
    setToolTestResult(null);
    try {
      const reqFields = Array.isArray(inputSchema.required)
        ? (inputSchema.required as string[])
        : [];
      const args: Record<string, unknown> = {};
      if (reqFields.includes("symbols")) args.symbols = [symbol || "688981.SH"];
      else if (reqFields.includes("symbol")) args.symbol = symbol || "688981.SH";
      else if (reqFields.includes("query")) args.query = "茅台";
      else if (reqFields.includes("page")) args.page = "sentiment";
      if (reqFields.includes("entry_price")) args.entry_price = 100;
      if (reqFields.includes("stop_loss_price")) args.stop_loss_price = 93;

      const res = await api.invokeDataTool(toolName, args);
      setToolTestResult(res);
      if (res.ok) toast.ok(`${res.label} 试调成功 (${res.duration_ms}ms)`);
      else toast.warn(res.error || "工具返回异常");
    } catch (err) {
      toast.error((err as Error).message || "工具试调失败");
    } finally {
      setTestingTool("");
    }
  };

  const coreAnalystIds = [
    "technical_analyst",
    "capital_analyst",
    "sentiment_analyst",
    "news_analyst",
  ];
  const pluginAnalysts = Object.values(reports).filter(
    (r) => r.phase === "analyst" && !coreAnalystIds.includes(r.role_id)
  );
  const analysts = [
    ...coreAnalystIds.map((id) => reports[id]).filter(Boolean),
    ...pluginAnalysts,
  ] as AgentReportEvent[];

  const bull = reports.bull_advocate;
  const bear = reports.bear_advocate;
  const chief = reports.chief_strategist;
  const completedCount = Object.keys(reports).length;
  const pluginNodeSpecs = (dossier?.plugin_agents || []).map((a) => ({
    id: a.role_id,
    short: a.role_name.slice(0, 6),
    isPlugin: true,
  }));
  const dynamicDagNodes = [
    ...DAG_NODES.slice(0, 4).map((n) => ({ ...n, isPlugin: false })),
    ...pluginNodeSpecs,
    ...DAG_NODES.slice(4).map((n) => ({ ...n, isPlugin: false })),
  ];
  const totalNodeCount = dossier?.total_nodes || dynamicDagNodes.length;
  const mcpStatus = mcpQuery.data;
  const archivedReports = archivedQuery.data?.items || [];
  const calibration = archivedQuery.data?.calibration;

  return (
    <div className="space-y-4">
      <PageHeader
        title="AI 多视角深度研报"
        meta="基本面/技术面/资金面/消息面多角度分析 → 多空辩论 → 综合投资建议与风险提示"
      >
        <Segmented<"llm" | "quant">
          size="sm"
          ariaLabel="推演引擎模式"
          value={engineMode}
          onChange={setEngineMode}
          options={[
            { value: "llm", label: "大模型推演 (自动兜底)" },
            { value: "quant", label: "极速量化引擎 (0 Token)" },
          ]}
        />
      </PageHeader>

      {/* 顶部投研任务控制台 + 7 节点 DAG 状态时间线 */}
      <section className="panel p-3.5">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void startDebate(symbol);
          }}
          className="flex flex-wrap items-center justify-between gap-3"
        >
          <div className="flex flex-wrap items-center gap-2">
            <Input
              mono
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              placeholder="输入代码如 688981.SH"
              aria-label="多空辩论目标证券代码"
              className="w-40"
            />
            <Select
              aria-label="推理模型档位"
              value={tier}
              onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
              disabled={engineMode === "quant"}
              className="w-auto"
            >
              <option value="default">主力模型</option>
              <option value="fast">快速模型</option>
              <option value="reasoning">深度推理模型</option>
            </Select>
            {running ? (
              <Button
                onClick={() => {
                  abortRef.current?.abort();
                  setRunning(false);
                }}
              >
                <Square className="h-3 w-3 text-danger" />
                中止推演 ({completedCount}/{totalNodeCount})
              </Button>
            ) : (
              <Button type="submit" variant="primary">
                <Play className="h-3 w-3" />
                启动多角色辩论
              </Button>
            )}
            <Button
              size="sm"
              onClick={() =>
                navigate(`/technical/${encodeURIComponent(symbol.trim() || "600519.SH")}`)
              }
              title="查看该标的 K 线与技术诊断"
            >
              <BarChart3 className="h-3 w-3 text-accent" />
              K线
            </Button>
            <Button
              size="sm"
              onClick={() =>
                navigate(`/trend?symbol=${encodeURIComponent(symbol.trim() || "600519.SH")}`)
              }
              title="查看该标的左右侧六维评分"
            >
              <Compass className="h-3 w-3 text-accent" />
              左右侧
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-faint">快捷标的：</span>
            {PRESET_TARGETS.map((t) => (
              <Button
                key={t.symbol}
                size="sm"
                variant={symbol === t.symbol ? "primary" : "default"}
                onClick={() => {
                  setSymbol(t.symbol);
                  setSearchParams({ symbol: t.symbol }, { replace: true });
                }}
              >
                {t.name}
              </Button>
            ))}
          </div>
        </form>

        {/* 动态多节点 DAG 状态时间线（4 核心专家 + N 扩展插件专家 + Bull/Bear + 终审） */}
        <div className="mt-3 space-y-2 border-t border-line pt-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {dynamicDagNodes.map((node, idx) => {
              const isDone = Boolean(reports[node.id]);
              const analystEndIdx = 4 + pluginNodeSpecs.length;
              const isAnalystsDone = dynamicDagNodes
                .slice(0, analystEndIdx)
                .every((n) => Boolean(reports[n.id]));
              const isDebatersDone = Boolean(reports.bull_advocate) && Boolean(reports.bear_advocate);
              const isActiveStage =
                running &&
                !isDone &&
                ((idx < analystEndIdx && !isAnalystsDone) ||
                  ((idx === analystEndIdx || idx === analystEndIdx + 1) &&
                    isAnalystsDone &&
                    !isDebatersDone) ||
                  (idx === analystEndIdx + 2 && isDebatersDone));

              return (
                <div
                  key={node.id}
                  className={`inline-flex items-center gap-1.5 rounded-[2px] border px-2 py-1 text-xs ${
                    isDone
                      ? "border-line-strong bg-raised text-fg-strong"
                      : isActiveStage
                        ? "border-accent bg-accent-deep text-accent-strong"
                        : failed && !isDone
                          ? "border-danger/40 bg-canvas text-danger"
                          : "border-line bg-canvas text-faint"
                  }`}
                >
                  {isDone ? (
                    <CheckCircle2 className="h-3 w-3 shrink-0 text-ok" aria-hidden="true" />
                  ) : isActiveStage ? (
                    <Loader2 className="h-3 w-3 shrink-0 animate-spin text-accent" aria-hidden="true" />
                  ) : failed ? (
                    <AlertCircle className="h-3 w-3 shrink-0 text-danger" aria-hidden="true" />
                  ) : (
                    <Clock className="h-3 w-3 shrink-0 opacity-60" aria-hidden="true" />
                  )}
                  <span>{node.short}</span>
                </div>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
            <span>
              {stageText ||
                `待研判标的：${symbol} · 点击「启动多角色辩论」自动采集本地量化事实并执行 7 节点对抗推演`}
            </span>
            {doneMode && (
              <span className="tag">
                执行模式：{doneMode === "llm" ? "Magpie/LiteLLM 大模型" : "确定性量化引擎"}
              </span>
            )}
          </div>
        </div>
      </section>

      {/* 确定性事实底座横幅 */}
      {dossier && (
        <section className="panel overflow-hidden">
          <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-5">
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">研判标的</div>
              <button
                type="button"
                onClick={() => navigate(`/technical/${encodeURIComponent(dossier.symbol)}`)}
                className="mt-1 text-left text-md font-semibold text-fg-strong hover:underline"
              >
                {dossier.name} <span className="num text-xs text-faint">{dossier.symbol}</span>
              </button>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">实时价格 / 涨跌</div>
              <div className={`num mt-1 text-lg font-semibold ${trendClass(dossier.pct_chg)}`}>
                {formatPrice(dossier.price, priceDigitsOf(dossier.symbol))} (
                {formatPct(dossier.pct_chg)})
              </div>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">左侧安全边际分</div>
              <div className="num mt-1 text-lg font-semibold text-accent">
                {dossier.left_score.toFixed(1)}
              </div>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">右侧趋势动量分</div>
              <div className="num mt-1 text-lg font-semibold up">
                {dossier.right_score.toFixed(1)}
              </div>
            </div>
            <div className="bg-panel px-3.5 py-2.5">
              <div className="text-xs text-faint">大盘情绪环境</div>
              <div className="mt-1 text-md font-semibold text-fg-strong">
                {dossier.sentiment_stage}{" "}
                <span className="num text-accent">({dossier.sentiment_score})</span>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* 第一层：四维专家并行分析矩阵（支持随时折叠已完成节点） */}
      {analysts.length > 0 && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {analysts.map((rep) => (
            <Panel
              key={rep.role_id}
              collapsible
              title={rep.role_name}
              actions={
                <div className="flex items-center gap-1.5">
                  {rep.plugin && (
                    <span className="tag border-accent/40 bg-accent-deep text-2xs text-accent">
                      插件专家
                    </span>
                  )}
                  <span className="tag text-2xs">
                    {rep.mode === "llm" ? "LLM" : "量化核验"}
                  </span>
                </div>
              }
              bodyClassName="p-3.5 text-sm leading-[1.7] text-fg"
            >
              <MarkdownLite text={rep.content} />
            </Panel>
          ))}
        </div>
      )}

      {/* 第二层：多头 (Bull) vs 空头 (Bear) 对抗辩论席 */}
      {(bull || bear) && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {bull && (
            <Panel
              collapsible
              className="border-t-2 border-t-[var(--color-up)]"
              title={<span className="up">{bull.role_name}</span>}
              meta="多头逻辑与赔率立论"
              bodyClassName="p-3.5 text-sm leading-[1.7] text-fg"
            >
              <MarkdownLite text={bull.content} />
            </Panel>
          )}
          {bear && (
            <Panel
              collapsible
              className="border-t-2 border-t-[var(--color-down)]"
              title={<span className="down">{bear.role_name}</span>}
              meta="风险挑刺与证伪压测"
              bodyClassName="p-3.5 text-sm leading-[1.7] text-fg"
            >
              <MarkdownLite text={bear.content} />
            </Panel>
          )}
        </div>
      )}

      {/* 第三层：首席策略风控官终审裁决 */}
      {chief && (
        <Panel
          collapsible
          className="border-l-2 border-l-accent"
          title={<span className="text-accent">{chief.role_name}</span>}
          meta="综合定性 · 关键风控位 · 逻辑证伪条件"
          actions={
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                onClick={() => {
                  const ordered = [
                    ...analysts,
                    ...(bull ? [bull] : []),
                    ...(bear ? [bear] : []),
                    chief,
                  ];
                  const md = buildAiDebateMarkdown(dossier, ordered);
                  const symTag = (dossier?.symbol || symbol).replace(/[^A-Za-z0-9._-]/g, "_");
                  downloadTextFile(
                    md,
                    `AlphaPulse_投研辩论_${symTag}.md`,
                    "text/markdown;charset=utf-8"
                  );
                  toast.ok("已导出完整多智能体 Markdown 研报");
                }}
              >
                <Download className="h-3 w-3" />
                导出 MD
              </Button>
              <Button
                size="sm"
                onClick={() => {
                  const ordered = [
                    ...analysts,
                    ...(bull ? [bull] : []),
                    ...(bear ? [bear] : []),
                    chief,
                  ];
                  const md = buildAiDebateMarkdown(dossier, ordered);
                  const symTag = (dossier?.symbol || symbol).replace(/[^A-Za-z0-9._-]/g, "_");
                  const html = markdownToStandaloneHtml(
                    `${dossier?.name || symTag} (${dossier?.symbol || symTag}) 多智能体投研辩论报告`,
                    md
                  );
                  downloadTextFile(
                    html,
                    `AlphaPulse_投研辩论_${symTag}.html`,
                    "text/html;charset=utf-8"
                  );
                  toast.ok("已导出可打印 HTML 研报");
                }}
              >
                <Download className="h-3 w-3" />
                导出 HTML
              </Button>
            </div>
          }
          bodyClassName="p-4 text-base leading-[1.75] text-fg"
        >
          <MarkdownLite text={chief.content} />
        </Panel>
      )}

      {/* AI 多智能体研报归档与 T+3/T+5/T+10 胜率校准追踪 */}
      {archivedReports.length > 0 && (
        <Panel
          fill
          className="max-h-[420px]"
          title="AI 辩论研报归档与 T+3/5/10 胜率校准"
          meta="自动对接本地 DuckDB 前复权日线回填 T+3/5/10 真实收益，量化检验大模型与量化引擎结论质量"
          actions={
            <Button
              size="sm"
              onClick={() => {
                api
                  .backfillResearchReports()
                  .then((res) => {
                    void archivedQuery.refetch();
                    toast.ok(`T+N 收益回填完成：检查 ${res.checked} 篇，更新 ${res.updated} 篇`);
                  })
                  .catch((err: unknown) =>
                    toast.error((err as Error).message || "回填研报收益失败")
                  );
              }}
            >
              <RefreshCw className="h-3 w-3" />
              刷新 T+N 校准
            </Button>
          }
        >
          {calibration && calibration.total_reports > 0 && (
            <div className="grid grid-cols-2 gap-px border-b border-line bg-line sm:grid-cols-5">
              <div className="bg-canvas px-3 py-2 text-xs">
                <div className="text-2xs text-faint">归档 / 已兑现(T+5)</div>
                <div className="num mt-0.5 font-semibold text-fg-strong">
                  {calibration.total_reports} 篇 / {calibration.evaluated_t5} 篇
                </div>
              </div>
              <div className="bg-canvas px-3 py-2 text-xs">
                <div className="text-2xs text-faint">看多 T+3 / T+5 胜率</div>
                <div className="num mt-0.5 font-semibold text-accent">
                  {calibration.bullish_hit_rate_t3 != null ? `${calibration.bullish_hit_rate_t3}%` : "—"}
                  {" / "}
                  {calibration.bullish_hit_rate_t5 != null ? `${calibration.bullish_hit_rate_t5}%` : "—"}
                </div>
              </div>
              <div className="bg-canvas px-3 py-2 text-xs">
                <div className="text-2xs text-faint">看多 T+5 均盈 / T+10 胜率</div>
                <div className={`num mt-0.5 font-semibold ${trendClass(calibration.bullish_avg_ret_t5)}`}>
                  {calibration.bullish_avg_ret_t5 != null ? formatPct(calibration.bullish_avg_ret_t5) : "—"}
                  <span className="ml-1.5 text-2xs font-normal text-muted">
                    ({calibration.bullish_hit_rate_t10 != null ? `${calibration.bullish_hit_rate_t10}%` : "—"})
                  </span>
                </div>
              </div>
              <div className="bg-canvas px-3 py-2 text-xs">
                <div className="text-2xs text-faint">回避信号 T+5 躲跌率</div>
                <div className="num mt-0.5 font-semibold text-ok">
                  {calibration.avoid_dodge_rate_t5 != null ? `${calibration.avoid_dodge_rate_t5}%` : "—"}
                </div>
              </div>
              <div className="bg-canvas px-3 py-2 text-xs">
                <div className="text-2xs text-faint">引擎 T+5 对比</div>
                <div className="num mt-0.5 flex flex-wrap gap-x-2 text-2xs text-muted">
                  {calibration.by_engine.map((eng) => (
                    <span key={eng.engine}>
                      {eng.engine === "llm" ? "LLM" : "量化"}:
                      <strong className="ml-0.5 text-fg-strong">
                        {eng.bullish_hit_rate_t5 != null ? `${eng.bullish_hit_rate_t5}%` : `${eng.count}篇`}
                      </strong>
                    </span>
                  ))}
                </div>
              </div>
            </div>
          )}
          <table className="dt">
            <thead>
              <tr>
                <th>归档时间</th>
                <th>研判标的</th>
                <th>终审定性</th>
                <th className="text-right">基准价</th>
                <th className="text-right">最新表现</th>
                <th className="text-right">T+3</th>
                <th className="text-right">T+5</th>
                <th className="text-right">T+10</th>
                <th>引擎模式</th>
              </tr>
            </thead>
            <tbody>
              {archivedReports.map((ar) => (
                <tr
                  key={ar.id}
                  {...interactiveRowProps(() => void startDebate(ar.symbol))}
                  className="cursor-pointer"
                >
                  <td className="num whitespace-nowrap text-xs text-faint">
                    {ar.created_at.length >= 16 ? ar.created_at.slice(5, 19) : ar.created_at}
                  </td>
                  <td className="whitespace-nowrap">
                    <span className="font-medium text-fg-strong">{ar.name}</span>{" "}
                    <span className="num text-xs text-faint">{ar.symbol}</span>
                  </td>
                  <td className="whitespace-nowrap">
                    <span
                      className={`tag ${
                        ar.stance === "avoid"
                          ? "border-danger/40 text-danger"
                          : ar.stance === "bullish"
                            ? "border-[var(--color-up)]/40 up"
                            : "text-accent"
                      }`}
                    >
                      {ar.verdict}
                      {ar.confidence != null ? ` · ${ar.confidence}%` : ""}
                    </span>
                  </td>
                  <td className="num text-right text-muted">{ar.base_price.toFixed(2)}</td>
                  <td
                    className={`num text-right font-medium ${trendClass(ar.ret_since_report_pct)}`}
                  >
                    {ar.ret_since_report_pct != null ? formatPct(ar.ret_since_report_pct) : "—"}
                  </td>
                  <td className={`num text-right ${trendClass(ar.ret_t3)}`}>
                    {ar.ret_t3 != null ? formatPct(ar.ret_t3) : "—"}
                  </td>
                  <td className={`num text-right font-medium ${trendClass(ar.ret_t5)}`}>
                    {ar.ret_t5 != null ? formatPct(ar.ret_t5) : "—"}
                  </td>
                  <td className={`num text-right ${trendClass(ar.ret_t10)}`}>
                    {ar.ret_t10 != null ? formatPct(ar.ret_t10) : "—"}
                  </td>
                  <td className="whitespace-nowrap text-xs text-muted">
                    {ar.engine_mode === "llm" ? "大模型推演" : "确定性量化"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}

      {/* 统一数据工具、双向 MCP 协议与外部项目开放接口中心 */}
      <Panel
        collapsible
        panelId="mcp-ecosystem"
        title="统一数据工具 · 双向 MCP 协议与开放接口中心"
        meta={`AI 助手 Function Calling / MCP Server (HTTP+stdio) / Open REST Gateway 共享 ${mcpStatus?.tools?.length || 0} 项全站数据工具`}
        actions={
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={handleCopySnippet}>
              <Copy className="h-3 w-3" />
              复制当前接入配置
            </Button>
            <Button size="sm" loading={probingFuyao} onClick={() => void handleProbeFuyao()}>
              {!probingFuyao && <RefreshCw className="h-3 w-3" />}
              探测扶摇 MCP
            </Button>
          </div>
        }
      >
        <div className="grid grid-cols-1 gap-4 p-4 xl:grid-cols-12">
          <div className="space-y-2.5 xl:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-medium text-fg-strong">
                AlphaPulse 统一数据工具目录{" "}
                <span className="num text-xs font-normal text-faint">
                  ({mcpStatus?.tools?.length || 0} 项 · 支持 plugins/tools 热扩展)
                </span>
              </div>
              <Input
                value={toolKeyword}
                onChange={(e) => setToolKeyword(e.target.value)}
                placeholder="筛选工具名或功能关键词…"
                className="h-7 w-48 text-xs"
              />
            </div>

            <div className="flex flex-wrap gap-1">
              {Object.entries(TOOL_CATEGORY_LABELS).map(([catKey, catLabel]) => {
                const count =
                  catKey === "ALL"
                    ? mcpStatus?.tools?.length || 0
                    : (mcpStatus?.tools || []).filter((t) => (t.category || "market") === catKey)
                        .length;
                if (catKey !== "ALL" && count === 0) return null;
                const active = toolCatFilter === catKey;
                return (
                  <button
                    key={catKey}
                    type="button"
                    onClick={() => setToolCatFilter(catKey)}
                    className={`rounded-[2px] border px-2 py-0.5 text-2xs transition-colors ${
                      active
                        ? "border-accent bg-accent/15 text-accent"
                        : "border-line bg-canvas text-muted hover:text-fg-strong"
                    }`}
                  >
                    {catLabel} <span className="num opacity-75">{count}</span>
                  </button>
                );
              })}
            </div>

            <div className="max-h-[420px] divide-y divide-line overflow-y-auto rounded-[3px] border border-line bg-canvas">
              {(mcpStatus?.tools || [])
                .filter((t) => {
                  if (toolCatFilter !== "ALL" && (t.category || "market") !== toolCatFilter) {
                    return false;
                  }
                  const kw = toolKeyword.trim().toLowerCase();
                  if (!kw) return true;
                  return `${t.name} ${t.label || ""} ${t.description} ${(t.tags || []).join(" ")}`
                    .toLowerCase()
                    .includes(kw);
                })
                .map((t) => (
                  <div key={t.name} className="flex items-start justify-between gap-2 px-3 py-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-sm font-medium text-fg-strong">
                          {t.label || t.name}
                        </span>
                        <span className="num text-xs text-accent">{t.name}</span>
                        <span className="tag text-2xs text-muted">
                          {TOOL_CATEGORY_LABELS[t.category || "market"] || t.category}
                        </span>
                        {t.builtin === false && (
                          <span className="tag border-accent/50 text-2xs text-accent">外部插件</span>
                        )}
                      </div>
                      <div className="mt-0.5 text-xs text-muted">{t.description}</div>
                    </div>
                    <Button
                      size="sm"
                      loading={testingTool === t.name}
                      disabled={Boolean(testingTool && testingTool !== t.name)}
                      onClick={() => void handleQuickTestTool(t.name, t.inputSchema)}
                      className="shrink-0"
                    >
                      试调
                    </Button>
                  </div>
                ))}
            </div>

            {toolTestResult && (
              <div className="rounded-[3px] border border-line bg-canvas p-3 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <span className="font-medium text-fg-strong">
                      试调结果 · {toolTestResult.label}
                    </span>
                    <span
                      className={`tag text-2xs ${
                        toolTestResult.ok
                          ? "border-[var(--color-ok)] text-ok"
                          : "border-[var(--color-danger)] text-danger"
                      }`}
                    >
                      {toolTestResult.ok ? `成功 ${toolTestResult.duration_ms}ms` : "失败"}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setToolTestResult(null)}
                    className="text-2xs text-faint hover:text-fg-strong"
                  >
                    收起
                  </button>
                </div>
                <p className="mt-1 text-muted">{toolTestResult.summary || toolTestResult.error}</p>
                <pre className="num mt-2 max-h-56 overflow-auto rounded-[2px] border border-line bg-panel p-2 text-2xs text-muted">
                  {JSON.stringify(toolTestResult.data ?? toolTestResult.error, null, 2)}
                </pre>
              </div>
            )}
          </div>

          <div className="space-y-3 xl:col-span-5">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-sm font-medium text-fg-strong">
                  外部项目 / AI 客户端接入方式
                </div>
                <Segmented<"http" | "stdio" | "rest">
                  size="sm"
                  value={integrationTab}
                  onChange={setIntegrationTab}
                  options={[
                    { value: "http", label: "MCP HTTP" },
                    { value: "stdio", label: "MCP Stdio" },
                    { value: "rest", label: "Open REST" },
                  ]}
                />
              </div>
              <pre className="num overflow-x-auto rounded-[3px] border border-line bg-canvas p-3 text-xs text-muted">
                {mcpStatus
                  ? JSON.stringify(
                      integrationTab === "stdio"
                        ? mcpStatus.stdio_snippet || mcpStatus.client_snippet
                        : integrationTab === "rest"
                          ? mcpStatus.rest_examples || {}
                          : mcpStatus.client_snippet,
                      null,
                      2
                    )
                  : "加载中…"}
              </pre>
              {mcpStatus?.tools_rest_endpoint && (
                <div className="num rounded-[3px] border border-line bg-canvas px-2.5 py-2 text-2xs text-muted">
                  <div>MCP JSON-RPC：{mcpStatus.rpc_endpoint}</div>
                  <div>Open REST 工具网关：{mcpStatus.tools_rest_endpoint}</div>
                  <div>OpenAI Schema 导出：{mcpStatus.openai_schema_endpoint}</div>
                </div>
              )}
            </div>

            {(mcpStatus?.resources?.length || 0) > 0 && (
              <div className="rounded-[3px] border border-line bg-canvas p-3 text-xs">
                <div className="font-medium text-fg-strong">
                  MCP 只读数据资源 URI（{mcpStatus?.resources?.length || 0} 项 +{" "}
                  {mcpStatus?.resource_templates?.length || 0} 模板）
                </div>
                <div className="mt-1.5 max-h-36 space-y-1 overflow-y-auto">
                  {(mcpStatus?.resources || []).map((r) => (
                    <div key={r.uri} className="flex items-center justify-between gap-2 text-2xs">
                      <span className="num truncate text-accent">{r.uri}</span>
                      <span className="truncate text-muted">{r.name}</span>
                    </div>
                  ))}
                  {(mcpStatus?.resource_templates || []).map((rt) => (
                    <div
                      key={rt.uriTemplate}
                      className="flex items-center justify-between gap-2 text-2xs"
                    >
                      <span className="num truncate text-ok">{rt.uriTemplate}</span>
                      <span className="truncate text-muted">{rt.name}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {fuyaoProbe && (
              <div className="rounded-[3px] border border-line bg-canvas p-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-fg-strong">同花顺·扶摇远端 MCP 状态</span>
                  <span
                    className={`tag ${
                      fuyaoProbe.online
                        ? "border-[var(--color-ok)] text-ok"
                        : "border-[var(--color-warn)] text-warn"
                    }`}
                  >
                    {fuyaoProbe.online ? "在线" : fuyaoProbe.configured ? "未连通" : "未配置 Key"}
                  </span>
                </div>
                <p className="mt-1 text-muted">{fuyaoProbe.message}</p>
              </div>
            )}
          </div>
        </div>
      </Panel>
    </div>
  );
}
