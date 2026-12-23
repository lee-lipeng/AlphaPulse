/**
 * 推送通道配置与日志页（NotificationsPage · v2.0）：
 * - Webhook / 加签密钥 / Token / SMTP 授权码全面接入 SecretInput 默认掩码与一键显隐；
 * - 表单字段级校验（Field + aria-invalid），删除渠道接入 ConfirmPopover 二次确认；
 * - 通道测试按钮支持独立 loading 状态并输出全局 Toast；推送日志错误色切换为语义 danger 色。
 */

import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, Play, Send, ShieldAlert, Trash2 } from "lucide-react";
import { MarkdownLite } from "../components/ui/MarkdownLite";
import {
  Button,
  ConfirmPopover,
  Field,
  Input,
  PageHeader,
  Panel,
  SecretInput,
  Select,
  Switch,
} from "../components/ui/primitives";
import { api } from "../lib/api";
import { formatLocalTime } from "../lib/format";
import { toast } from "../stores/toast";
import type { NotifierConfigFieldSchema, NotifyChannelItem } from "../types/market";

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
  limit_up_seal_decay: "涨停封单骤降",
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

export function NotificationsPage() {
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

  return (
    <div className="space-y-4">
      <PageHeader
        title="预警与消息推送"
        meta="支持飞书、微信（企微 / PushPlus / Server酱）、钉钉、Telegram、Discord、Bark 与邮箱提醒"
      />

      {/* 定时自动推送与盘中预警调度中心 */}
      {automation && (
        <Panel
          title="定时自动化推送与预警调度"
          meta="自动感知 A 股交易日历 · 内置 10 分钟冷却去重防刷屏"
          actions={
            <span className="num panel-meta">
              活跃价格预警 {automation.active_price_alerts.length} 只
            </span>
          }
        >
          <div className="grid grid-cols-1 gap-px bg-line md:grid-cols-2 xl:grid-cols-4">
            <div className="flex flex-col justify-between gap-2 bg-panel p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-base font-semibold text-fg-strong">
                    08:45 个人专属作战简报
                  </div>
                  <div className="mt-0.5 text-xs text-faint">
                    汇总本人持仓止损/SuperTrend 锚点、自选临界位与五维周期温度
                  </div>
                </div>
                <Switch
                  ariaLabel="08:45 个人专属作战简报开关"
                  on={automation.config.personal_brief_enabled ?? true}
                  onChange={() => {
                    void handleToggleAutomation(
                      "personal_brief_enabled",
                      !(automation.config.personal_brief_enabled ?? true)
                    );
                  }}
                />
              </div>
              <div className="flex items-center justify-between gap-1.5 border-t border-line pt-2 text-xs">
                <span className="num text-faint">
                  最近：{automation.last_runs.personal_brief || "待触发"}
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    onClick={() => {
                      setShowBriefPreview((v) => !v);
                      if (showBriefPreview) void briefQuery.refetch();
                    }}
                  >
                    <Eye className="h-2.5 w-2.5" />
                    预览
                  </Button>
                  <Button
                    size="sm"
                    loading={triggeringJob === "personal_brief"}
                    onClick={() => void handleTriggerJob("personal_brief", "个人专属作战简报")}
                  >
                    {triggeringJob !== "personal_brief" && <Play className="h-2.5 w-2.5" />}
                    推送
                  </Button>
                </div>
              </div>
            </div>

            <div className="flex flex-col justify-between gap-2 bg-panel p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-base font-semibold text-fg-strong">
                    09:26 集合竞价异动简报
                  </div>
                  <div className="mt-0.5 text-xs text-faint">
                    推送竞价定调、弱转强扫描、爆量先锋与强势板块
                  </div>
                </div>
                <Switch
                  ariaLabel="09:26 集合竞价异动简报开关"
                  on={automation.config.auction_brief_enabled}
                  onChange={() => {
                    void handleToggleAutomation(
                      "auction_brief_enabled",
                      !automation.config.auction_brief_enabled
                    );
                  }}
                />
              </div>
              <div className="flex items-center justify-between border-t border-line pt-2 text-xs">
                <span className="num text-faint">
                  最近：{automation.last_runs.auction_brief || "待触发"}
                </span>
                <Button
                  size="sm"
                  loading={triggeringJob === "auction_brief"}
                  onClick={() => void handleTriggerJob("auction_brief", "集合竞价简报")}
                >
                  {triggeringJob !== "auction_brief" && <Play className="h-2.5 w-2.5" />}
                  立即演练
                </Button>
              </div>
            </div>

            <div className="flex flex-col justify-between gap-2 bg-panel p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-base font-semibold text-fg-strong">
                    盘中价格预警与疑似护盘巡检
                  </div>
                  <div className="mt-0.5 text-xs text-faint">
                    自选股上下界每 15 秒检查；三因子护盘每 60 秒检查（≥
                    {automation.config.intervention_threshold}分）
                  </div>
                </div>
                <Switch
                  ariaLabel="盘中价格预警与疑似护盘巡检开关"
                  on={automation.config.intraday_alert_enabled}
                  onChange={() => {
                    void handleToggleAutomation(
                      "intraday_alert_enabled",
                      !automation.config.intraday_alert_enabled
                    );
                  }}
                />
              </div>
              <div className="flex items-center justify-between border-t border-line pt-2 text-xs">
                <span className="num text-faint">
                  最近：{automation.last_runs.intraday_alerts || "待触发"}
                </span>
                <Button
                  size="sm"
                  loading={triggeringJob === "intraday_alerts"}
                  onClick={() => void handleTriggerJob("intraday_alerts", "盘中预警巡检")}
                >
                  {triggeringJob !== "intraday_alerts" && <Play className="h-2.5 w-2.5" />}
                  立即巡检
                </Button>
              </div>
            </div>

            <div className="flex flex-col justify-between gap-2 bg-panel p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-base font-semibold text-fg-strong">
                    15:35 盘后每日复盘卡片
                  </div>
                  <div className="mt-0.5 text-xs text-faint">
                    自动推送当日指数、0–100 情绪定位、主线板块与次日观察池
                  </div>
                </div>
                <Switch
                  ariaLabel="15:35 盘后每日复盘卡片开关"
                  on={automation.config.daily_review_enabled}
                  onChange={() => {
                    void handleToggleAutomation(
                      "daily_review_enabled",
                      !automation.config.daily_review_enabled
                    );
                  }}
                />
              </div>
              <div className="flex items-center justify-between border-t border-line pt-2 text-xs">
                <span className="num text-faint">
                  最近：{automation.last_runs.daily_review || "待触发"}
                </span>
                <Button
                  size="sm"
                  loading={triggeringJob === "daily_review"}
                  onClick={() => void handleTriggerJob("daily_review", "每日复盘卡片")}
                >
                  {triggeringJob !== "daily_review" && <Play className="h-2.5 w-2.5" />}
                  立即推送
                </Button>
              </div>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-panel px-3.5 py-2.5">
            <div className="min-w-0 flex-1">
              <div className="text-sm font-semibold text-fg-strong">
                24×5 全球宏观黑天鹅与跨市场共振巡检
              </div>
              <div className="mt-0.5 text-xs text-faint">
                覆盖 9 项全球宏观红线（HY OAS / 萨姆 / TIPS / 流动性 / VIX / CNH / 日元套息 / FedWatch / Open-RAI）与 3 项跨层背离共振
              </div>
            </div>
            <div className="flex items-center gap-3 text-xs">
              <span className="num text-faint">
                最近：{automation.last_runs.global_macro_black_swan || "待触发"}
              </span>
              <Button
                size="sm"
                loading={triggeringJob === "global_macro_black_swan"}
                onClick={() =>
                  void handleTriggerJob("global_macro_black_swan", "全球宏观黑天鹅巡检")
                }
              >
                {triggeringJob !== "global_macro_black_swan" && <Play className="h-2.5 w-2.5" />}
                立即巡检
              </Button>
              <Switch
                ariaLabel="24×5 全球宏观黑天鹅与跨市场巡检开关"
                on={automation.config.macro_black_swan_enabled ?? true}
                onChange={() => {
                  void handleToggleAutomation(
                    "macro_black_swan_enabled",
                    !(automation.config.macro_black_swan_enabled ?? true)
                  );
                }}
              />
            </div>
          </div>
        </Panel>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <form onSubmit={(e) => void handleCreate(e)} className="@container panel lg:col-span-5">
          <div className="panel-head">
            <span className="panel-title">新增渠道</span>
            <span className="panel-meta">敏感凭据掩码输入 · 本地加密存储</span>
          </div>

          <div className="space-y-3 p-4">
            <div className="grid grid-cols-1 gap-3 @[460px]:grid-cols-2">
              <Field label="渠道类型">
                <Select
                  value={channelType}
                  onChange={(e) => {
                    setChannelType(e.target.value);
                    setFieldErrors({});
                  }}
                >
                  {types.map((t) => (
                    <option key={t.channel_type} value={t.channel_type}>
                      {t.display_name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="渠道别名" error={fieldErrors.name}>
                <Input
                  invalid={Boolean(fieldErrors.name)}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder={PLACEHOLDER_BY_TYPE[channelType] || "输入渠道名称"}
                />
              </Field>
            </div>

            {activeTypeMeta?.description && (
              <p className="rounded-[3px] border border-line bg-canvas/60 px-2.5 py-1.5 text-2xs text-muted">
                {activeTypeMeta.description}
              </p>
            )}

            {/* 声明式 Schema 动态表单：原生兼容所有内置通道与未来社区推送插件 */}
            <div className="space-y-2.5">
              {activeSchema
                .filter((field) => isSchemaFieldVisible(field, configValues))
                .map((field) => {
                  const val = configValues[field.key] ?? "";
                  const err = fieldErrors[field.key];
                  const isSecretField = Boolean(field.secret || field.type === "password");
                  const updateField = (next: string) => {
                    setConfigValues((prev) => ({ ...prev, [field.key]: next }));
                    if (err) {
                      setFieldErrors((prev) => {
                        const copy = { ...prev };
                        delete copy[field.key];
                        return copy;
                      });
                    }
                  };
                  return (
                    <Field
                      key={`${channelType}-${field.key}`}
                      label={`${field.label}${field.required ? "" : "（可选）"}`}
                      error={err}
                    >
                      {field.type === "select" && field.options ? (
                        <Select value={val} onChange={(e) => updateField(e.target.value)}>
                          {field.options.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      ) : isSecretField ? (
                        <SecretInput
                          invalid={Boolean(err)}
                          value={val}
                          onChange={(e) => updateField(e.target.value)}
                          placeholder={field.placeholder}
                          toggleLabel={`切换${field.label}可见性`}
                        />
                      ) : (
                        <Input
                          mono={field.type === "url" || field.type === "number"}
                          invalid={Boolean(err)}
                          value={val}
                          onChange={(e) => updateField(e.target.value)}
                          placeholder={field.placeholder}
                        />
                      )}
                    </Field>
                  );
                })}
            </div>

            <Field label="订阅主题（逗号分隔，* 表示全部）">
              <Input
                mono
                value={topics}
                onChange={(e) => setTopics(e.target.value)}
                placeholder="*, auction.*, anomaly.*, review.daily"
              />
            </Field>

            <div className="pt-1">
              <Button type="submit" variant="primary" loading={creating} className="w-full">
                保存渠道
              </Button>
            </div>
          </div>
        </form>

        <div className="space-y-4 lg:col-span-7">
          <Panel title="已配置渠道" meta={`${channels.length} 个`}>
            {channels.length === 0 ? (
              <div className="py-10 text-center text-sm text-faint">
                暂未配置推送渠道，请先在左侧添加飞书、微信、钉钉或邮箱。
              </div>
            ) : (
              <div className="divide-y divide-line">
                {channels.map((ch) => (
                  <div
                    key={ch.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-sm"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Switch
                        on={ch.enabled}
                        onChange={() => void handleToggleEnabled(ch)}
                        title={ch.enabled ? "暂停该渠道" : "启用该渠道"}
                      />
                      <span className="font-medium text-fg-strong">{ch.name}</span>
                      <span className="tag uppercase">{ch.channel_type}</span>
                      <span className="num truncate text-xs text-faint">
                        {ch.topics.join(", ")}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        loading={testingId === ch.id}
                        onClick={() => void handleTest(ch)}
                      >
                        {testingId !== ch.id && <Send className="h-3 w-3" />}
                        测试发送
                      </Button>
                      <ConfirmPopover
                        title={`确认删除推送渠道「${ch.name}」？`}
                        description="已加密保存的 Webhook 或密钥将被彻底清除，无法恢复。"
                        onConfirm={() => handleDelete(ch)}
                      >
                        {(triggerProps) => (
                          <button
                            type="button"
                            {...triggerProps}
                            aria-label={`删除渠道 ${ch.name}`}
                            className="btn btn-sm btn-ghost px-1.5 text-faint hover:text-danger"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </ConfirmPopover>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Panel>

          <Panel
            fill
            className="max-h-72"
            title="推送记录"
            meta={`最近 ${logs.length} 条`}
          >
            {logs.length === 0 ? (
              <div className="py-8 text-center text-sm text-faint">暂无推送记录</div>
            ) : (
              <table className="dt">
                <thead>
                  <tr>
                    <th>渠道</th>
                    <th>标题</th>
                    <th>结果</th>
                    <th className="text-right">时间</th>
                  </tr>
                </thead>
                <tbody>
                  {logs.map((log) => (
                    <tr key={log.id}>
                      <td className="whitespace-nowrap text-fg">
                        {log.channel_name} <span className="text-faint">({log.channel_type})</span>
                      </td>
                      <td>
                        <div className="text-fg-strong">{log.title}</div>
                        {log.error_message && (
                          <div className="text-xs text-danger">{log.error_message}</div>
                        )}
                      </td>
                      <td className="whitespace-nowrap">
                        <span
                          className="text-xs"
                          style={{
                            color:
                              log.status === "success"
                                ? "var(--color-ok)"
                                : log.status === "skipped"
                                  ? "var(--color-info)"
                                  : "var(--color-danger)",
                          }}
                        >
                          {log.status === "success"
                            ? "成功"
                            : log.status === "skipped"
                              ? "已去重"
                              : "失败"}
                        </span>
                      </td>
                      <td className="num whitespace-nowrap text-right text-xs text-faint">
                        {formatLocalTime(log.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>
        </div>
      </div>

      {/* V4 个人专属战术简报实时预览 */}
      {showBriefPreview && (
        <Panel
          title="个人专属自选+持仓战术作战简报（实时预览）"
          meta={briefQuery.data ? `截至 ${briefQuery.data.as_of}` : "加载中..."}
          actions={
            <Button size="sm" onClick={() => void briefQuery.refetch()} loading={briefQuery.isFetching}>
              刷新简报
            </Button>
          }
        >
          <div className="p-3.5 text-xs">
            {briefQuery.data ? (
              <MarkdownLite text={briefQuery.data.markdown_body} />
            ) : (
              <div className="text-faint">正在聚合持仓、自选、SuperTrend 与五维周期温度...</div>
            )}
          </div>
        </Panel>
      )}

      {/* 复合结构、全球宏观与跨市场全自动预警规则中心 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <ShieldAlert className="h-3.5 w-3.5 text-accent" />
            复合结构、全球宏观与跨市场预警规则中心（{alertRules.length} 项全自动守护）
          </span>
        }
        meta={`共 ${alertRules.length} 条规则 · 盘中每 60 秒 + 全球 24×5 巡检`}
      >
        <div className="overflow-x-auto">
          <table className="dt w-full text-xs">
            <thead>
              <tr>
                <th>规则类型</th>
                <th>作用范围</th>
                <th className="text-right">触发阈值</th>
                <th className="text-right">冷却(分)</th>
                <th>规则说明</th>
                <th className="text-right">开关</th>
              </tr>
            </thead>
            <tbody>
              {alertRules.map((r) => {
                const ruleLabel = RULE_TYPE_LABELS[r.rule_type] || r.rule_type;
                const scopeLabel =
                  r.symbol === "*"
                    ? "全监控池"
                    : r.symbol === "MARKET"
                      ? "全市场"
                      : r.symbol === "GLOBAL"
                        ? "全球 / 跨市场"
                        : r.symbol;
                return (
                  <tr key={r.id}>
                    <td className="font-medium text-fg-strong" title={r.rule_type}>
                      {ruleLabel}
                    </td>
                    <td className="num text-muted">{scopeLabel}</td>
                    <td className="num text-right text-accent">
                      {Number.isFinite(r.threshold) ? Number(r.threshold.toFixed(2)) : r.threshold}
                    </td>
                    <td className="num text-right text-faint">{r.cooldown_minutes}m</td>
                    <td className="text-muted">{r.note}</td>
                    <td className="text-right">
                      <Switch
                        on={r.enabled}
                        onChange={() => void handleToggleRule(r)}
                        ariaLabel={`切换规则 ${ruleLabel}`}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
