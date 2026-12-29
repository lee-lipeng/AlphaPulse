/**
 * 桌面端程序自动更新设置与管理面板（仅在 Tauri 桌面客户端渲染）：
 * - 用户显式选择是否开启自动更新（默认关闭），开启后支持选择「自动下载并提示安装」或「仅提醒」；
 * - 更新源固定指向 https://github.com/lee-lipeng/AlphaPulse/releases，提供一键检查、进度下载、
 *   SHA-256 校验状态展示、发布说明预览及安全刷盘重启安装流程。
 */

import { useEffect, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { GITHUB_RELEASES_URL, isTauriRuntime } from "../../lib/env";
import { useDesktopUpdater } from "../../stores/desktopUpdater";
import { MarkdownLite } from "../ui/MarkdownLite";
import {
  Button,
  ConfirmPopover,
  Notice,
  Panel,
  Segmented,
  Switch,
} from "../ui/primitives";

function formatBytes(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return "未知大小";
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}

function formatCheckedTime(iso?: string | null): string {
  if (!iso) return "尚未检查";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function DesktopUpdatePanel() {
  const isDesktop = isTauriRuntime();
  const status = useDesktopUpdater((s) => s.status);
  const loaded = useDesktopUpdater((s) => s.loaded);
  const busyConfig = useDesktopUpdater((s) => s.busyConfig);
  const installing = useDesktopUpdater((s) => s.installing);
  const refreshStatus = useDesktopUpdater((s) => s.refreshStatus);
  const setAutoUpdate = useDesktopUpdater((s) => s.setAutoUpdate);
  const setAutoDownload = useDesktopUpdater((s) => s.setAutoDownload);
  const checkNow = useDesktopUpdater((s) => s.checkNow);
  const downloadNow = useDesktopUpdater((s) => s.downloadNow);
  const cancelDownload = useDesktopUpdater((s) => s.cancelDownload);
  const installNow = useDesktopUpdater((s) => s.installNow);
  const skipVersion = useDesktopUpdater((s) => s.skipVersion);
  const openReleases = useDesktopUpdater((s) => s.openReleases);

  const [notesExpanded, setNotesExpanded] = useState(false);

  useEffect(() => {
    if (!isDesktop) return;
    if (!loaded) {
      void refreshStatus();
    }
  }, [isDesktop, loaded, refreshStatus]);

  if (!isDesktop) return null;

  const currentVersion = status?.current_version || "2.2.0";
  const releasesUrl = status?.releases_url || GITHUB_RELEASES_URL;
  const autoEnabled = Boolean(status?.config.auto_update_enabled);
  const autoDownload = status?.config.auto_download ?? true;
  const skippedVersion = status?.config.skipped_version || null;
  const phase = status?.phase || "idle";
  const rel = status?.latest_release ?? null;
  const isChecking = phase === "checking";
  const isDownloading = phase === "downloading";
  const isVerifying = phase === "verifying";
  const isInstalling = phase === "installing" || installing;
  const busyTransfer = isChecking || isDownloading || isVerifying || isInstalling;

  const downloadPct =
    status && status.total_bytes > 0
      ? Math.min(100, Math.round((status.downloaded_bytes / status.total_bytes) * 100))
      : null;

  return (
    <div id="desktop-update" className="scroll-mt-4">
      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Download className="h-3.5 w-3.5 text-accent" />
            桌面端程序自动更新
          </span>
        }
        meta={`当前版本 v${currentVersion} · 更新源 GitHub Releases`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => void openReleases(releasesUrl)}>
              <ExternalLink className="h-3 w-3" />
              GitHub Releases
            </Button>
            <Button
              size="sm"
              variant="primary"
              loading={isChecking}
              disabled={busyTransfer}
              onClick={() => void checkNow()}
            >
              {!isChecking && <RefreshCw className="h-3 w-3" />}
              检查更新
            </Button>
          </div>
        }
      >
        {/* 1. 用户自主选择：是否开启自动更新 + 发现新版本时的处理方式 */}
        <div className="grid grid-cols-1 gap-px border-b border-line bg-line @[760px]/main:grid-cols-2">
          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[180px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">开启程序自动更新</div>
              <div className="mt-0.5 text-xs text-faint">
                {autoEnabled
                  ? "已开启：桌面端启动后及每 6 小时自动检测 GitHub Releases 新版本（不会在盘中强行重启）"
                  : "默认关闭：不会自动联网检查更新，可随时手动点击右上角「检查更新」或打开 Releases"}
              </div>
            </div>
            <Switch
              ariaLabel="开启桌面端程序自动更新"
              on={autoEnabled}
              disabled={busyConfig || isInstalling}
              onChange={() => void setAutoUpdate(!autoEnabled)}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[180px] flex-1">
              <div className="flex items-center gap-1.5 text-sm font-semibold text-fg-strong">
                <span>发现新版本时的处理方式</span>
                {!autoEnabled && (
                  <span className="rounded-xs border border-line bg-canvas px-1.5 py-0.2 text-2xs font-normal text-faint">
                    开启自动更新后生效
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-xs text-faint">
                {autoDownload
                  ? "后台自动下载官方安装包并校验 SHA-256，就绪后提醒你自主点击安装重启"
                  : "仅检查并提醒存在新版本，由你决定是否下载安装包或前往 Releases"}
              </div>
            </div>
            <div className={autoEnabled ? "" : "opacity-60"}>
              <Segmented<"auto_download" | "notify_only">
                size="sm"
                ariaLabel="自动更新处理方式"
                value={autoDownload ? "auto_download" : "notify_only"}
                onChange={(v) => void setAutoDownload(v === "auto_download")}
                options={[
                  { value: "auto_download", label: "自动下载并提示" },
                  { value: "notify_only", label: "仅提醒" },
                ]}
              />
            </div>
          </div>
        </div>

        {/* 2. 更新链接、检查时间与当前版本状态区 */}
        <div className="space-y-3 p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-faint">更新链接：</span>
              <button
                type="button"
                onClick={() => void openReleases(releasesUrl)}
                className="num inline-flex items-center gap-1 text-accent hover:underline"
              >
                <span className="break-all">{releasesUrl}</span>
                <ExternalLink className="h-3 w-3 shrink-0" />
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-2xs text-faint">
              <span className="num">上次检查：{formatCheckedTime(status?.config.last_checked_at)}</span>
              {skippedVersion && (
                <span className="inline-flex items-center gap-1 rounded-xs border border-line bg-canvas px-1.5 py-0.5 text-muted">
                  已忽略 v{skippedVersion}
                  <button
                    type="button"
                    onClick={() => void skipVersion(null)}
                    className="text-accent hover:underline"
                  >
                    恢复
                  </button>
                </span>
              )}
            </div>
          </div>

          {/* 不同更新阶段的精细反馈卡片 */}
          {phase === "checking" && (
            <div className="flex items-center gap-2 rounded-[var(--radius-sm)] border border-line bg-canvas/60 px-3 py-2.5 text-xs text-fg">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
              <span>{status?.message || "正在连接 GitHub Releases 检查最新版本…"}</span>
            </div>
          )}

          {(phase === "idle" || phase === "up_to_date") && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-canvas/60 px-3 py-2.5 text-xs">
              <span className="inline-flex items-center gap-2 text-fg">
                {phase === "up_to_date" ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" />
                ) : (
                  <span className="dot bg-faint" />
                )}
                <span>
                  {status?.message ||
                    (phase === "up_to_date"
                      ? `当前已是最新版本 v${currentVersion}`
                      : `当前版本 v${currentVersion}，点击右上角「检查更新」可立即检测最新版本`)}
                </span>
              </span>
              <span className="num text-2xs text-faint">v{currentVersion}</span>
            </div>
          )}

          {phase === "available" && rel && (
            <div className="space-y-2.5 rounded-[var(--radius-sm)] border border-accent/45 bg-accent-soft/20 p-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Sparkles className="h-3.5 w-3.5 shrink-0 text-accent" />
                    <span className="text-sm font-semibold text-fg-strong">
                      发现新版本 v{rel.version}
                    </span>
                    {rel.name && rel.name !== rel.tag_name && (
                      <span className="truncate text-xs text-muted">{rel.name}</span>
                    )}
                    {rel.published_at && (
                      <span className="num text-2xs text-faint">
                        发布于 {formatCheckedTime(rel.published_at)}
                      </span>
                    )}
                  </div>
                  <div className="num text-2xs text-muted">
                    {rel.asset_name
                      ? `匹配安装包：${rel.asset_name}${
                          rel.asset_size ? ` (${formatBytes(rel.asset_size)})` : ""
                        }${rel.checksums_url ? " · 支持 SHA-256 完整性校验" : ""}`
                      : "当前版本未附带本系统自动安装包，请前往 GitHub Releases 页面查看并手动下载。"}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {rel.asset_download_url ? (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => void downloadNow()}
                    >
                      <Download className="h-3 w-3" />
                      下载安装包
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => void openReleases(rel.html_url)}
                    >
                      <ExternalLink className="h-3 w-3" />
                      前往 Releases 下载
                    </Button>
                  )}
                  <Button size="sm" onClick={() => void openReleases(rel.html_url)}>
                    查看发布页
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void skipVersion(rel.version)}
                  >
                    忽略此版本
                  </Button>
                </div>
              </div>

              {rel.body && (
                <div className="border-t border-line/70 pt-2">
                  <button
                    type="button"
                    onClick={() => setNotesExpanded((v) => !v)}
                    className="inline-flex items-center gap-1 text-2xs font-medium text-muted transition-colors hover:text-fg-strong"
                  >
                    {notesExpanded ? (
                      <ChevronDown className="h-3 w-3" />
                    ) : (
                      <ChevronRight className="h-3 w-3" />
                    )}
                    <span>{notesExpanded ? "收起版本更新说明" : "展开版本更新说明"}</span>
                  </button>
                  {notesExpanded && (
                    <div className="mt-2 max-h-56 overflow-y-auto rounded-[var(--radius-xs)] border border-line bg-panel px-3 py-2 text-xs leading-relaxed text-fg">
                      <MarkdownLite text={rel.body} />
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {phase === "downloading" && (
            <div className="space-y-2 rounded-[var(--radius-sm)] border border-accent/40 bg-canvas/70 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="inline-flex items-center gap-1.5 font-medium text-fg-strong">
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                  <span>
                    正在下载 {rel?.asset_name || "更新安装包"}
                    {downloadPct !== null ? ` (${downloadPct}%)` : "…"}
                  </span>
                </span>
                <div className="flex items-center gap-2">
                  <span className="num text-2xs text-muted">
                    {formatBytes(status?.downloaded_bytes)}
                    {status && status.total_bytes > 0 ? ` / ${formatBytes(status.total_bytes)}` : ""}
                  </span>
                  <Button size="sm" onClick={() => void cancelDownload()}>
                    <X className="h-3 w-3" />
                    取消
                  </Button>
                </div>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface">
                {downloadPct !== null ? (
                  <div
                    className="h-full rounded-full bg-accent transition-all duration-150"
                    style={{ width: `${downloadPct}%` }}
                  />
                ) : (
                  <div className="boot-sweep-bar h-full w-2/5 rounded-full bg-accent" />
                )}
              </div>
            </div>
          )}

          {phase === "verifying" && (
            <div className="flex items-center gap-2 rounded-[var(--radius-sm)] border border-line bg-canvas/70 px-3 py-2.5 text-xs text-fg">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
              <span>正在校验安装包 SHA-256 完整性，请稍候…</span>
            </div>
          )}

          {phase === "ready" && rel && (
            <div className="space-y-2.5 rounded-[var(--radius-sm)] border border-ok/45 bg-ok/5 p-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-ok" />
                    <span className="text-sm font-semibold text-fg-strong">
                      新版本 v{rel.version} 安装包已就绪
                    </span>
                    {status?.sha256_verified ? (
                      <span className="inline-flex items-center gap-1 rounded-xs border border-ok/40 bg-ok/10 px-1.5 py-0.2 text-2xs font-medium text-ok">
                        <ShieldCheck className="h-3 w-3" />
                        SHA-256 校验通过
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 rounded-xs border border-warn/40 bg-warn/10 px-1.5 py-0.2 text-2xs font-medium text-warn">
                        <ShieldAlert className="h-3 w-3" />
                        发布未附带 SHA256SUMS.txt
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-muted">
                    点击「立即安装并重启」前将自动完成 DuckDB 刷盘并安全退出桌面端，随后自动执行免卸载覆盖升级并重启，个人数据湖与配置不受影响。
                  </p>
                  {status?.downloaded_file && (
                    <div className="num truncate text-2xs text-faint" title={status.downloaded_file}>
                      安装包位置：{status.downloaded_file}
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <ConfirmPopover
                    title={`立即安装 AlphaPulse v${rel.version}？`}
                    description="桌面端将先执行 DuckDB 刷盘并安全关闭当前窗口与本地后端，随后自动覆盖升级并重启。"
                    confirmLabel="立即安装并重启"
                    onConfirm={() => installNow()}
                  >
                    {(triggerProps) => (
                      <Button
                        {...triggerProps}
                        size="sm"
                        variant="primary"
                        loading={isInstalling}
                      >
                        <Download className="h-3 w-3" />
                        立即安装并重启
                      </Button>
                    )}
                  </ConfirmPopover>
                  <Button size="sm" onClick={() => void openReleases(rel.html_url)}>
                    查看发布页
                  </Button>
                </div>
              </div>
            </div>
          )}

          {phase === "installing" && (
            <div className="flex items-center gap-2 rounded-[var(--radius-sm)] border border-accent/40 bg-canvas/70 px-3 py-2.5 text-xs text-fg">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
              <span>{status?.message || "正在刷盘关闭本地后端并启动覆盖升级程序…"}</span>
            </div>
          )}

          {phase === "error" && (
            <Notice
              tone="error"
              action={
                <div className="flex items-center gap-1.5">
                  <Button size="sm" onClick={() => void checkNow()}>
                    重试
                  </Button>
                  <Button size="sm" onClick={() => void openReleases(releasesUrl)}>
                    手动下载
                  </Button>
                </div>
              }
            >
              <div className="font-medium text-fg-strong">检查或下载更新失败</div>
              <div className="mt-0.5 text-xs text-muted">
                {status?.last_error || status?.message || "请检查网络连接或代理设置，或点击右侧手动前往 Releases 下载。"}
              </div>
            </Notice>
          )}
        </div>
      </Panel>
    </div>
  );
}
