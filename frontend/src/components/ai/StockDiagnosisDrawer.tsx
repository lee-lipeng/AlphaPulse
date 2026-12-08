/**
 * 个股 AI 研判侧边面板（支持 LiteLLM 与 Magpie 本地网关，采用统一设计令牌与复制操作）。
 */

import { useEffect, useRef, useState } from "react";
import { Copy, Play, Square } from "lucide-react";
import { streamStockDiagnosis } from "../../lib/api";
import { toast } from "../../stores/toast";
import { MarkdownLite } from "../ui/MarkdownLite";
import { Button, Notice, Select } from "../ui/primitives";

interface Props {
  symbol: string;
  name: string;
}

export function StockDiagnosisDrawer({ symbol, name }: Props) {
  const [question, setQuestion] = useState("");
  const [tier, setTier] = useState<"default" | "fast" | "reasoning">("default");
  const [streaming, setStreaming] = useState(false);
  const [output, setOutput] = useState("");
  const [error, setError] = useState("");
  const [meta, setMeta] = useState<{
    model: string;
    gateway_mode: string;
    provenance: Record<string, string>;
  } | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    abortRef.current?.abort();
    setStreaming(false);
    setOutput("");
    setError("");
    setMeta(null);
    setQuestion("");
    return () => {
      abortRef.current?.abort();
    };
  }, [symbol]);

  const handleStart = async () => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setStreaming(true);
    setOutput("");
    setError("");
    setMeta(null);

    try {
      await streamStockDiagnosis(
        { symbol, question, tier },
        {
          onMeta: (m) => {
            if (abortRef.current !== ctrl) return;
            setMeta(m);
          },
          onDelta: (chunk) => {
            if (abortRef.current !== ctrl) return;
            setOutput((prev) => prev + chunk);
          },
          onDone: () => {
            if (abortRef.current !== ctrl) return;
            setStreaming(false);
          },
          onError: (msg) => {
            if (abortRef.current !== ctrl) return;
            setError(msg);
            setStreaming(false);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if (abortRef.current !== ctrl) return;
      if ((err as Error).name !== "AbortError") {
        setError((err as Error).message || "诊断流中断");
      }
      setStreaming(false);
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setStreaming(false);
  };

  const targetLabel = name === symbol ? symbol : `${name} (${symbol})`;

  return (
    <div className="panel flex h-full flex-col overflow-hidden">
      <div className="panel-head">
        <span className="panel-title">技术面诊断</span>
        <div className="flex items-center gap-2">
          {output && !streaming && (
            <button
              type="button"
              onClick={() => {
                navigator.clipboard
                  ?.writeText(output)
                  .then(() => toast.ok("诊断结论已复制", { durationMs: 2000 }))
                  .catch(() => toast.error("复制失败"));
              }}
              className="inline-flex items-center gap-1 text-xs text-faint hover:text-fg-strong"
            >
              <Copy className="h-3 w-3" />
              复制
            </button>
          )}
          <Select
            aria-label="诊断模型档位"
            controlSize="sm"
            value={tier}
            onChange={(e) => setTier(e.target.value as "default" | "fast" | "reasoning")}
            className="w-auto"
          >
            <option value="default">主力模型</option>
            <option value="fast">快速模型</option>
            <option value="reasoning">推理模型</option>
          </Select>
        </div>
      </div>

      <div className="border-b border-line p-3">
        <textarea
          rows={2}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              void handleStart();
            }
          }}
          placeholder={`针对 ${targetLabel} 输入补充问题，留空则执行标准技术面与左右侧分析`}
          className="input"
        />
        <div className="mt-2 flex items-center justify-between gap-2">
          <span className="text-xs text-faint">注入本地实时行情与指标数据</span>
          {streaming ? (
            <Button onClick={handleStop}>
              <Square className="h-3 w-3 text-danger" />
              停止
            </Button>
          ) : (
            <Button variant="primary" onClick={() => void handleStart()}>
              <Play className="h-3 w-3" />
              开始分析
            </Button>
          )}
        </div>
      </div>

      {meta && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-canvas px-3 py-1.5 text-xs text-faint">
          <span>{meta.gateway_mode === "magpie" ? "Magpie" : "LiteLLM"}</span>
          <span className="num text-muted">{meta.model}</span>
          <span className="num">截至 {meta.provenance.latest_bar_date}</span>
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-3.5 text-base leading-[1.7] text-fg">
        {error && (
          <div className="mb-3">
            <Notice tone="error">
              <div>{error}</div>
              <div className="mt-1 text-xs text-muted">
                请前往「系统配置」检查 Magpie 网关或 LiteLLM 模型凭据。
              </div>
            </Notice>
          </div>
        )}
        {output ? (
          <div>
            <MarkdownLite text={output} />
            {streaming && <span className="caret" />}
          </div>
        ) : (
          !error && (
            <div className="flex h-44 items-center justify-center px-4 text-center text-sm text-faint">
              点击「开始分析」，基于当前 K 线、均线/MACD/KDJ/RSI、筹码分布与支撑压力位生成结构化研判。
            </div>
          )
        )}
      </div>

      <div className="border-t border-line px-3 py-2 text-2xs text-faint">
        基于公开行情计算，仅供研究参考，不构成投资建议。
      </div>
    </div>
  );
}
