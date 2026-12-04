/**
 * 推送通道配置与日志页（NotificationsPage · v2.0）：
 * - Webhook / 加签密钥 / Token / SMTP 授权码全面接入 SecretInput 默认掩码与一键显隐；
 * - 表单字段级校验（Field + aria-invalid），删除渠道接入 ConfirmPopover 二次确认；
 * - 通道测试按钮支持独立 loading 状态并输出全局 Toast；推送日志错误色切换为语义 danger 色。
 */

import { useState } from "react";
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
import type { NotifyChannelItem } from "../types/market";

const PLACEHOLDER_BY_TYPE: Record<string, string> = {
  feishu: "例如：飞书盘中预警群",
  wechat: "例如：企业微信 / 个人微信推送",
  dingtalk: "例如：钉钉交易提醒群",
  email: "例如：盘后复盘邮箱归档",
  telegram: "例如：Telegram 个人交易信号Bot",
  discord: "例如：Discord 投研频道提醒",
  bark: "例如：iPhone Bark 极速弹窗",
};

export function NotificationsPage() {
  const queryClient = useQueryClient();

  const [triggeringJob, setTriggeringJob] = useState<string>("");
  const [testingId, setTestingId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);

  const [name, setName] = useState("");
  const [channelType, setChannelType] = useState("feishu");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [secret, setSecret] = useState("");
  const [wechatMode, setWechatMode] = useState("wecom");
  const [wechatToken, setWechatToken] = useState("");
  const [smtpHost, setSmtpHost] = useState("smtp.qq.com");
  const [smtpPort, setSmtpPort] = useState("465");
  const [smtpUser, setSmtpUser] = useState("");
  const [smtpPass, setSmtpPass] = useState("");
  const [smtpTo, setSmtpTo] = useState("");
  const [tgBotToken, setTgBotToken] = useState("");
  const [tgChatId, setTgChatId] = useState("");
  const [tgApiBase, setTgApiBase] = useState("https://api.telegram.org");
  const [barkDeviceKey, setBarkDeviceKey] = useState("");
  const [barkServerUrl, setBarkServerUrl] = useState("https://api.day.app");
  const [barkGroup, setBarkGroup] = useState("AlphaPulse");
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
      | "daily_review_enabled",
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
    job: "auction_brief" | "personal_brief" | "intraday_alerts" | "daily_review",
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
      toast.ok(`规则「${rule.rule_type}」已${!rule.enabled ? "启用" : "停用"}`, {
        durationMs: 1800,
      });
    } catch (err) {
      toast.error((err as Error).message || "更新预警规则失败");
    }
  };

  const validateChannelForm = (): Record<string, string> => {
    const errs: Record<string, string> = {};
    if (!name.trim()) errs.name = "请输入渠道别名";

    if (channelType === "feishu" || channelType === "dingtalk") {
      if (!webhookUrl.trim().startsWith("https://")) {
        errs.webhookUrl = "Webhook URL 须以 https:// 开头";
      }
    } else if (channelType === "wechat") {
      if (wechatMode === "wecom") {
        if (!webhookUrl.trim().startsWith("https://")) {
          errs.webhookUrl = "企业微信 Webhook 须以 https:// 开头";
        }
      } else if (!wechatToken.trim()) {
        errs.wechatToken = "请填写推送 Token 或 SendKey";
      }
    } else if (channelType === "email") {
      if (!smtpHost.trim()) errs.smtpHost = "请填写 SMTP 服务器地址";
      if (!smtpUser.trim()) errs.smtpUser = "请填写发件人邮箱账号";
      if (!smtpPass) errs.smtpPass = "请填写 SMTP 授权码";
      if (!smtpTo.trim()) errs.smtpTo = "请填写至少一个收件人地址";
    } else if (channelType === "telegram") {
      if (!tgBotToken.trim().includes(":")) errs.tgBotToken = "Bot Token 格式须包含冒号";
      if (!tgChatId.trim()) errs.tgChatId = "请填写目标 Chat ID";
    } else if (channelType === "discord") {
      if (!webhookUrl.trim().startsWith("https://")) {
        errs.webhookUrl = "Discord Webhook URL 须以 https:// 开头";
      }
    } else if (channelType === "bark") {
      if (barkDeviceKey.trim().length < 6) errs.barkDeviceKey = "请填写有效的 Bark Device Key";
    }
    return errs;
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const errs = validateChannelForm();
    setFieldErrors(errs);
    if (Object.keys(errs).length > 0) return;

    let config: Record<string, unknown> = {};
    if (channelType === "feishu" || channelType === "dingtalk") {
      config = { webhook_url: webhookUrl.trim(), secret: secret.trim() };
    } else if (channelType === "wechat") {
      config =
        wechatMode === "wecom"
          ? { mode: "wecom", webhook_url: webhookUrl.trim() }
          : { mode: wechatMode, token: wechatToken.trim() };
    } else if (channelType === "email") {
      config = {
        smtp_host: smtpHost.trim(),
        smtp_port: Number(smtpPort) || 465,
        use_ssl: true,
        username: smtpUser.trim(),
        password: smtpPass,
        to_addrs: smtpTo.trim(),
      };
    } else if (channelType === "telegram") {
      config = {
        bot_token: tgBotToken.trim(),
        chat_id: tgChatId.trim(),
        api_base: tgApiBase.trim() || "https://api.telegram.org",
      };
    } else if (channelType === "discord") {
      config = {
        webhook_url: webhookUrl.trim(),
        username: name.trim() || "AlphaPulse",
      };
    } else if (channelType === "bark") {
      config = {
        device_key: barkDeviceKey.trim(),
        server_url: barkServerUrl.trim() || "https://api.day.app",
        group: barkGroup.trim() || "AlphaPulse",
      };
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
      setWebhookUrl("");
      setSecret("");
      setWechatToken("");
      setSmtpPass("");
      setTgBotToken("");
      setTgChatId("");
      setBarkDeviceKey("");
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
        config: ch.config,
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
        title="推送通道"
        meta="支持飞书 Card 2.0、微信（企微 / PushPlus / Server酱）、钉钉加签与 SMTP 邮箱"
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
                    每 60 秒轮询自选股上下界预警及三因子护盘（≥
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
        </Panel>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <form onSubmit={(e) => void handleCreate(e)} className="panel lg:col-span-5">
          <div className="panel-head">
            <span className="panel-title">新增渠道</span>
            <span className="panel-meta">敏感凭据掩码输入 · 本地加密存储</span>
          </div>

          <div className="space-y-3 p-4">
            <div className="grid grid-cols-2 gap-3">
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

            {(channelType === "feishu" || channelType === "dingtalk") && (
              <>
                <Field label="Webhook URL" error={fieldErrors.webhookUrl}>
                  <SecretInput
                    invalid={Boolean(fieldErrors.webhookUrl)}
                    value={webhookUrl}
                    onChange={(e) => setWebhookUrl(e.target.value)}
                    placeholder={
                      channelType === "feishu"
                        ? "https://open.feishu.cn/open-apis/bot/v2/hook/…"
                        : "https://oapi.dingtalk.com/robot/send?access_token=…"
                    }
                    toggleLabel="切换 Webhook URL 可见性"
                  />
                </Field>
                <Field label="签名密钥 Secret（可选）">
                  <SecretInput
                    value={secret}
                    onChange={(e) => setSecret(e.target.value)}
                    placeholder="机器人安全设置中的加签密钥"
                    toggleLabel="切换签名密钥可见性"
                  />
                </Field>
              </>
            )}

            {channelType === "discord" && (
              <Field label="Discord Webhook URL" error={fieldErrors.webhookUrl}>
                <SecretInput
                  invalid={Boolean(fieldErrors.webhookUrl)}
                  value={webhookUrl}
                  onChange={(e) => setWebhookUrl(e.target.value)}
                  placeholder="https://discord.com/api/webhooks/…"
                  toggleLabel="切换 Discord Webhook 可见性"
                />
              </Field>
            )}

            {channelType === "telegram" && (
              <div className="space-y-2.5">
                <Field label="Telegram Bot Token" error={fieldErrors.tgBotToken}>
                  <SecretInput
                    invalid={Boolean(fieldErrors.tgBotToken)}
                    value={tgBotToken}
                    onChange={(e) => setTgBotToken(e.target.value)}
                    placeholder="123456789:AAH…"
                    toggleLabel="切换 Bot Token 可见性"
                  />
                </Field>
                <div className="grid grid-cols-2 gap-2.5">
                  <Field label="目标 Chat ID" error={fieldErrors.tgChatId}>
                    <Input
                      mono
                      invalid={Boolean(fieldErrors.tgChatId)}
                      value={tgChatId}
                      onChange={(e) => setTgChatId(e.target.value)}
                      placeholder="例如 123456789 或 -100..."
                    />
                  </Field>
                  <Field label="API Base / 自建反代">
                    <Input
                      mono
                      value={tgApiBase}
                      onChange={(e) => setTgApiBase(e.target.value)}
                      placeholder="https://api.telegram.org"
                    />
                  </Field>
                </div>
              </div>
            )}

            {channelType === "bark" && (
              <div className="space-y-2.5">
                <Field label="Bark Device Key" error={fieldErrors.barkDeviceKey}>
                  <SecretInput
                    invalid={Boolean(fieldErrors.barkDeviceKey)}
                    value={barkDeviceKey}
                    onChange={(e) => setBarkDeviceKey(e.target.value)}
                    placeholder="从 iOS Bark App 复制设备 Key"
                    toggleLabel="切换 Bark Key 可见性"
                  />
                </Field>
                <div className="grid grid-cols-2 gap-2.5">
                  <Field label="Bark 服务端地址">
                    <Input
                      mono
                      value={barkServerUrl}
                      onChange={(e) => setBarkServerUrl(e.target.value)}
                      placeholder="https://api.day.app"
                    />
                  </Field>
                  <Field label="推送分组">
                    <Input
                      value={barkGroup}
                      onChange={(e) => setBarkGroup(e.target.value)}
                      placeholder="AlphaPulse"
                    />
                  </Field>
                </div>
              </div>
            )}

            {channelType === "wechat" && (
              <>
                <Field label="推送方式">
                  <Select
                    value={wechatMode}
                    onChange={(e) => {
                      setWechatMode(e.target.value);
                      setFieldErrors({});
                    }}
                  >
                    <option value="wecom">企业微信群机器人 Webhook</option>
                    <option value="pushplus">个人微信 PushPlus</option>
                    <option value="serverchan">个人微信 Server酱 Turbo</option>
                  </Select>
                </Field>
                {wechatMode === "wecom" ? (
                  <Field label="企业微信 Webhook URL" error={fieldErrors.webhookUrl}>
                    <SecretInput
                      invalid={Boolean(fieldErrors.webhookUrl)}
                      value={webhookUrl}
                      onChange={(e) => setWebhookUrl(e.target.value)}
                      placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…"
                    />
                  </Field>
                ) : (
                  <Field label="Token / SendKey" error={fieldErrors.wechatToken}>
                    <SecretInput
                      invalid={Boolean(fieldErrors.wechatToken)}
                      value={wechatToken}
                      onChange={(e) => setWechatToken(e.target.value)}
                    />
                  </Field>
                )}
              </>
            )}

            {channelType === "email" && (
              <div className="grid grid-cols-2 gap-2.5">
                <Field label="SMTP 服务器" error={fieldErrors.smtpHost}>
                  <Input
                    mono
                    invalid={Boolean(fieldErrors.smtpHost)}
                    value={smtpHost}
                    onChange={(e) => setSmtpHost(e.target.value)}
                    placeholder="smtp.qq.com"
                  />
                </Field>
                <Field label="SSL 端口">
                  <Input
                    mono
                    value={smtpPort}
                    onChange={(e) => setSmtpPort(e.target.value)}
                    placeholder="465"
                  />
                </Field>
                <Field label="发件人账号" error={fieldErrors.smtpUser}>
                  <Input
                    invalid={Boolean(fieldErrors.smtpUser)}
                    value={smtpUser}
                    onChange={(e) => setSmtpUser(e.target.value)}
                    placeholder="user@example.com"
                  />
                </Field>
                <Field label="SMTP 授权码" error={fieldErrors.smtpPass}>
                  <SecretInput
                    invalid={Boolean(fieldErrors.smtpPass)}
                    value={smtpPass}
                    onChange={(e) => setSmtpPass(e.target.value)}
                  />
                </Field>
                <Field
                  label="收件人（多个逗号分隔）"
                  error={fieldErrors.smtpTo}
                  className="col-span-2"
                >
                  <Input
                    invalid={Boolean(fieldErrors.smtpTo)}
                    value={smtpTo}
                    onChange={(e) => setSmtpTo(e.target.value)}
                    placeholder="a@example.com, b@example.com"
                  />
                </Field>
              </div>
            )}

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

      {/* V4 复合结构与衍生品极端预警规则中心 */}
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <ShieldAlert className="h-3.5 w-3.5 text-accent" />
            复合结构与衍生品极端预警规则中心（10 类全自动守护）
          </span>
        }
        meta={`共 ${alertRules.length} 条规则 · 每 60 秒盘中巡检`}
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
              {alertRules.map((r) => (
                <tr key={r.id}>
                  <td className="num font-medium text-fg-strong">{r.rule_type}</td>
                  <td className="num text-muted">{r.symbol === "*" ? "全监控池" : r.symbol}</td>
                  <td className="num text-right text-accent">{r.threshold}</td>
                  <td className="num text-right text-faint">{r.cooldown_minutes}m</td>
                  <td className="text-muted">{r.note}</td>
                  <td className="text-right">
                    <Switch
                      on={r.enabled}
                      onChange={() => void handleToggleRule(r)}
                      ariaLabel={`切换规则 ${r.rule_type}`}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
