/**
 * 推送通道配置与日志页（NotificationsPage · v2.0）：
 * - Webhook / 加签密钥 / Token / SMTP 授权码全面接入 SecretInput 默认掩码与一键显隐；
 * - 表单字段级校验（Field + aria-invalid），删除渠道接入 ConfirmPopover 二次确认；
 * - 通道测试按钮支持独立 loading 状态并输出全局 Toast；推送日志错误色切换为语义 danger 色。
 */

import { useCallback, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Eye, Play, Send, Trash2 } from "lucide-react";
import {
  AlertDetailModal,
  resolveAlertActionUrl,
  type AlertDetailItem,
} from "../components/modals/AlertDetailModal";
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
import { formatLocalTime } from "../lib/format";
import { PLACEHOLDER_BY_TYPE, isSchemaFieldVisible } from "./NotificationsPage.state";
import { renderBriefing } from "./NotificationsPage.Briefing";
import { useNotificationsPageState } from "./NotificationsPage.state";

export function NotificationsPage() {
  const navigate = useNavigate();
  const [selectedLogs, setSelectedLogs] = useState<AlertDetailItem[]>([]);
  const closeSelectedLogs = useCallback(() => setSelectedLogs([]), []);
  const navigateLogTarget = useCallback(
    (actionUrl: string) => {
      try {
        const u = new URL(actionUrl, window.location.origin);
        navigate(`${u.pathname}${u.search}${u.hash}`);
      } catch {
        if (actionUrl.startsWith("/")) navigate(actionUrl);
      }
    },
    [navigate]
  );
  const state = useNotificationsPageState();
  const { triggeringJob, testingId, creating, name, setName, channelType, setChannelType, configValues,
    setConfigValues, topics, setTopics, fieldErrors, setFieldErrors, showBriefPreview,
    setShowBriefPreview, foldRepeatLogs, setFoldRepeatLogs, briefQuery, types, channels,
    logs, automation, displayedLogs, activeTypeMeta, activeSchema, handleToggleAutomation,
    handleTriggerJob, handleCreate, handleTest, handleDelete, handleToggleEnabled,
  } = state;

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
              <p className="rounded-sm border border-line bg-canvas/60 px-2.5 py-1.5 text-2xs text-muted">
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
            meta={
              foldRepeatLogs && displayedLogs.length < logs.length
                ? `折叠后 ${displayedLogs.length} 组 / 原 ${logs.length} 条`
                : `最近 ${logs.length} 条`
            }
            actions={
              <button
                type="button"
                onClick={() => setFoldRepeatLogs((v) => !v)}
                className={`rounded-xs border px-2 py-0.5 text-2xs transition-colors ${
                  foldRepeatLogs
                    ? "border-accent bg-accent-deep/50 text-accent"
                    : "border-line bg-canvas text-muted hover:text-fg-strong"
                }`}
                title="将同日同类型重复刷屏预警折叠为一条并展示触发次数"
              >
                {foldRepeatLogs ? "已折叠同日刷屏" : "展开全部明细"}
              </button>
            }
          >
            {displayedLogs.length === 0 ? (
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
                  {displayedLogs.map(({ log, repeatCount, items }) => (
                    <tr
                      key={log.id}
                      onClick={() =>
                        setSelectedLogs(
                          items.map((entry) => ({
                            id: `log-${entry.id}`,
                            topic: entry.topic || "alert",
                            priority: entry.priority || "P2",
                            title: entry.title,
                            summary: entry.summary || "",
                            markdown_body: entry.markdown_body || "",
                            metrics: entry.metrics,
                            tags: entry.tags,
                            action_url: resolveAlertActionUrl({
                              action_url: entry.action_url,
                              title: entry.title,
                              topic: entry.topic,
                            }),
                            action_label: entry.action_label || "",
                            channel_name: entry.channel_name,
                            status: entry.status,
                            error_message: entry.error_message,
                            created_at: entry.created_at,
                          }))
                        )
                      }
                      className="cursor-pointer transition-colors hover:bg-raised/60"
                      title="点击查看推送完整详情"
                    >
                      <td className="whitespace-nowrap text-fg">
                        {log.channel_name} <span className="text-faint">({log.channel_type})</span>
                      </td>
                      <td>
                        <div className="flex items-center gap-1.5 text-fg-strong">
                          <span className="hover:text-accent hover:underline">{log.title}</span>
                          {repeatCount > 1 && (
                            <span
                              className="num shrink-0 rounded-xs border border-warn/50 bg-warn/10 px-1 py-0.2 text-2xs font-medium text-warn"
                              title={`同日同类预警累计触发 ${repeatCount} 次，点击查看组内全部明细`}
                            >
                              ×{repeatCount}次
                            </span>
                          )}
                        </div>
                        {log.error_message && (
                          <div className="text-xs text-danger">{log.error_message}</div>
                        )}
                      </td>
                      <td className="whitespace-nowrap">
                        <span
                          className="text-xs"
                          style={{
                            color:
                              log.status === "success" || log.status === "sent"
                                ? "var(--color-ok)"
                                : log.status === "skipped"
                                  ? "var(--color-info)"
                                  : "var(--color-danger)",
                          }}
                        >
                          {log.status === "success" || log.status === "sent"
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
      {renderBriefing(state)}
      <AlertDetailModal
        open={selectedLogs.length > 0}
        items={selectedLogs}
        onClose={closeSelectedLogs}
        onNavigate={navigateLogTarget}
      />
    </div>
  );
}
