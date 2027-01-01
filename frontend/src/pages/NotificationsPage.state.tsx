import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type SecuritySearchResolution } from "../components/ui/primitives";
import { api } from "../lib/api";
import { toast } from "../stores/toast";
import type { NotifierConfigFieldSchema, NotifyChannelItem } from "../types/market";

const COMPOSITE_METRICS: Array<{ value: string; label: string; unit: string; defaultVal: string }> = [
  { value: "dist_vwap_ge", label: "站上分时均价 ≥", unit: "%", defaultVal: "0" },
  { value: "dist_vwap_le", label: "跌破分时均价 ≤", unit: "%", defaultVal: "-0.5" },
  { value: "ret_3m_ge", label: "3分钟涨速 ≥", unit: "%", defaultVal: "2.0" },
  { value: "vol_ratio_ge", label: "盘中量比 ≥", unit: "x", defaultVal: "2.0" },
  { value: "pct_ge", label: "当日涨幅 ≥", unit: "%", defaultVal: "3.0" },
  { value: "pct_le", label: "当日涨幅 ≤", unit: "%", defaultVal: "-3.0" },
  { value: "price_ge", label: "现价突破 ≥", unit: "元", defaultVal: "10.0" },
  { value: "price_le", label: "现价跌破 ≤", unit: "元", defaultVal: "10.0" },
  { value: "amount_yi_ge", label: "成交额 ≥", unit: "亿", defaultVal: "3.0" },
];

const COMPOSITE_PRESETS: Array<{
  name: string;
  conditions: Array<{ metric: string; value: string }>;
}> = [
  {
    name: "突破均价+加速放量",
    conditions: [
      { metric: "dist_vwap_ge", value: "0" },
      { metric: "ret_3m_ge", value: "2.0" },
      { metric: "vol_ratio_ge", value: "2.0" },
    ],
  },
  {
    name: "冲板共振(涨幅≥6%+放量)",
    conditions: [
      { metric: "pct_ge", value: "6.0" },
      { metric: "dist_vwap_ge", value: "1.0" },
      { metric: "amount_yi_ge", value: "3.0" },
    ],
  },
  {
    name: "破均线走弱风控",
    conditions: [
      { metric: "dist_vwap_le", value: "-1.0" },
      { metric: "pct_le", value: "-2.5" },
    ],
  },
];

const PLACEHOLDER_BY_TYPE: Record<string, string> = {
  feishu: "例如：飞书盘中预警群",
  wechat: "例如：企业微信 / 个人微信推送",
  dingtalk: "例如：钉钉交易提醒群",
  email: "例如：盘后复盘邮箱归档",
  telegram: "例如：Telegram 个人交易信号Bot",
  discord: "例如：Discord 投研频道提醒",
  bark: "例如：iPhone Bark 极速弹窗",
};

const RULE_TYPE_LABELS: Record<string, string> = {
  holding_below_vwap: "持仓跌破分时均线",
  holding_stop_or_atr: "持仓触及止损 / ATR",
  holding_target_hit: "持仓触达止盈目标位",
  limit_up_seal_decay: "涨停封单骤降",
  limit_up_broken: "涨停瞬间炸板开板 (10s)",
  limit_up_reseal: "炸板强势回封涨停 (10s)",
  intraday_surge_or_dive: "3m 火箭发射/急速跳水 (10s)",
  limit_down_or_open: "跌停核按钮 / 跌停撬板 (10s)",
  market_systemic_risk: "大盘系统性风险",
  breakout_20d: "放量突破 20 日新高",
  supertrend_break: "跌破 SuperTrend 趋势线",
  margin_surge: "两融净买骤增",
  option_pcr_extreme: "期权 PCR 极端值",
  qvix_spike: "QVIX 波动率飙升",
  cffex_short_surge: "期指机构净空暴增",
  // 全球宏观黑天鹅预警（9 项）
  macro_hy_oas_surge: "美高收益债利差飙升 (HY OAS)",
  macro_sahm_recession: "美国萨姆规则衰退预警",
  macro_real_yield_shock: "美债 10Y 实际利率冲击 (TIPS)",
  macro_liquidity_drain: "美元净流动性骤降 / 联储急救",
  macro_vix_stress: "全球恐慌指数 VIX 突破警戒",
  macro_cnh_stress: "离岸人民币 USD/CNH 单日急贬",
  macro_yen_carry_unwind: "日元套息交易平仓冲击",
  macro_fedwatch_repricing: "FedWatch 利率路径鹰鸽突变",
  macro_open_rai_extreme: "Open-RAI 风险偏好触及极值",
  // 跨模块六层资金共振与事件护栏（3 项）
  cross_bottom_institutional_resonance: "跨层底部机构托底共振",
  cross_top_distribution_divergence: "跨层高位资金派发背离",
  cross_event_risk_guard: "72h 高危事件窗口护栏",
};

/** 检查 Schema 字段的条件显隐规则（when: { field: value | value[] }） */
function isSchemaFieldVisible(
  field: NotifierConfigFieldSchema,
  values: Record<string, string>
): boolean {
  if (!field.when) return true;
  return Object.entries(field.when).every(([depKey, expected]) => {
    const cur = values[depKey] ?? "";
    return Array.isArray(expected) ? expected.includes(cur) : cur === expected;
  });
}

function buildDefaultConfigValues(schema: NotifierConfigFieldSchema[]): Record<string, string> {
  const init: Record<string, string> = {};
  for (const field of schema) {
    if (field.default !== undefined && field.default !== null) {
      init[field.key] = String(field.default);
    } else if (field.type === "select" && field.options && field.options.length > 0) {
      init[field.key] = field.options[0].value;
    } else {
      init[field.key] = "";
    }
  }
  return init;
}

export { COMPOSITE_METRICS, COMPOSITE_PRESETS, PLACEHOLDER_BY_TYPE, RULE_TYPE_LABELS, isSchemaFieldVisible, buildDefaultConfigValues };

export function useNotificationsPageState() {
  const queryClient = useQueryClient();

  const [triggeringJob, setTriggeringJob] = useState<string>("");
  const [testingId, setTestingId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);

  const [name, setName] = useState("");
  const [channelType, setChannelType] = useState("feishu");
  const [configValues, setConfigValues] = useState<Record<string, string>>({});
  const [topics, setTopics] = useState("*");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const typesQuery = useQuery({
    queryKey: ["notify-types"],
    queryFn: ({ signal }) => api.getNotifyTypes({ signal }),
    staleTime: 300_000,
  });

  const channelsQuery = useQuery({
    queryKey: ["notify-channels"],
    queryFn: ({ signal }) => api.getNotifyChannels({ signal }),
  });

  const logsQuery = useQuery({
    queryKey: ["notify-logs"],
    queryFn: ({ signal }) => api.getNotifyLogs(30, { signal }),
  });

  const autoQuery = useQuery({
    queryKey: ["notify-automation"],
    queryFn: ({ signal }) => api.getAutomationStatus({ signal }),
  });

  const rulesQuery = useQuery({
    queryKey: ["notify-alert-rules"],
    queryFn: ({ signal }) => api.listAlertRules({ signal }),
  });

  const [showBriefPreview, setShowBriefPreview] = useState(false);
  const [editingRuleId, setEditingRuleId] = useState<number | null>(null);
  const [editRuleThr, setEditRuleThr] = useState("");
  const [editRuleCd, setEditRuleCd] = useState("");
  const [newRuleType, setNewRuleType] = useState("limit_up_seal_decay");
  const [newRuleSym, setNewRuleSym] = useState("");
  const [newRuleSymRes, setNewRuleSymRes] = useState<SecuritySearchResolution | null>(null);
  const [newRuleThr, setNewRuleThr] = useState("-40");
  const [newRuleCd, setNewRuleCd] = useState("15");
  const [newRuleNote, setNewRuleNote] = useState("");
  const [ruleScopeFilter, setRuleScopeFilter] = useState<"all" | "global" | "custom">("all");
  const [foldRepeatLogs, setFoldRepeatLogs] = useState(true);
  const [cleaningStaleRules, setCleaningStaleRules] = useState(false);
  const [compOpen, setCompOpen] = useState(false);
  const [compSymbol, setCompSymbol] = useState("*");
  const [compSymRes, setCompSymRes] = useState<SecuritySearchResolution | null>(null);
  const [compLabel, setCompLabel] = useState("突破均价+加速放量");
  const [compCd, setCompCd] = useState("15");
  const [compConds, setCompConds] = useState<Array<{ metric: string; value: string }>>([
    { metric: "dist_vwap_ge", value: "0" },
    { metric: "ret_3m_ge", value: "2.0" },
    { metric: "vol_ratio_ge", value: "2.0" },
  ]);
  const [savingComp, setSavingComp] = useState(false);

  const watchQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    staleTime: 60_000,
  });
  const pfQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    staleTime: 60_000,
  });
  const briefQuery = useQuery({
    queryKey: ["notify-personal-brief"],
    queryFn: ({ signal }) => api.previewPersonalBrief({ signal }),
    enabled: showBriefPreview,
    staleTime: 30_000,
  });

  const types = typesQuery.data?.items || [];
  const channels = channelsQuery.data?.items || [];
  const logs = logsQuery.data?.items || [];
  const automation = autoQuery.data ?? null;
  const alertRules = rulesQuery.data?.items || [];

  // 同日同类刷屏预警折叠聚合（例如盘中 IM 贴水或单票连续跌停每 15 分钟重复触发）
  const displayedLogs = useMemo(() => {
    if (!foldRepeatLogs) {
      return logs.map((log) => ({ log, repeatCount: 1, items: [log] }));
    }
    const grouped: Array<{ log: (typeof logs)[number]; repeatCount: number; items: Array<(typeof logs)[number]> }> = [];
    const indexByKey = new Map<string, number>();
    const normalizeKey = (log: (typeof logs)[number]) => {
      const day = String(log.created_at || "").slice(0, 10);
      const cleanTitle = (log.title || "")
        .replace(/[+-]?\d+(?:\.\d+)?%?/g, "#")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 26);
      return `${day}|${log.channel_type}|${log.topic || ""}|${cleanTitle}`;
    };
    for (const log of logs) {
      const k = normalizeKey(log);
      const hit = indexByKey.get(k);
      if (hit !== undefined) {
        grouped[hit].repeatCount += 1;
        grouped[hit].items.push(log);
      } else {
        indexByKey.set(k, grouped.length);
        grouped.push({ log, repeatCount: 1, items: [log] });
      }
    }
    return grouped;
  }, [logs, foldRepeatLogs]);

  const staleCustomRules = useMemo(() => {
    const activeSyms = new Set<string>();
    for (const w of watchQuery.data?.items || []) activeSyms.add(w.symbol.toUpperCase());
    for (const p of pfQuery.data?.positions || []) activeSyms.add(p.symbol.toUpperCase());
    if (activeSyms.size === 0) return [];
    return alertRules.filter(
      (r) =>
        r.symbol !== "*" &&
        r.symbol !== "MARKET" &&
        r.symbol !== "GLOBAL" &&
        !activeSyms.has(r.symbol.toUpperCase())
    );
  }, [alertRules, watchQuery.data?.items, pfQuery.data?.positions]);

  const handleCleanStaleRules = async () => {
    if (staleCustomRules.length === 0) return;
    setCleaningStaleRules(true);
    let removed = 0;
    try {
      for (const r of staleCustomRules) {
        await api.deleteAlertRule(r.id);
        removed += 1;
      }
      await rulesQuery.refetch();
      toast.ok(`已清理 ${removed} 条已移出自选/已清仓的失效单票预警规则`);
    } catch (err) {
      toast.error((err as Error).message || "清理失效规则失败");
    } finally {
      setCleaningStaleRules(false);
    }
  };
  const globalRulesCount = alertRules.filter(
    (r) => r.symbol === "*" || r.symbol === "MARKET" || r.symbol === "GLOBAL"
  ).length;
  const customRulesCount = alertRules.length - globalRulesCount;
  const filteredAlertRules = alertRules.filter((r) => {
    const isGlobal = r.symbol === "*" || r.symbol === "MARKET" || r.symbol === "GLOBAL";
    if (ruleScopeFilter === "global") return isGlobal;
    if (ruleScopeFilter === "custom") return !isGlobal;
    return true;
  });

  const activeTypeMeta = useMemo(
    () => types.find((t) => t.channel_type === channelType) || types[0] || null,
    [types, channelType]
  );
  const activeSchema = useMemo<NotifierConfigFieldSchema[]>(
    () => activeTypeMeta?.config_schema || [],
    [activeTypeMeta]
  );

  // 渠道类型切换或首次拿到后端 Schema 时，自动初始化各字段默认值（零硬编码兼容第三方推送插件）
  useEffect(() => {
    if (!activeTypeMeta) return;
    if (activeTypeMeta.channel_type !== channelType && types.length > 0) {
      setChannelType(activeTypeMeta.channel_type);
      return;
    }
    setConfigValues(buildDefaultConfigValues(activeTypeMeta.config_schema || []));
    setFieldErrors({});
  }, [activeTypeMeta, channelType, types.length]);

  const refreshNotifyData = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["notify-channels"] }),
      queryClient.invalidateQueries({ queryKey: ["notify-logs"] }),
      queryClient.invalidateQueries({ queryKey: ["notify-automation"] }),
      queryClient.invalidateQueries({ queryKey: ["notify-alert-rules"] }),
    ]);
  };

  const handleToggleAutomation = async (
    key:
      | "auction_brief_enabled"
      | "personal_brief_enabled"
      | "intraday_alert_enabled"
      | "daily_review_enabled"
      | "macro_black_swan_enabled",
    nextVal: boolean
  ) => {
    try {
      await api.updateAutomationConfig({ [key]: nextVal });
      await autoQuery.refetch();
      toast.ok(nextVal ? "定时调度已启用" : "定时调度已暂停", { durationMs: 1800 });
    } catch (err) {
      toast.error((err as Error).message || "更新调度状态失败");
    }
  };

  const handleTriggerJob = async (
    job:
      | "auction_brief"
      | "personal_brief"
      | "intraday_alerts"
      | "daily_review"
      | "global_macro_black_swan",
    label: string
  ) => {
    setTriggeringJob(job);
    try {
      await api.triggerAutomationJob(job);
      await refreshNotifyData();
      toast.ok(`「${label}」演练已执行完成，结果已写入推送记录`);
    } catch (err) {
      toast.error((err as Error).message || "触发演练失败");
    } finally {
      setTriggeringJob("");
    }
  };

  const handleToggleRule = async (rule: {
    rule_type: string;
    symbol: string;
    threshold: number;
    enabled: boolean;
    cooldown_minutes: number;
    note: string;
  }) => {
    try {
      await api.upsertAlertRule({
        ...rule,
        enabled: !rule.enabled,
      });
      await rulesQuery.refetch();
      const label = RULE_TYPE_LABELS[rule.rule_type] || rule.rule_type;
      toast.ok(`规则「${label}」已${!rule.enabled ? "启用" : "停用"}`, {
        durationMs: 1800,
      });
    } catch (err) {
      toast.error((err as Error).message || "更新预警规则失败");
    }
  };

  const validateChannelForm = (): Record<string, string> => {
    const errs: Record<string, string> = {};
    if (!name.trim()) errs.name = "请输入渠道别名";

    for (const field of activeSchema) {
      if (!isSchemaFieldVisible(field, configValues)) continue;
      const raw = (configValues[field.key] ?? "").trim();
      if (field.required && !raw) {
        errs[field.key] = `请填写${field.label}`;
        continue;
      }
      if (raw && field.type === "url" && !/^https?:\/\//i.test(raw)) {
        errs[field.key] = `${field.label}须以 https:// 或 http:// 开头`;
      }
      if (raw && field.type === "number" && !Number.isFinite(Number(raw))) {
        errs[field.key] = `${field.label}须为有效数字`;
      }
    }
    return errs;
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const errs = validateChannelForm();
    setFieldErrors(errs);
    if (Object.keys(errs).length > 0) return;

    const config: Record<string, unknown> = {};
    for (const field of activeSchema) {
      if (!isSchemaFieldVisible(field, configValues)) continue;
      const raw = (configValues[field.key] ?? "").trim();
      if (!raw && !field.required && field.default === undefined) continue;
      if (field.type === "number") {
        config[field.key] = Number(raw || field.default || 0);
      } else {
        config[field.key] = raw;
      }
    }
    if (channelType === "email") {
      config.use_ssl = Number(config.smtp_port || 465) === 465;
    }

    setCreating(true);
    try {
      await api.createNotifyChannel({
        name: name.trim(),
        channel_type: channelType,
        enabled: true,
        config,
        topics: topics
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        min_priority: "P2",
      });
      setName("");
      setConfigValues(buildDefaultConfigValues(activeSchema));
      setFieldErrors({});
      await refreshNotifyData();
      toast.ok("推送渠道已保存，敏感凭据已本地加密落库");
    } catch (err) {
      toast.error((err as Error).message || "新增推送渠道失败");
    } finally {
      setCreating(false);
    }
  };

  const handleTest = async (ch: NotifyChannelItem) => {
    setTestingId(ch.id);
    try {
      const res = await api.testNotifyChannel(ch.id);
      await logsQuery.refetch();
      if (res.status === "success") {
        toast.ok(`「${ch.name}」测试消息发送成功`);
      } else {
        toast.error(`「${ch.name}」测试发送失败`, { detail: res.error });
      }
    } catch (err) {
      await logsQuery.refetch();
      toast.error(`「${ch.name}」测试发送异常`, { detail: (err as Error).message });
    } finally {
      setTestingId(null);
    }
  };

  const handleDelete = async (ch: NotifyChannelItem) => {
    try {
      await api.deleteNotifyChannel(ch.id);
      await refreshNotifyData();
      toast.ok(`已删除渠道「${ch.name}」`);
    } catch (err) {
      toast.error((err as Error).message || "删除渠道失败");
    }
  };

  const handleToggleEnabled = async (ch: NotifyChannelItem) => {
    try {
      await api.updateNotifyChannel(ch.id, {
        name: ch.name,
        channel_type: ch.channel_type,
        enabled: !ch.enabled,
        config: {},
        topics: ch.topics,
        min_priority: ch.min_priority,
      });
      await channelsQuery.refetch();
      toast.ok(`渠道「${ch.name}」已${!ch.enabled ? "启用" : "暂停"}`, { durationMs: 1800 });
    } catch (err) {
      toast.error((err as Error).message || "更新渠道状态失败");
    }
  };
  return { triggeringJob, testingId, creating, name, setName, channelType, setChannelType, configValues,
    setConfigValues, topics, setTopics, fieldErrors, setFieldErrors, rulesQuery, showBriefPreview,
    setShowBriefPreview, editingRuleId, setEditingRuleId, editRuleThr, setEditRuleThr,
    editRuleCd, setEditRuleCd, newRuleType, setNewRuleType, newRuleSym, setNewRuleSym,
    newRuleSymRes, setNewRuleSymRes, newRuleThr, setNewRuleThr, newRuleCd, setNewRuleCd,
    newRuleNote, setNewRuleNote, ruleScopeFilter, setRuleScopeFilter, foldRepeatLogs, setFoldRepeatLogs,
    cleaningStaleRules, compOpen, setCompOpen, compSymbol, setCompSymbol, compSymRes, setCompSymRes,
    compLabel, setCompLabel, compCd, setCompCd, compConds, setCompConds, savingComp, setSavingComp,
    briefQuery, types, channels, logs, automation, alertRules, displayedLogs, staleCustomRules,
    handleCleanStaleRules, globalRulesCount, customRulesCount, filteredAlertRules, activeTypeMeta,
    activeSchema, handleToggleAutomation, handleTriggerJob, handleToggleRule, handleCreate,
    handleTest, handleDelete, handleToggleEnabled,
  } as const;
}
