import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, streamMultiAgentDebate } from "../lib/api";
import { validateSymbolCode } from "../lib/validation";
import { useOverlayDismiss } from "../stores/overlayStack";
import { toast } from "../stores/toast";
import type { AgentReportEvent, ArchivedResearchReportItem, DebateDossierMeta } from "../types/market";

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

export { PRESET_TARGETS, DAG_NODES };

export function useAgentsResearchPageState() {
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

  const [selectedArchive, setSelectedArchive] = useState<ArchivedResearchReportItem | null>(null);
  useOverlayDismiss("agents-archive-viewer", Boolean(selectedArchive), () =>
    setSelectedArchive(null)
  );

  const abortRef = useRef<AbortController | null>(null);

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
  const archivedReports = archivedQuery.data?.items || [];
  const calibration = archivedQuery.data?.calibration;
  return { navigate, setSearchParams, symbol, setSymbol, engineMode, setEngineMode, tier, setTier,
    running, setRunning, failed, stageText, dossier, reports, doneMode, selectedArchive,
    setSelectedArchive, abortRef, archivedQuery, startDebate, analysts, bull, bear, chief,
    completedCount, pluginNodeSpecs, dynamicDagNodes, totalNodeCount, archivedReports,
    calibration,
  } as const;
}
