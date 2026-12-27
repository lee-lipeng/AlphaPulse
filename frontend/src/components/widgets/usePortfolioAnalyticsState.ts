import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { readFileAsBase64 } from "../../lib/exportDoc";
import { toast } from "../../stores/toast";

export function usePortfolioAnalyticsState() {
  const queryClient = useQueryClient();
  const [symbol, setSymbol] = useState("");
  const [side, setSide] = useState<"buy" | "sell" | "t_buy" | "t_sell">("buy");
  const [price, setPrice] = useState("");
  const [shares, setShares] = useState("100");
  const [stopLoss, setStopLoss] = useState("");
  const [tradeDate, setTradeDate] = useState("");
  const [strategyTag, setStrategyTag] = useState("主线低吸");
  const [marketStage, setMarketStage] = useState("发酵期");
  const [thesis, setThesis] = useState("");
  const [showImport, setShowImport] = useState(false);
  const [csvRawText, setCsvRawText] = useState("");
  const [importStrategyTag, setImportStrategyTag] = useState("券商导入");
  const [importSyncPos, setImportSyncPos] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const analyticsQuery = useQuery({
    queryKey: ["portfolio-analytics"],
    queryFn: ({ signal }) => api.getPortfolioAnalytics(180, { signal }),
    staleTime: 30_000,
  });

  const execsQuery = useQuery({
    queryKey: ["portfolio-executions"],
    queryFn: ({ signal }) => api.listTradeExecutions(60, undefined, { signal }),
    staleTime: 30_000,
  });

  const recordMutation = useMutation({
    mutationFn: () =>
      api.recordTradeExecution({
        symbol: symbol.trim(),
        side,
        price: Number(price),
        shares: Math.round(Number(shares)),
        trade_date: tradeDate.trim() || undefined,
        strategy_tag: strategyTag,
        market_stage: marketStage,
        thesis: thesis.trim(),
        stop_loss: Number(stopLoss) > 0 ? Number(stopLoss) : null,
        sync_position: true,
      }),
    onSuccess: () => {
      toast.ok("已记录模拟买卖流水并同步模拟持仓");
      setSymbol("");
      setPrice("");
      setStopLoss("");
      setThesis("");
      void queryClient.invalidateQueries({ queryKey: ["portfolio-analytics"] });
      void queryClient.invalidateQueries({ queryKey: ["portfolio-executions"] });
      void queryClient.invalidateQueries({ queryKey: ["portfolio"] });
    },
    onError: (err: Error) => {
      toast.error(err.message || "录入流水失败");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => api.deleteTradeExecution(id),
    onSuccess: () => {
      toast.ok("已删除该笔流水");
      void queryClient.invalidateQueries({ queryKey: ["portfolio-analytics"] });
      void queryClient.invalidateQueries({ queryKey: ["portfolio-executions"] });
    },
  });

  const importMutation = useMutation({
    mutationFn: (payload: { raw_text?: string; content_base64?: string }) =>
      api.importTradeExecutionsCsv({
        ...payload,
        default_strategy_tag: importStrategyTag,
        sync_position: importSyncPos,
        deduplicate: true,
      }),
    onSuccess: (res) => {
      if (res.imported > 0) {
        toast.ok(
          `成功导入 ${res.imported} 笔成交（跳过重复 ${res.skipped_duplicates}、非交易行 ${res.skipped_non_trade}）`
        );
        setCsvRawText("");
        setShowImport(false);
        void queryClient.invalidateQueries({ queryKey: ["portfolio-analytics"] });
        void queryClient.invalidateQueries({ queryKey: ["portfolio-executions"] });
        void queryClient.invalidateQueries({ queryKey: ["portfolio"] });
      } else if (res.errors.length > 0) {
        toast.error(res.errors[0]);
      } else {
        toast.ok(`无新增记录（共解析 ${res.parsed_total} 条，重复 ${res.skipped_duplicates} 条）`);
      }
    },
    onError: (err: Error) => toast.error(err.message || "导入券商成交明细失败"),
  });

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const b64 = await readFileAsBase64(file);
      importMutation.mutate({ content_base64: b64 });
    } catch (err) {
      toast.error((err as Error).message || "读取文件失败");
    }
  };

  const data = analyticsQuery.data;
  const s = data?.summary;
  const execs = execsQuery.data?.items || [];

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!symbol.trim() || Number(price) <= 0 || Number(shares) <= 0) {
      toast.error("请选择有效的证券（支持代码 / 名称 / 拼音），并填写成交价与股数");
      return;
    }
    recordMutation.mutate();
  };

  return {
    symbol, setSymbol, side, setSide, price, setPrice, shares, setShares, stopLoss,
    setStopLoss, tradeDate, setTradeDate, strategyTag, setStrategyTag, marketStage,
    setMarketStage, thesis, setThesis, showImport, setShowImport, csvRawText, setCsvRawText,
    importStrategyTag, setImportStrategyTag, importSyncPos, setImportSyncPos, fileInputRef,
    recordMutation, deleteMutation, importMutation, handleImportFile, data, s, execs,
    handleSubmit,
  };
}
