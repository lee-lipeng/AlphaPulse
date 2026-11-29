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
import { formatPct, formatPrice, priceDigitsOf, trendClass } from "../lib/format";
import { validateSymbolCode } from "../lib/validation";
import { toast } from "../stores/toast";
import type {
  AgentReportEvent,
  DebateDossierMeta,
  FuyaoMcpProbeResponse,
} from "../types/market";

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
          onStage: (_s, msg) => setStageText(msg),
          onDossier: (meta) => {
            setDossier(meta);
            setSymbol(meta.symbol);
            setSearchParams({ symbol: meta.symbol }, { replace: true });
          },
          onReport: (rep) =>
            setReports((prev) => ({
              ...prev,
              [rep.role_id]: rep,
            })),
          onDone: (mode) => {
            setRunning(false);
            setStageText("多角色辩论与终审裁决已完成（已自动归档至本地研报库）");
            setDoneMode(mode);
            void archivedQuery.refetch();
          },
          onError: (msg) => {
            setRunning(false);
            setFailed(true);
            toast.error(msg);
          },
        },
        ctrl.signal
      );
    } catch (err) {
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
    navigator.clipboard
      ?.writeText(JSON.stringify(mcpQuery.data.client_snippet, null, 2))
      .then(() => toast.ok("MCP 客户端接入配置 JSON 已复制到剪贴板"))
      .catch(() => toast.error("复制失败"));
  };

  const analysts = [
    reports.technical_analyst,
    reports.capital_analyst,
    reports.sentiment_analyst,
    reports.news_analyst,
  ].filter(Boolean) as AgentReportEvent[];

  const bull = reports.bull_advocate;
  const bear = reports.bear_advocate;
  const chief = reports.chief_strategist;
  const completedCount = Object.keys(reports).length;
  const mcpStatus = mcpQuery.data;
  const archivedReports = archivedQuery.data?.items || [];

  return (
    <div className="space-y-4">
      <PageHeader
        title="多角色投研与双向 MCP 生态"
        meta="4 领域专家并行拆解 → 多头(Bull) vs 空头(Bear) 对抗辩论 → 首席策略风控官终审裁决"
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
                中止推演 ({completedCount}/7)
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

        {/* 7 节点状态时间线 */}
        <div className="mt-3 space-y-2 border-t border-line pt-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {DAG_NODES.map((node, idx) => {
              const isDone = Boolean(reports[node.id]);
              const isAnalystsDone =
                Boolean(reports.technical_analyst) &&
                Boolean(reports.capital_analyst) &&
                Boolean(reports.sentiment_analyst) &&
                Boolean(reports.news_analyst);
              const isDebatersDone = Boolean(reports.bull_advocate) && Boolean(reports.bear_advocate);
              const isActiveStage =
                running &&
                !isDone &&
                ((idx < 4 && !isAnalystsDone) ||
                  ((idx === 4 || idx === 5) && isAnalystsDone && !isDebatersDone) ||
                  (idx === 6 && isDebatersDone));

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
                <span className="tag text-2xs">
                  {rep.mode === "llm" ? "LLM" : "量化核验"}
                </span>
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
          bodyClassName="p-4 text-base leading-[1.75] text-fg"
        >
          <MarkdownLite text={chief.content} />
        </Panel>
      )}

      {/* AI 多智能体研报归档与发布后真实涨跌追踪 */}
      {archivedReports.length > 0 && (
        <Panel
          fill
          className="max-h-[300px]"
          title="AI 辩论研报归档与实盘跟踪"
          meta="对比研报生成基准价与最新现价验证结论质量"
        >
          <table className="dt">
            <thead>
              <tr>
                <th>归档时间</th>
                <th>研判标的</th>
                <th>综合定性</th>
                <th className="text-right">基准价</th>
                <th className="text-right">最新价</th>
                <th className="text-right">研报后表现</th>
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
                  <td className="num whitespace-nowrap text-xs text-faint">{ar.created_at}</td>
                  <td className="whitespace-nowrap">
                    <span className="font-medium text-fg-strong">{ar.name}</span>{" "}
                    <span className="num text-xs text-faint">{ar.symbol}</span>
                  </td>
                  <td className="whitespace-nowrap">
                    <span className="tag text-accent">{ar.verdict}</span>
                  </td>
                  <td className="num text-right text-muted">{ar.base_price.toFixed(2)}</td>
                  <td className="num text-right text-fg">
                    {ar.current_price != null ? ar.current_price.toFixed(2) : "—"}
                  </td>
                  <td
                    className={`num text-right font-medium ${trendClass(ar.ret_since_report_pct)}`}
                  >
                    {ar.ret_since_report_pct != null ? formatPct(ar.ret_since_report_pct) : "—"}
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

      {/* 双向 MCP 协议生态面板 */}
      <Panel
        collapsible
        panelId="mcp-ecosystem"
        title="双向 MCP 协议集成中心"
        meta="供 Claude Desktop / Cursor / Magpie 直接调用本地量化工具 + 对接同花顺扶摇 MCP"
        actions={
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={handleCopySnippet}>
              <Copy className="h-3 w-3" />
              复制 MCP 接入配置
            </Button>
            <Button size="sm" loading={probingFuyao} onClick={() => void handleProbeFuyao()}>
              {!probingFuyao && <RefreshCw className="h-3 w-3" />}
              探测扶摇 MCP
            </Button>
          </div>
        }
      >
        <div className="grid grid-cols-1 gap-4 p-4 xl:grid-cols-12">
          <div className="space-y-2 xl:col-span-7">
            <div className="text-sm font-medium text-fg-strong">
              AlphaPulse 对外 MCP 工具清单{" "}
              <span className="num text-xs font-normal text-faint">
                ({mcpStatus?.rpc_endpoint || "http://127.0.0.1:18000/api/v1/mcp/rpc"})
              </span>
            </div>
            <div className="divide-y divide-line rounded-[3px] border border-line bg-canvas">
              {(mcpStatus?.tools || []).map((t) => (
                <div key={t.name} className="px-3 py-2">
                  <div className="num text-sm font-semibold text-accent">{t.name}</div>
                  <div className="mt-0.5 text-xs text-muted">{t.description}</div>
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-3 xl:col-span-5">
            <div>
              <div className="text-sm font-medium text-fg-strong">
                外部客户端接入配置（JSON-RPC 2.0 Streamable HTTP）
              </div>
              <pre className="num mt-1.5 overflow-x-auto rounded-[3px] border border-line bg-canvas p-3 text-xs text-muted">
                {mcpStatus ? JSON.stringify(mcpStatus.client_snippet, null, 2) : "加载中…"}
              </pre>
            </div>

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
