import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { THEME_CATALOG, useSettings } from "../stores/settings";
import { toast } from "../stores/toast";
import type { ProviderHealthItem } from "../types/market";

const CAPABILITY_LABELS: Record<string, string> = {
  spot_quote: "实时快照",
  daily_bar: "日K",
  index_daily_bar: "指数日K",
  period_bar: "周期K",
  security_list: "证券目录",
  auction: "竞价",
  anomaly: "异动",
  limit_up_pool: "涨跌停池",
  capital_flow: "主力资金",
  dragon_tiger: "龙虎榜",
  etf_share: "ETF份额",
  top10_holders: "持仓股东",
  news: "快讯公告",
};

function getProviderPrefix(model: string): string {
  return model.includes("/") ? model.split("/")[0].trim() || "openai" : "openai";
}

export { CAPABILITY_LABELS, getProviderPrefix };

export function useSettingsPageState() {
  const queryClient = useQueryClient();
  const location = useLocation();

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
  const showBottomTape = useSettings((s) => s.showBottomTape);
  const setShowBottomTape = useSettings((s) => s.setShowBottomTape);
  const autoRefresh = useSettings((s) => s.autoRefresh);
  const setAutoRefresh = useSettings((s) => s.setAutoRefresh);
  const tickFlash = useSettings((s) => s.tickFlash);
  const setTickFlash = useSettings((s) => s.setTickFlash);
  const refreshOverrides = useSettings((s) => s.refreshOverrides);
  const setRefreshOverride = useSettings((s) => s.setRefreshOverride);

  // 各数据源 API Key 草稿按 provider_id 隔离，避免多源配置时互相覆盖
  const [providerKeyDrafts, setProviderKeyDrafts] = useState<Record<string, string>>({});
  const [editingKeyProviderId, setEditingKeyProviderId] = useState<string | null>(null);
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

  // 通过顶栏更新胶囊或托盘「检查程序更新」跳转至 #desktop-update 时，自动切回首分组并滚动定位
  useEffect(() => {
    if (location.hash !== "#desktop-update") return;
    setSettingsTab("appearance");
    const raf = window.requestAnimationFrame(() => {
      document.getElementById("desktop-update")?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    return () => window.cancelAnimationFrame(raf);
  }, [location.hash, location.key]);
  const [backupPass, setBackupPass] = useState("");
  const [restorePass, setRestorePass] = useState("");
  const [restoreMode, setRestoreMode] = useState<"merge" | "replace">("merge");
  const backupFileRef = useRef<HTMLInputElement | null>(null);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: ({ signal }) => api.getSystemHealth({ signal }),
  });

  const providersQuery = useQuery({
    queryKey: ["system-providers"],
    queryFn: ({ signal }) => api.getProviders({ signal }),
    enabled: settingsTab === "data",
    retry: false,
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
        const res = await api.triggerLakeHydrate(80);
        const count = Number(res.result?.hydrated_count ?? 0);
        const ratio = res.health?.mature_ratio_pct;
        if (count > 0) {
          toast.ok(
            `历史日K补齐完成：本批新增补齐 ${count} 只股票${
              ratio != null ? `（完整覆盖度 ${ratio.toFixed(1)}%）` : ""
            }`
          );
        } else {
          toast.info(
            `本批暂无更多待补齐股票${
              ratio != null ? `（当前完整日K覆盖度已达 ${ratio.toFixed(1)}%，剩余多为次新股）` : ""
            }`
          );
        }
      } else if (kind === "eod") {
        const { result } = await api.triggerLakeSyncEod();
        const summary = [
          `${result.trade_date} 新增 ${result.persisted_bars} 条日线，更新 ${result.persisted_valuations} 条估值快照`,
          result.existing_bars && `已有 ${result.existing_bars} 条日线`,
          result.corrected_turnovers && `其中校准 ${result.corrected_turnovers} 条量额`,
          result.rebased_count && `完成分红复权核验 ${result.rebased_count} 只`,
          result.no_trade_count && `无成交 ${result.no_trade_count} 只`,
          result.invalid_bar_count && `行情无效 ${result.invalid_bar_count} 只`,
          result.reference_mismatch_count && `昨收基准待核验 ${result.reference_mismatch_count} 只`,
        ].filter(Boolean).join("，");
        if (result.reference_mismatch_count || result.invalid_bar_count) toast.info(summary);
        else toast.ok(summary);
      } else {
        const res = await api.syncOptionsData(15);
        toast.ok(
          `近15日期权/期指补齐完成：期权 ${res.option_stats_rows} 条 · 中金所 ${res.cffex_position_rows} 条`
        );
      }
      await Promise.all([lakeHealthQuery.refetch(), healthQuery.refetch()]);
    } catch (err) {
      toast.error((err as Error).message || "本地行情库补齐任务失败");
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

  const setProviderKeyDraft = useCallback((providerId: string, value: string) => {
    setProviderKeyDrafts((prev) => ({ ...prev, [providerId]: value }));
  }, []);

  const toggleProviderKeyEditor = useCallback((providerId: string) => {
    setEditingKeyProviderId((prev) => (prev === providerId ? null : providerId));
  }, []);

  const closeProviderKeyEditor = useCallback(() => {
    setEditingKeyProviderId(null);
  }, []);

  const handleSaveProviderKey = async (provider: ProviderHealthItem, e: React.FormEvent) => {
    e.preventDefault();
    const rawKey = (providerKeyDrafts[provider.provider_id] || "").trim();
    if (!rawKey) {
      toast.error(`请输入 ${provider.name} API Key`);
      return;
    }
    setBusyAction(`provider-key:${provider.provider_id}`);
    try {
      const res = await api.updateProviderConfig(provider.provider_id, {
        enabled: true,
        priority: provider.priority,
        api_key: rawKey,
      });
      if (res.providers) {
        queryClient.setQueryData(["system-providers"], { items: res.providers });
      }
      setProviderKeyDrafts((prev) => {
        const next = { ...prev };
        delete next[provider.provider_id];
        return next;
      });
      setEditingKeyProviderId(null);
      await Promise.all([
        healthQuery.refetch(),
        queryClient.invalidateQueries({ queryKey: ["mcp-status"] }),
      ]);
      toast.ok(`${provider.name} API Key 已加密保存并热生效`);
    } catch (err) {
      toast.error((err as Error).message || `保存 ${provider.name} API Key 失败`);
    } finally {
      setBusyAction("");
    }
  };

  const handleClearProviderKey = async (provider: ProviderHealthItem) => {
    setBusyAction(`provider-key:${provider.provider_id}`);
    try {
      const res = await api.updateProviderConfig(provider.provider_id, {
        enabled: provider.enabled,
        priority: provider.priority,
        api_key: "",
      });
      if (res.providers) {
        queryClient.setQueryData(["system-providers"], { items: res.providers });
      }
      setProviderKeyDrafts((prev) => {
        const next = { ...prev };
        delete next[provider.provider_id];
        return next;
      });
      setEditingKeyProviderId(null);
      await Promise.all([
        healthQuery.refetch(),
        queryClient.invalidateQueries({ queryKey: ["mcp-status"] }),
      ]);
      toast.ok(`已清除 ${provider.name} API Key`);
    } catch (err) {
      toast.error((err as Error).message || `清除 ${provider.name} API Key 失败`);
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
      void providersQuery.refetch();
    } catch (err) {
      toast.error((err as Error).message || "同步证券目录失败");
    } finally {
      setBusyAction("");
    }
  };

  const providers = providersQuery.data?.items || healthQuery.data?.providers || [];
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
  return { queryClient, theme, setTheme, quoteColorMode, setQuoteColorMode, customQuoteColors, setCustomQuoteColors,
    resetCustomQuoteColors, hexDrafts, setHexDrafts, activeThemeMeta, density, setDensity,
    showBottomTape, setShowBottomTape, autoRefresh, setAutoRefresh, tickFlash, setTickFlash, refreshOverrides, setRefreshOverride,
    providerKeyDrafts, setProviderKeyDraft, editingKeyProviderId, toggleProviderKeyEditor, closeProviderKeyEditor,
    providersQuery, gatewayMode, setGatewayMode,
    magpieUrl, setMagpieUrl, defaultModel, setDefaultModel, fastModel, setFastModel, reasoningModel,
    setReasoningModel, setKeyDraft, setBaseDraft, magpieModels, manualModelInput, setManualModelInput,
    hydratedLlm, busyAction, setBusyAction, settingsTab, setSettingsTab, backupPass, setBackupPass,
    restorePass, setRestorePass, restoreMode, setRestoreMode, backupFileRef, healthQuery,
    llmQuery, diagnosticsQuery, lakeHealth, diagnostics, handleLakeAction, toMagpieModelValue,
    providerPrefix, directKey, directBase, saveLLMConfig, handleSaveProviderKey, handleClearProviderKey, handleProbeMagpie,
    handleTestLLM, handleSyncSecurities, providers, llmCfg, presets, reloadingPlugins,
    plugins, pluginLoadErrors, pluginsDir, invalidateAfterPluginChange, handleReloadPlugins,
    overrideCount,
  } as const;
}
