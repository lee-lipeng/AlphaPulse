/**
 * 系统配置页（SettingsPage · v2.0）：
 * 1. 终端界面与实时交互偏好（标准/紧凑密度模式、盘中自动轮询总开关、报价跳动闪烁开关）；
 * 2. 模型网关（Magpie 本地网关探测与接管 / LiteLLM 多供应商直连，支持 Ctrl+S 保存）；
 * 3. 免费数据源健康监控与同花顺·扶摇掩码密钥配置；
 * 4. 已注册插件启停治理。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, AlertTriangle, Database, Download, Lock, RefreshCw, RotateCcw, Save, Upload } from "lucide-react";
import {
  Button,
  Field,
  Input,
  Kbd,
  PageHeader,
  Panel,
  SecretInput,
  Segmented,
  Select,
  Switch,
} from "../components/ui/primitives";
import { api } from "../lib/api";
import { getExternalApiKey, setExternalApiKey } from "../lib/env";
import { downloadTextFile } from "../lib/exportDoc";
import {
  CUSTOM_QUOTE_PRESETS,
  DEFAULT_CUSTOM_QUOTE_COLORS,
  QUOTE_MODE_OPTIONS,
  THEME_CATALOG,
  isValidHexColor,
  normalizeHexColor,
  useSettings,
  type Density,
  type QuoteColorMode,
} from "../stores/settings";
import { toast } from "../stores/toast";

function getProviderPrefix(model: string): string {
  return model.includes("/") ? model.split("/")[0].trim() || "openai" : "openai";
}

export function SettingsPage() {
  const queryClient = useQueryClient();

  // 界面与交互全局设置
  const theme = useSettings((s) => s.theme);
  const setTheme = useSettings((s) => s.setTheme);
  const quoteColorMode = useSettings((s) => s.quoteColorMode);
  const setQuoteColorMode = useSettings((s) => s.setQuoteColorMode);
  const customQuoteColors = useSettings((s) => s.customQuoteColors);
  const setCustomQuoteColors = useSettings((s) => s.setCustomQuoteColors);
  const resetCustomQuoteColors = useSettings((s) => s.resetCustomQuoteColors);
  // 本地 HEX 文本输入草稿，仅合法 HEX 落盘，失焦时自动归一化或回滚
  const [hexDrafts, setHexDrafts] = useState<Partial<Record<"up" | "down" | "flat" | "accent", string>>>({});
  const activeThemeMeta = THEME_CATALOG.find((t) => t.id === theme) || THEME_CATALOG[0];
  const density = useSettings((s) => s.density);
  const setDensity = useSettings((s) => s.setDensity);
  const autoRefresh = useSettings((s) => s.autoRefresh);
  const setAutoRefresh = useSettings((s) => s.setAutoRefresh);
  const tickFlash = useSettings((s) => s.tickFlash);
  const setTickFlash = useSettings((s) => s.setTickFlash);
  const refreshOverrides = useSettings((s) => s.refreshOverrides);
  const setRefreshOverride = useSettings((s) => s.setRefreshOverride);

  const [fuyaoKey, setFuyaoKey] = useState("");
  const [externalApiKey, setExternalApiKeyState] = useState(() => getExternalApiKey());
  const [gatewayMode, setGatewayMode] = useState<"magpie" | "litellm_direct">("litellm_direct");
  const [magpieUrl, setMagpieUrl] = useState("http://127.0.0.1:3425");
  const [defaultModel, setDefaultModel] = useState("deepseek/deepseek-chat");
  const [fastModel, setFastModel] = useState("");
  const [reasoningModel, setReasoningModel] = useState("");
  // 草稿按提供商分别存储，不能随主力模型切换误写到其它供应商。
  const [keyDraft, setKeyDraft] = useState<{ provider: string; value: string } | null>(null);
  const [baseDraft, setBaseDraft] = useState<{ provider: string; value: string } | null>(null);
  const [magpieModels, setMagpieModels] = useState<string[]>([]);
  const [manualModelInput, setManualModelInput] = useState(false);
  const [hydratedLlm, setHydratedLlm] = useState(false);


  const [busyAction, setBusyAction] = useState<string>("");
  const [settingsTab, setSettingsTab] = useState<"appearance" | "llm" | "data" | "plugins">(
    "appearance"
  );
  const [backupPass, setBackupPass] = useState("");
  const [restorePass, setRestorePass] = useState("");
  const [restoreMode, setRestoreMode] = useState<"merge" | "replace">("merge");
  const backupFileRef = useRef<HTMLInputElement | null>(null);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: ({ signal }) => api.getSystemHealth({ signal }),
  });

  const llmQuery = useQuery({
    queryKey: ["llm-config"],
    queryFn: ({ signal }) => api.getLLMConfig({ signal }),
  });

  const pluginsQuery = useQuery({
    queryKey: ["system-plugins"],
    queryFn: ({ signal }) => api.getPlugins({ signal }),
  });

  const lakeHealthQuery = useQuery({
    queryKey: ["system-lake-health"],
    queryFn: ({ signal }) => api.getLakeHealth({ signal }),
    staleTime: 30_000,
  });

  const diagnosticsQuery = useQuery({
    queryKey: ["system-diagnostics"],
    queryFn: ({ signal }) => api.getSystemDiagnostics({ signal }),
    staleTime: 15_000,
    enabled: settingsTab === "plugins" || settingsTab === "llm",
  });

  const lakeHealth = lakeHealthQuery.data;
  const diagnostics = diagnosticsQuery.data;

  const handleLakeAction = async (kind: "hydrate" | "eod" | "options") => {
    setBusyAction(`lake-${kind}`);
    try {
      if (kind === "hydrate") {
        await api.triggerLakeHydrate(80);
        toast.ok("已触发一批 80 只活跃股历史日线水合补齐");
      } else if (kind === "eod") {
        await api.triggerLakeSyncEod();
        toast.ok("全市场当日 EOD 快照与主力资金落湖完成");
      } else {
        const res = await api.syncOptionsData(15);
        toast.ok(
          `15日衍生品回补完成：期权 ${res.option_stats_rows} 条 · 中金所 ${res.cffex_position_rows} 条`
        );
      }
      await Promise.all([lakeHealthQuery.refetch(), healthQuery.refetch()]);
    } catch (err) {
      toast.error((err as Error).message || "数据湖同步任务失败");
    } finally {
      setBusyAction("");
    }
  };

  const toMagpieModelValue = (rawId: string) =>
    rawId.startsWith("openai/") ? rawId : `openai/${rawId}`;

  const providerPrefix = getProviderPrefix(defaultModel);
  const directKey = keyDraft?.provider === providerPrefix ? keyDraft.value : "";
  const directBase = baseDraft?.provider === providerPrefix
    ? baseDraft.value
    : llmQuery.data?.config.direct_providers?.[providerPrefix]?.api_base ?? "";

  // 首次获取后端 LLM 配置时同步至表单状态
  useEffect(() => {
    const cfg = llmQuery.data?.config;
    if (!cfg || hydratedLlm) return;
    setHydratedLlm(true);
    setGatewayMode(cfg.gateway_mode);
    setMagpieUrl(cfg.magpie_gateway_url || "http://127.0.0.1:3425");
    setDefaultModel(cfg.default_model);
    setFastModel(cfg.fast_model);
    setReasoningModel(cfg.reasoning_model);
    setMagpieModels(cfg.available_models_snapshot || []);

    if (
      cfg.gateway_mode === "magpie" &&
      (!cfg.available_models_snapshot || cfg.available_models_snapshot.length === 0)
    ) {
      api
        .probeMagpie(cfg.magpie_gateway_url || "http://127.0.0.1:3425", false)
        .then((probeRes) => {
          if (probeRes.online && probeRes.models.length > 0) {
            setMagpieModels(probeRes.models);
          }
        })
        .catch(() => {});
    }
  }, [llmQuery.data?.config, hydratedLlm]);

  const saveLLMConfig = useCallback(async () => {
    if (!hydratedLlm || busyAction) return;
    if (!defaultModel.trim() || (defaultModel.includes("/") && !defaultModel.split("/")[0].trim())) {
      toast.error("主力模型名称不能为空");
      return;
    }
    setBusyAction("save-llm");
    try {
      const directProviders =
        gatewayMode === "litellm_direct"
          ? {
              [providerPrefix]: {
                ...(directKey.trim() ? { api_key: directKey.trim() } : {}),
                api_base: directBase.trim(),
              },
            }
          : {};

      const existingBudget = llmQuery.data?.config.daily_token_budget;
      const res = await api.updateLLMConfig({
        gateway_mode: gatewayMode,
        magpie_gateway_url: magpieUrl.trim(),
        api_base: `${magpieUrl.trim().replace(/\/+$/, "")}/v1`,
        default_model: defaultModel.trim(),
        fast_model: fastModel.trim(),
        reasoning_model: reasoningModel.trim(),
        direct_providers: directProviders,
        ...(existingBudget ? { daily_token_budget: existingBudget } : {}),
      });
      setKeyDraft((prev) => prev === keyDraft && prev?.provider === providerPrefix ? null : prev);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["llm-config"] }),
        queryClient.invalidateQueries({ queryKey: ["system-health"] }),
      ]);
      toast.ok(`模型网关配置已写入 ${res.config.config_path} 并热重载`);
    } catch (err) {
      toast.error((err as Error).message || "保存模型配置失败");
    } finally {
      setBusyAction("");
    }
  }, [
    hydratedLlm, busyAction, defaultModel, providerPrefix, gatewayMode, directKey, directBase,
    keyDraft, magpieUrl, fastModel, reasoningModel, llmQuery.data?.config.daily_token_budget, queryClient,
  ]);

  // 仅在模型网关页签已水合完成时支持 Ctrl+S 保存模型配置
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        if (settingsTab !== "llm" || !hydratedLlm) return;
        e.preventDefault();
        void saveLLMConfig();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [saveLLMConfig, settingsTab, hydratedLlm]);

  const handleSaveFuyao = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!fuyaoKey.trim()) {
      toast.error("请输入同花顺·扶摇 API Key");
      return;
    }
    setBusyAction("fuyao");
    try {
      await api.updateProviderConfig("fuyao", {
        enabled: true,
        priority: 10,
        api_key: fuyaoKey.trim(),
      });
      setFuyaoKey("");
      await healthQuery.refetch();
      toast.ok("同花顺·扶摇 API Key 已加密保存并激活");
    } catch (err) {
      toast.error((err as Error).message || "保存扶摇 Key 失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleProbeMagpie = async (autoActivate: boolean) => {
    setBusyAction("probe-magpie");
    try {
      const res = await api.probeMagpie(magpieUrl.trim(), autoActivate);
      if (res.online) toast.ok(res.message);
      else toast.error(res.message);

      if (res.online && res.models.length > 0) {
        setMagpieModels(res.models);
        setManualModelInput(false);
      }
      if (res.activated && res.config) {
        setGatewayMode("magpie");
        setDefaultModel(res.config.default_model);
        setFastModel(res.config.fast_model);
        setReasoningModel(res.config.reasoning_model);
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["llm-config"] }),
          queryClient.invalidateQueries({ queryKey: ["system-health"] }),
        ]);
      }
    } catch (err) {
      toast.error((err as Error).message || "探测 Magpie 网关失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleTestLLM = async () => {
    setBusyAction("test-llm");
    try {
      const res = await api.testLLMConnection();
      toast.ok(`[${res.gateway_mode} · ${res.model}] 连通正常`, { detail: res.content });
    } catch (err) {
      toast.error((err as Error).message || "模型连通性测试失败");
    } finally {
      setBusyAction("");
    }
  };

  const handleSyncSecurities = async () => {
    setBusyAction("sync-sec");
    try {
      const res = await api.syncSecurities();
      toast.ok(`证券目录同步完成：${res.synced} 只标的（${res.source}）`);
      void healthQuery.refetch();
    } catch (err) {
      toast.error((err as Error).message || "同步证券目录失败");
    } finally {
      setBusyAction("");
    }
  };

  const providers = healthQuery.data?.providers || [];
  const llmCfg = llmQuery.data?.config ?? null;
  const presets = llmQuery.data?.presets || [];
  const [reloadingPlugins, setReloadingPlugins] = useState(false);
  const plugins = pluginsQuery.data?.items || [];
  const pluginLoadErrors = pluginsQuery.data?.load_errors || diagnostics?.plugin_load_errors || [];
  const pluginsDir = pluginsQuery.data?.plugins_dir || "";

  const invalidateAfterPluginChange = async () => {
    await Promise.all([
      pluginsQuery.refetch(),
      queryClient.invalidateQueries({ queryKey: ["notify-types"] }),
      queryClient.invalidateQueries({ queryKey: ["system-health"] }),
      queryClient.invalidateQueries({ queryKey: ["screener-strategies"] }),
      queryClient.invalidateQueries({ queryKey: ["system-diagnostics"] }),
    ]);
  };

  const handleReloadPlugins = async () => {
    setReloadingPlugins(true);
    try {
      const res = await api.reloadPlugins();
      await invalidateAfterPluginChange();
      const errCnt = res.load_errors?.length || 0;
      if (errCnt > 0) {
        toast.warn(`插件重载完成：加载 ${res.loaded} 个外部插件，${errCnt} 个文件加载失败`);
      } else {
        toast.ok(`插件热重载完成：加载 ${res.loaded} 个外部插件（共 ${res.total} 项）`);
      }
    } catch (err) {
      toast.error((err as Error).message || "插件热重载失败");
    } finally {
      setReloadingPlugins(false);
    }
  };
  const overrideCount = Object.keys(refreshOverrides).length;

  return (
    <div className="space-y-4">
      <PageHeader title="系统设置" meta="主题外观、AI 模型接口、行情数据源管理、本地备份与插件运行状态">
        <Segmented<"appearance" | "llm" | "data" | "plugins">
          size="sm"
          ariaLabel="系统设置分组"
          wrap
          value={settingsTab}
          onChange={setSettingsTab}
          options={[
            { value: "appearance", label: "外观与交互" },
            { value: "llm", label: "AI 模型设置" },
            { value: "data", label: "数据源与本地数据" },
            {
              value: "plugins",
              label:
                pluginLoadErrors.length > 0
                  ? `插件与状态 (${pluginLoadErrors.length}异常)`
                  : "插件与运行状态",
            },
          ]}
        />
      </PageHeader>

      {/* 1. 终端皮肤、涨跌语义色与实时交互偏好 */}
      {settingsTab === "appearance" && (
      <>
      <Panel
        title="外观皮肤与实时交互偏好"
        meta="6 套金融级深浅皮肤 · 切换后全站与图表零闪烁热重载并持久化至本地"
      >
        {/* 主题皮肤与涨跌色模式 */}
        <div className="space-y-3 border-b border-line bg-panel p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-fg-strong">终端主题皮肤（6 套专业预设）</div>
              <div className="mt-0.5 text-xs text-faint">
                也可在顶部状态栏随时一键切换或悬停预览
              </div>
            </div>
            <Segmented<QuoteColorMode>
              size="sm"
              ariaLabel="涨跌语义色切换"
              value={quoteColorMode}
              onChange={setQuoteColorMode}
              options={QUOTE_MODE_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
            />
          </div>
          <div className="grid grid-cols-2 gap-2 @[640px]/main:grid-cols-3 @[1020px]/main:grid-cols-6">
            {THEME_CATALOG.map((item) => {
              const active = item.id === theme;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTheme(item.id)}
                  className={`flex flex-col gap-1.5 rounded-[5px] border p-2 text-left transition-colors ${
                    active
                      ? "border-accent bg-raised text-fg-strong"
                      : "border-line bg-canvas/60 text-muted hover:border-line-strong hover:text-fg"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-xs font-semibold">{item.name}</span>
                    <span
                      className="flex h-3.5 w-8 shrink-0 overflow-hidden rounded-[2px] border border-line-strong"
                      aria-hidden="true"
                    >
                      <span className="h-full flex-1" style={{ background: item.canvas }} />
                      <span className="h-full flex-1" style={{ background: item.panel }} />
                      <span className="h-full w-2.5" style={{ background: item.accent }} />
                    </span>
                  </div>
                  <span className="truncate text-2xs text-faint">{item.subtitle}</span>
                </button>
              );
            })}
          </div>

          {/* 自定义涨跌色与界面强调色工作台 */}
          <div className="space-y-2.5 rounded-[5px] border border-line bg-canvas/70 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-xs font-semibold text-fg-strong">
                  涨跌语义色与自定义色板（默认红涨绿跌 · 联动 K 线、ECharts 与全站多空指标）
                </div>
                <div className="mt-0.5 text-2xs text-faint">
                  支持自由调整上涨/看多、下跌/看空、平盘中性及界面强调色，修改后立即热重载并本地持久化
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {CUSTOM_QUOTE_PRESETS.map((p) => {
                  const useUp = activeThemeMeta.isLight ? p.lightUp : p.up;
                  const useDown = activeThemeMeta.isLight ? p.lightDown : p.down;
                  const useFlat = activeThemeMeta.isLight ? p.lightFlat : p.flat;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => {
                        setHexDrafts({});
                        setQuoteColorMode("custom");
                        setCustomQuoteColors({ up: useUp, down: useDown, flat: useFlat });
                        toast.ok(`已应用「${p.name}」配色`, { durationMs: 1800 });
                      }}
                      className="inline-flex items-center gap-1.5 rounded-[3px] border border-line bg-panel px-2 py-1 text-2xs text-muted hover:border-line-hover hover:text-fg-strong"
                      title={p.desc}
                    >
                      <span className="h-2 w-2 rounded-full" style={{ background: useUp }} />
                      <span className="h-2 w-2 rounded-full" style={{ background: useDown }} />
                      <span>{p.name}</span>
                    </button>
                  );
                })}
                <Button
                  size="sm"
                  onClick={() => {
                    setHexDrafts({});
                    resetCustomQuoteColors();
                    toast.ok("已恢复 A 股默认红涨绿跌与当前皮肤默认强调色", { durationMs: 1800 });
                  }}
                >
                  恢复默认
                </Button>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {(
                [
                  { key: "up", label: "上涨 / 看多 / 顺风色", hint: "--color-up" },
                  { key: "down", label: "下跌 / 看空 / 逆风色", hint: "--color-down" },
                  { key: "flat", label: "平盘 / 中性色", hint: "--color-flat" },
                ] as const
              ).map(({ key, label, hint }) => {
                const curVal = isValidHexColor(customQuoteColors[key])
                  ? customQuoteColors[key]
                  : DEFAULT_CUSTOM_QUOTE_COLORS[key];
                const inputVal = hexDrafts[key] ?? curVal;
                const draftInvalid = hexDrafts[key] !== undefined && normalizeHexColor(hexDrafts[key]) === null;
                return (
                  <div
                    key={key}
                    className="flex items-center justify-between gap-2 rounded-[4px] border border-line bg-panel px-2.5 py-2"
                  >
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-fg-strong">{label}</div>
                      <div className={`num text-2xs ${draftInvalid ? "text-danger" : "text-faint"}`}>
                        {draftInvalid ? "请输入 #RRGGBB" : hint}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="color"
                        aria-label={`选择${label}`}
                        value={curVal}
                        onChange={(e) => {
                          setHexDrafts((d) => ({ ...d, [key]: undefined }));
                          setQuoteColorMode("custom");
                          setCustomQuoteColors({ [key]: e.target.value });
                        }}
                        className="h-6 w-7 cursor-pointer rounded-[3px] border border-line-strong bg-transparent p-0"
                      />
                      <input
                        type="text"
                        aria-invalid={draftInvalid}
                        value={inputVal}
                        onChange={(e) => {
                          const v = e.target.value;
                          setHexDrafts((d) => ({ ...d, [key]: v }));
                          const norm = normalizeHexColor(v);
                          if (norm && v.trim().replace(/^#/, "").length === 6) {
                            setQuoteColorMode("custom");
                            setCustomQuoteColors({ [key]: norm });
                          }
                        }}
                        onBlur={() => {
                          const raw = hexDrafts[key];
                          if (raw !== undefined) {
                            const norm = normalizeHexColor(raw);
                            if (norm) {
                              setQuoteColorMode("custom");
                              setCustomQuoteColors({ [key]: norm });
                            } else {
                              toast.warn("HEX 色值无效，已回滚至上次有效颜色", { durationMs: 1800 });
                            }
                            setHexDrafts((d) => ({ ...d, [key]: undefined }));
                          }
                        }}
                        maxLength={7}
                        className={`num w-[74px] rounded-[3px] border bg-canvas px-1.5 py-1 text-2xs text-fg focus:outline-none ${
                          draftInvalid ? "border-danger" : "border-line focus:border-accent"
                        }`}
                      />
                    </div>
                  </div>
                );
              })}

              {/* 可选全局强调色 */}
              {(() => {
                const pickerVal = isValidHexColor(customQuoteColors.accent)
                  ? customQuoteColors.accent
                  : activeThemeMeta.accent;
                const inputVal = hexDrafts.accent ?? customQuoteColors.accent;
                const draftInvalid =
                  hexDrafts.accent !== undefined &&
                  hexDrafts.accent.trim() !== "" &&
                  normalizeHexColor(hexDrafts.accent) === null;
                return (
                  <div className="flex items-center justify-between gap-2 rounded-[4px] border border-line bg-panel px-2.5 py-2">
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-fg-strong">
                        界面强调色（可选）
                      </div>
                      <div className="text-2xs text-faint">
                        {isValidHexColor(customQuoteColors.accent) ? (
                          <button
                            type="button"
                            onClick={() => {
                              setHexDrafts((d) => ({ ...d, accent: undefined }));
                              setCustomQuoteColors({ accent: "" });
                            }}
                            className="text-accent hover:underline"
                          >
                            恢复皮肤原色
                          </button>
                        ) : (
                          "当前跟随主题皮肤"
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="color"
                        aria-label="选择自定义界面强调色"
                        value={pickerVal}
                        onChange={(e) => {
                          setHexDrafts((d) => ({ ...d, accent: undefined }));
                          setCustomQuoteColors({ accent: e.target.value });
                        }}
                        className="h-6 w-7 cursor-pointer rounded-[3px] border border-line-strong bg-transparent p-0"
                      />
                      <input
                        type="text"
                        aria-invalid={draftInvalid}
                        placeholder={activeThemeMeta.accent}
                        value={inputVal}
                        onChange={(e) => {
                          const v = e.target.value;
                          setHexDrafts((d) => ({ ...d, accent: v }));
                          if (v.trim() === "") {
                            setCustomQuoteColors({ accent: "" });
                          } else {
                            const norm = normalizeHexColor(v);
                            if (norm && v.trim().replace(/^#/, "").length === 6) {
                              setCustomQuoteColors({ accent: norm });
                            }
                          }
                        }}
                        onBlur={() => {
                          const raw = hexDrafts.accent;
                          if (raw !== undefined) {
                            if (raw.trim() === "") {
                              setCustomQuoteColors({ accent: "" });
                            } else {
                              const norm = normalizeHexColor(raw);
                              if (norm) {
                                setCustomQuoteColors({ accent: norm });
                              } else {
                                toast.warn("强调色 HEX 无效，已回滚", { durationMs: 1800 });
                              }
                            }
                            setHexDrafts((d) => ({ ...d, accent: undefined }));
                          }
                        }}
                        maxLength={7}
                        className={`num w-[74px] rounded-[3px] border bg-canvas px-1.5 py-1 text-2xs text-fg placeholder:text-faint focus:outline-none ${
                          draftInvalid ? "border-danger" : "border-line focus:border-accent"
                        }`}
                      />
                    </div>
                  </div>
                );
              })()}
            </div>

            {/* 实时预览条 */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[4px] border border-line bg-panel px-3 py-2 text-xs">
              <div className="num flex flex-wrap items-center gap-3">
                <span className="text-muted">实时效果预览：</span>
                <span className="up rounded-[2px] bg-up/10 px-1.5 py-0.5 font-semibold">
                  +5.68% 涨 / 看多共振
                </span>
                <span className="flat rounded-[2px] border border-line px-1.5 py-0.5">
                  0.00% 平盘中性
                </span>
                <span className="down rounded-[2px] bg-down/10 px-1.5 py-0.5 font-semibold">
                  -3.12% 跌 / 承压逆风
                </span>
              </div>
              <span className="tag border-accent text-2xs text-accent">
                模式：{QUOTE_MODE_OPTIONS.find((o) => o.value === quoteColorMode)?.label ?? quoteColorMode}
              </span>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-px bg-line @[760px]/main:grid-cols-2 @[1080px]/main:grid-cols-3">
          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[160px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">表格与控件密度</div>
              <div className="mt-0.5 text-xs text-faint">
                紧凑模式将行高由 34px 收敛为 28px，单屏可多容纳约 20% 标的行
              </div>
            </div>
            <Segmented<Density>
              size="sm"
              ariaLabel="界面密度切换"
              value={density}
              onChange={setDensity}
              options={[
                { value: "standard", label: "标准" },
                { value: "compact", label: "紧凑" },
              ]}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[160px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">盘中自适应自动刷新</div>
              <div className="mt-0.5 text-xs text-faint">
                开启后按竞价/连续交易时段自动轮询，切到后台标签页自动暂停
                {overrideCount > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      Object.keys(refreshOverrides).forEach((k) => setRefreshOverride(k, undefined));
                      toast.ok("已恢复全部页面的默认时段轮询策略", { durationMs: 2000 });
                    }}
                    className="ml-1.5 text-accent hover:underline"
                  >
                    (重置 {overrideCount} 个页面自定义频率)
                  </button>
                )}
              </div>
            </div>
            <Switch
              ariaLabel="盘中自动刷新总开关"
              on={autoRefresh}
              onChange={() => setAutoRefresh(!autoRefresh)}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[160px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">实时报价跳动闪烁</div>
              <div className="mt-0.5 text-xs text-faint">
                WebSocket 推送价格变动时触发 600ms 红/绿微弱底色脉冲
              </div>
            </div>
            <Switch
              ariaLabel="报价跳动闪烁开关"
              on={tickFlash}
              onChange={() => setTickFlash(!tickFlash)}
            />
          </div>
        </div>
      </Panel>

      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Lock className="h-3.5 w-3.5 text-accent" />
            远程外部访问密钥（X-API-Key）
          </span>
        }
        meta="仅存当前浏览器 localStorage · 当后端通过局域网/公网部署并启用 ALPHAPULSE_EXTERNAL_API_KEY 时自动随 REST 与 SSE 请求注入"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const trimmed = externalApiKey.trim();
            setExternalApiKey(trimmed);
            setExternalApiKeyState(trimmed);
            void queryClient.invalidateQueries();
            toast.ok(trimmed ? "外部访问密钥已保存，正在刷新受保护接口" : "已清空外部访问密钥");
          }}
          className="flex flex-wrap items-center gap-2 p-3.5"
        >
          <SecretInput
            value={externalApiKey}
            onChange={(e) => setExternalApiKeyState(e.target.value)}
            placeholder="本机访问无需填写；远程部署时填入后端 ALPHAPULSE_EXTERNAL_API_KEY"
            className="min-w-[260px] flex-1"
          />
          <Button type="submit" size="sm" variant="primary">
            保存密钥
          </Button>
          {externalApiKey && (
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setExternalApiKey("");
                setExternalApiKeyState("");
                void queryClient.invalidateQueries();
                toast.info("已清除本地外部访问密钥");
              }}
            >
              清除
            </Button>
          )}
        </form>
      </Panel>
      </>
      )}

      {/* 2. 模型网关 */}
      {settingsTab === "llm" && (
      <>
      {diagnostics && (
        <section className="panel flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-medium text-fg-strong">当日 LLM Token 预算</span>
            <span className="num text-muted">
              已消耗{" "}
              <strong className="text-fg-strong">
                {diagnostics.llm_usage.tokens_used.toLocaleString("zh-CN")}
              </strong>{" "}
              /{" "}
              {diagnostics.llm_usage.daily_token_budget > 0
                ? diagnostics.llm_usage.daily_token_budget.toLocaleString("zh-CN")
                : "不限"}
            </span>
            <span className="num text-faint">调用 {diagnostics.llm_usage.requests} 次</span>
          </div>
          {diagnostics.llm_usage.daily_token_budget > 0 && (
            <div className="flex items-center gap-2">
              <div className="h-1.5 w-32 overflow-hidden rounded-full bg-canvas">
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    width: `${Math.min(100, diagnostics.llm_usage.utilization_pct)}%`,
                    background:
                      diagnostics.llm_usage.utilization_pct >= 85
                        ? "var(--color-danger)"
                        : diagnostics.llm_usage.utilization_pct >= 60
                          ? "var(--color-warn)"
                          : "var(--color-accent)",
                  }}
                />
              </div>
              <span className="num text-2xs text-muted">
                {diagnostics.llm_usage.utilization_pct.toFixed(1)}%
              </span>
            </div>
          )}
        </section>
      )}
      {!hydratedLlm && (
        <p role="status" className="text-sm text-muted">
          {llmQuery.isError ? "无法读取现有模型配置，暂不能保存。" : "正在读取现有模型配置…"}
        </p>
      )}
      <section className="panel">
        <div className="panel-head flex-wrap py-1.5">
          <div className="flex items-center gap-3">
            <span className="panel-title">模型网关</span>
            <Segmented
              size="sm"
              ariaLabel="模型网关模式"
              value={gatewayMode}
              onChange={setGatewayMode}
              options={[
                { value: "magpie", label: "Magpie 本地网关" },
                { value: "litellm_direct", label: "LiteLLM 直连" },
              ]}
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              loading={busyAction === "probe-magpie"}
              disabled={Boolean(busyAction)}
              onClick={() => void handleProbeMagpie(true)}
            >
              探测并切入 Magpie
            </Button>
            <Button
              size="sm"
              loading={busyAction === "test-llm"}
              disabled={Boolean(busyAction)}
              onClick={() => void handleTestLLM()}
            >
              测试已保存配置
            </Button>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void saveLLMConfig();
          }}
          className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-2"
        >
          <div className="space-y-3">
            {gatewayMode === "magpie" ? (
              <Field
                label="Magpie 网关地址"
                hint={
                  <>
                    已内置插件{" "}
                    <code className="num text-muted">integrations/magpie-plugin-alphapulse</code>
                    。在 Magpie 中切换模型会自动写入{" "}
                    <code className="num text-muted">
                      {llmCfg?.config_path || "~/.alphapulse/llm.json"}
                    </code>{" "}
                    并热重载。
                  </>
                }
              >
                <Input
                  mono
                  value={magpieUrl}
                  onChange={(e) => setMagpieUrl(e.target.value)}
                />
              </Field>
            ) : (
              <>
                <Field label="直连供应商 API Key（按主力模型前缀匹配，留空沿用已存密钥）">
                  <SecretInput
                    value={directKey}
                    onChange={(e) => setKeyDraft({ provider: providerPrefix, value: e.target.value })}
                    placeholder="Ollama 本地模型可留空"
                  />
                </Field>
                <Field label="自定义 API Base（可选）">
                  <Input
                    mono
                    value={directBase}
                    onChange={(e) => setBaseDraft({ provider: providerPrefix, value: e.target.value })}
                    placeholder="例如本地 Ollama：http://127.0.0.1:11434"
                  />
                </Field>
                {llmCfg && Object.keys(llmCfg.direct_providers).length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(llmCfg.direct_providers).map(([pid, info]) => (
                      <span key={pid} className="tag num">
                        {pid}: {info.has_api_key ? info.api_key_masked : "无 Key"}
                      </span>
                    ))}
                  </div>
                )}
              </>
            )}
          </div>

          <div className="space-y-3">
            {(() => {
              const useMagpieSelect =
                gatewayMode === "magpie" && magpieModels.length > 0 && !manualModelInput;
              const optionItems = magpieModels.map((m) => ({
                label: m,
                value: toMagpieModelValue(m),
              }));
              const hasDefaultInOptions = optionItems.some((o) => o.value === defaultModel);
              const hasFastInOptions =
                !fastModel || optionItems.some((o) => o.value === fastModel);
              const hasReasoningInOptions =
                !reasoningModel || optionItems.some((o) => o.value === reasoningModel);

              return (
                <>
                  <div>
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <label className="label mb-0">
                        主力模型
                        {useMagpieSelect
                          ? `（Magpie 已探测 ${magpieModels.length} 个可用模型）`
                          : "（LiteLLM 格式）"}
                      </label>
                      {gatewayMode === "magpie" && magpieModels.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setManualModelInput((v) => !v)}
                          className="text-xs text-accent hover:underline"
                        >
                          {manualModelInput ? "切回下拉选择" : "改为手动输入"}
                        </button>
                      )}
                    </div>
                    {useMagpieSelect ? (
                      <Select
                        value={defaultModel}
                        onChange={(e) => setDefaultModel(e.target.value)}
                        className="num"
                      >
                        {!hasDefaultInOptions && defaultModel && (
                          <option value={defaultModel}>{defaultModel}（当前配置）</option>
                        )}
                        {optionItems.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      <Input
                        mono
                        value={defaultModel}
                        onChange={(e) => setDefaultModel(e.target.value)}
                      />
                    )}
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <Field label="快速模型（可选）">
                      {useMagpieSelect ? (
                        <Select
                          value={fastModel}
                          onChange={(e) => setFastModel(e.target.value)}
                          className="num"
                        >
                          <option value="">（留空沿用主力模型）</option>
                          {!hasFastInOptions && fastModel && (
                            <option value={fastModel}>{fastModel}</option>
                          )}
                          {optionItems.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <Input
                          mono
                          value={fastModel}
                          onChange={(e) => setFastModel(e.target.value)}
                          placeholder="留空沿用主力"
                        />
                      )}
                    </Field>
                    <Field label="推理模型（可选）">
                      {useMagpieSelect ? (
                        <Select
                          value={reasoningModel}
                          onChange={(e) => setReasoningModel(e.target.value)}
                          className="num"
                        >
                          <option value="">（留空沿用主力模型）</option>
                          {!hasReasoningInOptions && reasoningModel && (
                            <option value={reasoningModel}>{reasoningModel}</option>
                          )}
                          {optionItems.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <Input
                          mono
                          value={reasoningModel}
                          onChange={(e) => setReasoningModel(e.target.value)}
                          placeholder="deepseek/deepseek-reasoner"
                        />
                      )}
                    </Field>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                    {gatewayMode === "magpie" ? (
                      <div className="flex items-center gap-2 text-xs text-faint">
                        <span>
                          {magpieModels.length > 0
                            ? `下拉列表已同步 Magpie /v1/models（共 ${magpieModels.length} 项）`
                            : "点击右上角「探测并切入 Magpie」自动获取可用模型下拉列表"}
                        </span>
                      </div>
                    ) : (
                      <div className="flex flex-wrap gap-1.5">
                        {presets.slice(0, 6).map((p) => (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() => setDefaultModel(p.example_models[0])}
                            className="tag transition-colors hover:border-line-hover hover:text-fg-strong"
                          >
                            {p.name.replace(/\s*\(.*\)$/, "")}
                          </button>
                        ))}
                      </div>
                    )}
                    <Button
                      type="submit"
                      variant="primary"
                      loading={busyAction === "save-llm"}
                      disabled={!hydratedLlm || Boolean(busyAction)}
                    >
                      {busyAction !== "save-llm" && <Save className="h-3 w-3" />}
                      保存配置 <Kbd className="ml-1">Ctrl+S</Kbd>
                    </Button>
                  </div>
                </>
              );
            })()}
          </div>
        </form>
      </section>
      </>
      )}

      {/* 3. 数据源路由与健康表格 */}
      {settingsTab === "data" && (
      <section className="panel">
        <div className="panel-head flex-wrap py-1.5">
          <span className="panel-title">零付费数据源路由</span>
          <div className="flex flex-wrap items-center gap-2">
            <form onSubmit={(e) => void handleSaveFuyao(e)} className="flex items-center gap-1.5">
              <SecretInput
                controlSize="sm"
                value={fuyaoKey}
                onChange={(e) => setFuyaoKey(e.target.value)}
                placeholder="fuyao.aicubes.cn 免费 API Key"
                className="w-64"
              />
              <Button
                type="submit"
                size="sm"
                variant="primary"
                loading={busyAction === "fuyao"}
                disabled={Boolean(busyAction)}
              >
                保存扶摇 Key
              </Button>
            </form>
            <Button
              size="sm"
              loading={busyAction === "sync-sec"}
              disabled={Boolean(busyAction)}
              onClick={() => void handleSyncSecurities()}
            >
              {busyAction !== "sync-sec" && <RefreshCw className="h-3 w-3" />}
              同步证券目录
            </Button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="dt">
            <thead>
              <tr>
                <th>数据源</th>
                <th>优先级</th>
                <th>状态</th>
                <th className="text-right">调用 / 成功率</th>
                <th className="text-right">均耗</th>
                <th>能力</th>
              </tr>
            </thead>
            <tbody>
              {providers.map((p) => (
                <tr key={p.provider_id}>
                  <td className="whitespace-nowrap">
                    <div className="font-medium text-fg-strong">{p.name}</div>
                    {p.health.last_error && (
                      <div className="max-w-xs truncate text-xs text-danger">
                        {p.health.last_error}
                      </div>
                    )}
                  </td>
                  <td className="num whitespace-nowrap text-muted">P{p.priority}</td>
                  <td className="whitespace-nowrap">
                    {(() => {
                      const isDegraded =
                        p.available &&
                        p.health.state === "closed" &&
                        p.health.total_calls >= 3 &&
                        p.health.success_rate < 60;
                      const dotBg = !p.available
                        ? "var(--color-disabled)"
                        : p.health.state !== "closed"
                          ? "var(--color-danger)"
                          : isDegraded
                            ? "var(--color-warn)"
                            : "var(--color-ok)";
                      const textCls = !p.available
                        ? "text-faint"
                        : p.health.state !== "closed"
                          ? "text-danger"
                          : isDegraded
                            ? "text-warn"
                            : "text-fg";
                      const statusText = !p.available
                        ? "待配置 Key"
                        : p.health.state !== "closed"
                          ? `熔断 (${p.health.state})`
                          : isDegraded
                            ? "部分降级"
                            : "正常";
                      return (
                        <span className="inline-flex items-center gap-1.5 text-sm">
                          <span className="dot" style={{ background: dotBg }} />
                          <span className={textCls}>{statusText}</span>
                          {p.health.state !== "closed" && (
                            <button
                              type="button"
                              onClick={() =>
                                api
                                  .resetProviderBreaker(p.provider_id)
                                  .then(() => {
                                    void healthQuery.refetch();
                                    toast.ok(`已重置 ${p.name} 熔断器`);
                                  })
                                  .catch((err: unknown) =>
                                    toast.error((err as Error).message || "重置失败")
                                  )
                              }
                              aria-label={`重置 ${p.name} 熔断器`}
                              className="btn btn-sm btn-ghost px-1"
                              title="重置熔断器"
                            >
                              <RotateCcw className="h-3 w-3" />
                            </button>
                          )}
                        </span>
                      );
                    })()}
                  </td>
                  <td className="num whitespace-nowrap text-right text-fg">
                    {p.health.total_calls} / {p.health.success_rate}%
                  </td>
                  <td className="num whitespace-nowrap text-right text-muted">
                    {p.health.avg_latency_ms}ms
                  </td>
                  <td>
                    <div className="flex flex-wrap gap-1">
                      {p.capabilities.map((cap) => (
                        <span key={cap} className="tag num">
                          {cap}
                        </span>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      )}

      {/* 4. 插件管理与实时运行态诊断 */}
      {settingsTab === "plugins" && (
      <>
      <Panel
        title="已注册插件"
        meta={`${plugins.length} 项 · 覆盖数据源 / 策略 / 推送 / 指标 / 工具`}
        actions={
          <div className="flex items-center gap-2">
            <span className="num panel-meta hidden truncate sm:inline">外部目录：{pluginsDir}</span>
            <Button
              size="sm"
              loading={reloadingPlugins}
              onClick={() => void handleReloadPlugins()}
              title="重新扫描 plugins/ 目录热重载外部插件，无需重启服务"
            >
              {!reloadingPlugins && <RefreshCw className="h-3 w-3" />}
              热重载插件
            </Button>
          </div>
        }
      >
        {pluginLoadErrors.length > 0 && (
          <div className="space-y-1.5 border-b border-line bg-danger/5 px-3.5 py-2.5 text-xs">
            <div className="flex items-center gap-1.5 font-medium text-danger">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              检测到 {pluginLoadErrors.length} 个外部插件加载失败（已自动隔离，不影响主服务）
            </div>
            {pluginLoadErrors.map((err, idx) => (
              <div key={`${err.category}-${err.file}-${idx}`} className="num text-2xs text-muted">
                [{err.category}] {err.file}：{err.error}
              </div>
            ))}
          </div>
        )}
        <div className="grid grid-cols-1 gap-px bg-line @[560px]/main:grid-cols-2 @[1020px]/main:grid-cols-3">
          {plugins.map((plg) => (
            <div
              key={`${plg.category}-${plg.plugin_id}`}
              className="flex items-start justify-between gap-3 bg-panel px-3.5 py-2.5"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="truncate text-sm font-medium text-fg-strong">{plg.name}</span>
                  <span className="tag num shrink-0">{plg.category}</span>
                </div>
                {plg.description && (
                  <p className="mt-1 line-clamp-2 text-2xs leading-relaxed text-muted">
                    {plg.description}
                  </p>
                )}
                <div className="mt-1 flex items-center gap-2 text-2xs text-faint">
                  <span>{plg.builtin ? "内置" : "外部插件"}</span>
                  <span>·</span>
                  <span className="num">v{plg.version}</span>
                  {plg.author && (
                    <>
                      <span>·</span>
                      <span className="truncate">{plg.author}</span>
                    </>
                  )}
                </div>
              </div>
              <Switch
                on={plg.enabled}
                onChange={() => {
                  api
                    .togglePlugin(plg.category, plg.plugin_id, !plg.enabled)
                    .then(async () => {
                      await invalidateAfterPluginChange();
                      toast.ok(`插件「${plg.name}」已${!plg.enabled ? "启用" : "停用"}并持久化`, {
                        durationMs: 1800,
                      });
                    })
                    .catch((err: unknown) =>
                      toast.error((err as Error).message || "切换插件状态失败")
                    );
                }}
                title={plg.enabled ? "停用插件" : "启用插件"}
              />
            </div>
          ))}
        </div>
      </Panel>

      {/* 运行态性能与资源诊断面板 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Activity className="h-3.5 w-3.5 text-accent" />
            系统运行状态
          </span>
        }
        meta={
          diagnostics
            ? `v${diagnostics.version} · ${diagnostics.today_cn} · ${diagnostics.is_trading_day ? "交易日" : "休市日"}`
            : "加载中..."
        }
        actions={
          <Button
            size="sm"
            onClick={() => void diagnosticsQuery.refetch()}
            loading={diagnosticsQuery.isFetching}
          >
            {!diagnosticsQuery.isFetching && <RefreshCw className="h-3 w-3" />}
            刷新诊断
          </Button>
        }
      >
        {diagnostics ? (
          <div className="space-y-3 p-3.5 text-xs">
            <div className="grid grid-cols-2 gap-2.5 md:grid-cols-4">
              <div className="rounded-[3px] border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">L1 内存缓存命中率</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.cache.hit_rate_pct.toFixed(1)}%
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  键 {diagnostics.cache.entries}/{diagnostics.cache.max_items} · 并发{" "}
                  {diagnostics.cache.inflight}
                </div>
              </div>
              <div className="rounded-[3px] border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">WebSocket 广播枢纽</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.websocket_hub.active_connections} 连接
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  合集 {diagnostics.websocket_hub.unique_subscribed_symbols} 标的 · 推送{" "}
                  {diagnostics.websocket_hub.broadcast_ticks} 帧
                </div>
              </div>
              <div className="rounded-[3px] border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">当日 LLM Token 消耗</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.llm_usage.tokens_used.toLocaleString("zh-CN")}
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  {diagnostics.llm_usage.requests} 次请求 · 占比{" "}
                  {diagnostics.llm_usage.utilization_pct.toFixed(1)}%
                </div>
              </div>
              <div className="rounded-[3px] border border-line bg-canvas px-3 py-2">
                <div className="text-2xs text-faint">DuckDB 数据湖快照</div>
                <div className="num mt-1 text-base font-semibold text-fg-strong">
                  {diagnostics.lake_stats.covered_symbols.toLocaleString("zh-CN")} 标的
                </div>
                <div className="num mt-0.5 text-2xs text-muted">
                  日线 {diagnostics.lake_stats.daily_bar_rows.toLocaleString("zh-CN")} 行
                </div>
              </div>
            </div>

            {diagnostics.scheduler_jobs.length > 0 && (
              <div>
                <div className="mb-1.5 text-2xs font-medium text-muted">
                  后台定时调度器 ({diagnostics.scheduler_running ? "运行中" : "未启动"} ·{" "}
                  {diagnostics.scheduler_jobs.length} 项作业)
                </div>
                <div className="overflow-x-auto">
                  <table className="dt w-full text-2xs">
                    <thead>
                      <tr>
                        <th>作业 ID</th>
                        <th>触发器</th>
                        <th className="text-right">下次触发时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {diagnostics.scheduler_jobs.map((job) => (
                        <tr key={job.id}>
                          <td className="num font-medium text-fg-strong">{job.id}</td>
                          <td className="num text-muted">{job.trigger}</td>
                          <td className="num text-right text-faint">
                            {job.next_run_time || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="p-4 text-xs text-faint">正在采集引擎缓存、WS 枢纽与调度器指标…</div>
        )}
      </Panel>
      </>
      )}

      {/* 5. V4 本地 DuckDB 数据湖 12 表健康体检与一键补齐 */}
      {settingsTab === "data" && (
      <>
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Database className="h-3.5 w-3.5 text-accent" />
            本地 DuckDB 数据湖健康体检与一键补齐
          </span>
        }
        meta={
          lakeHealth
            ? `成熟日线池(≥120日) ${lakeHealth.mature_symbols_120d} / ${lakeHealth.total_symbols} 只 (${lakeHealth.mature_ratio_pct.toFixed(1)}%)`
            : "检查中..."
        }
        actions={
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              loading={busyAction === "lake-eod"}
              onClick={() => void handleLakeAction("eod")}
            >
              全市场 EOD 落湖
            </Button>
            <Button
              size="sm"
              loading={busyAction === "lake-hydrate"}
              onClick={() => void handleLakeAction("hydrate")}
            >
              日线水合补齐(+80只)
            </Button>
            <Button
              size="sm"
              loading={busyAction === "lake-options"}
              onClick={() => void handleLakeAction("options")}
            >
              期权/中金所回补15日
            </Button>
          </div>
        }
      >
        {lakeHealth ? (
          <div className="space-y-3 p-3.5 text-xs">
            <div className="space-y-1">
              <div className="flex items-center justify-between text-2xs text-muted">
                <span>120 日成熟历史日线覆盖度（支撑选股回测与组合实验）</span>
                <span className="num font-semibold text-fg-strong">
                  {lakeHealth.mature_symbols_120d} / {lakeHealth.total_symbols} ({lakeHealth.mature_ratio_pct.toFixed(1)}%)
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-canvas">
                <div
                  className="h-full rounded-full bg-accent transition-all"
                  style={{ width: `${Math.max(2, Math.min(100, lakeHealth.mature_ratio_pct))}%` }}
                />
              </div>
            </div>

            {lakeHealth.gaps.length > 0 && (
              <div className="space-y-1">
                {lakeHealth.gaps.map((g, i) => (
                  <div
                    key={i}
                    className="flex items-center gap-1.5 rounded-[3px] border border-warn/40 bg-warn/10 px-2.5 py-1 text-2xs text-fg"
                  >
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" />
                    <span>{g}</span>
                  </div>
                ))}
              </div>
            )}

            <div className="overflow-x-auto">
              <table className="dt w-full text-2xs">
                <thead>
                  <tr>
                    <th>数据表</th>
                    <th>说明</th>
                    <th className="text-right">记录行数</th>
                    <th className="text-right">标的数量</th>
                    <th className="text-right">覆盖周期</th>
                    <th className="text-right">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {lakeHealth.tables.map((tb) => (
                    <tr key={tb.table}>
                      <td className="num font-medium text-fg-strong">{tb.table}</td>
                      <td className="text-muted">{tb.label}</td>
                      <td className="num text-right">{tb.row_count.toLocaleString("zh-CN")}</td>
                      <td className="num text-right">{tb.entity_count.toLocaleString("zh-CN")}</td>
                      <td className="num text-right text-faint">
                        {tb.earliest_date && tb.latest_date
                          ? `${tb.earliest_date} ~ ${tb.latest_date}`
                          : "—"}
                      </td>
                      <td className="text-right">
                        <span
                          className={
                            tb.status === "healthy" ? "font-medium text-ok" : "text-warn"
                          }
                        >
                          {tb.status === "healthy" ? "正常" : "待同步"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : (
          <div className="p-4 text-xs text-faint">正在扫描 DuckDB 数据湖 12 张核心表...</div>
        )}
      </Panel>

      {/* 本地隐私数据端到端加密备份与一键还原 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Lock className="h-3.5 w-3.5 text-accent" />
            本地隐私数据加密备份与还原（PBKDF2 + AES-256-GCM）
          </span>
        }
        meta="涵盖自选股、模拟持仓、买卖流水、交易错题本、复盘手记、自定义策略与预警规则（绝不导出任何 API Key 密钥）"
      >
        <div className="grid grid-cols-1 gap-4 p-3.5 text-xs md:grid-cols-2">
          <div className="space-y-2.5 rounded-[3px] border border-line bg-canvas p-3">
            <div className="font-medium text-fg-strong">导出加密备份包 (.apbak)</div>
            <p className="text-2xs leading-relaxed text-muted">
              设置不少于 6 位的加密口令，系统将在本地完成 AES-256-GCM 认证加密并下载 `.apbak` 文件，适合跨电脑迁移或云盘防泄露存档。
            </p>
            <div className="flex items-center gap-2">
              <SecretInput
                value={backupPass}
                onChange={(e) => setBackupPass(e.target.value)}
                placeholder="设置加密备份口令（至少 6 位）"
                className="flex-1"
              />
              <Button
                size="sm"
                variant="primary"
                loading={busyAction === "backup-export"}
                onClick={async () => {
                  if (backupPass.trim().length < 6) {
                    toast.error("请输入至少 6 位加密口令");
                    return;
                  }
                  setBusyAction("backup-export");
                  try {
                    const res = await api.exportEncryptedBackup(backupPass);
                    downloadTextFile(res.content, res.filename, "application/json;charset=utf-8");
                    const total = Object.values(res.counts).reduce((a, b) => a + b, 0);
                    toast.ok(`已导出加密备份 ${res.filename}（共 ${total} 条私有记录）`);
                    setBackupPass("");
                  } catch (err) {
                    toast.error((err as Error).message || "导出加密备份失败");
                  } finally {
                    setBusyAction("");
                  }
                }}
              >
                <Download className="h-3.5 w-3.5" />
                加密导出
              </Button>
            </div>
          </div>

          <div className="space-y-2.5 rounded-[3px] border border-line bg-canvas p-3">
            <div className="font-medium text-fg-strong">从 .apbak 文件解密还原</div>
            <p className="text-2xs leading-relaxed text-muted">
              选择此前导出的 `.apbak` 文件并输入对应口令，支持「幂等合并（推荐，不覆盖现有记录）」或「清空覆盖还原」。
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <SecretInput
                value={restorePass}
                onChange={(e) => setRestorePass(e.target.value)}
                placeholder="输入解密口令"
                className="min-w-[140px] flex-1"
              />
              <Select
                controlSize="sm"
                value={restoreMode}
                onChange={(e) => setRestoreMode(e.target.value as "merge" | "replace")}
              >
                <option value="merge">幂等合并（推荐）</option>
                <option value="replace">覆盖重建</option>
              </Select>
              <input
                ref={backupFileRef}
                type="file"
                accept=".apbak,.json"
                className="hidden"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (!file) return;
                  if (restorePass.trim().length < 6) {
                    toast.error("请先输入至少 6 位解密口令再选择备份文件");
                    return;
                  }
                  setBusyAction("backup-restore");
                  try {
                    const text = await file.text();
                    const res = await api.restoreEncryptedBackup({
                      raw_text: text,
                      passphrase: restorePass,
                      mode: restoreMode,
                    });
                    toast.ok(`加密备份还原成功（${res.mode} 模式，新增恢复 ${res.total_records_added} 条记录）`);
                    setRestorePass("");
                    void queryClient.invalidateQueries();
                  } catch (err) {
                    toast.error((err as Error).message || "解密或还原失败");
                  } finally {
                    setBusyAction("");
                  }
                }}
              />
              <Button
                size="sm"
                variant="primary"
                loading={busyAction === "backup-restore"}
                onClick={() => {
                  if (restorePass.trim().length < 6) {
                    toast.error("请先输入至少 6 位解密口令");
                    return;
                  }
                  backupFileRef.current?.click();
                }}
              >
                <Upload className="h-3.5 w-3.5" />
                选择 .apbak 还原
              </Button>
            </div>
          </div>
        </div>
      </Panel>
      </>
      )}
    </div>
  );
}
