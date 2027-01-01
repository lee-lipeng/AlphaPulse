/**
 * 前端运行环境与 API 端点隔离层（Web / Nginx 反向代理 / Tauri 2.x 桌面端通用）。
 *
 * - Web 开发态 / Nginx 生产代理：默认走同源相对路径（开发态由 Vite proxy 转发至 127.0.0.1:18000）；
 * - Tauri 桌面端打包态（tauri://localhost 或 http://tauri.localhost）：未显式指定 VITE_API_BASE_URL 时，
 *   自动直连桌面宿主托管的本地后端 http://127.0.0.1:18000；
 * - 独立分离部署：通过 VITE_API_BASE_URL 覆盖为任意后端基址。
 */

export { version as APP_VERSION } from "../../package.json";

const DEFAULT_DESKTOP_API_BASE = "http://127.0.0.1:18000";
const EXTERNAL_API_KEY_STORAGE_KEY = "alphapulse.v1.external_api_key";

/** 官方桌面端 GitHub Releases 更新页面固定地址 */
export const GITHUB_RELEASES_URL = "https://github.com/lee-lipeng/AlphaPulse/releases";

/** 读取本地外部访问鉴权密钥（优先 localStorage，回退 VITE_EXTERNAL_API_KEY） */
export function getExternalApiKey(): string {
  if (typeof window !== "undefined") {
    try {
      const stored = window.localStorage.getItem(EXTERNAL_API_KEY_STORAGE_KEY)?.trim();
      if (stored) return stored;
    } catch {
      // 忽略隐私模式读取异常
    }
  }
  return ((import.meta.env.VITE_EXTERNAL_API_KEY as string | undefined) || "").trim();
}

/** 保存或清空本地外部访问鉴权密钥 */
export function setExternalApiKey(key: string): void {
  if (typeof window === "undefined") return;
  const trimmed = key.trim();
  try {
    if (trimmed) {
      window.localStorage.setItem(EXTERNAL_API_KEY_STORAGE_KEY, trimmed);
    } else {
      window.localStorage.removeItem(EXTERNAL_API_KEY_STORAGE_KEY);
    }
  } catch {
    // 忽略隐私模式写入异常
  }
}

/** 检测当前页面是否运行在 Tauri 2.x 桌面客户端 WebView 中 */
export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") return false;
  const win = window as unknown as Record<string, unknown>;
  return (
    "__TAURI_INTERNALS__" in win ||
    window.location.protocol === "tauri:" ||
    window.location.hostname === "tauri.localhost"
  );
}

function resolveApiBaseUrl(): string {
  const configured = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || "";
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  // Tauri 桌面端 WebView 宿主需直连本地后端端口
  if (isTauriRuntime()) {
    return DEFAULT_DESKTOP_API_BASE;
  }
  return "";
}

/** 统一 REST API 基址（末尾不含斜杠） */
export const API_BASE_URL = resolveApiBaseUrl();

/** 构建完整 REST API URL */
export function buildApiUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE_URL}${normalized}`;
}

/** 构建实时 WebSocket URL（自动适配 http/https 与 Tauri 桌面端本地后端） */
export function buildWsUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  if (API_BASE_URL) {
    const wsBase = API_BASE_URL.replace(/^http/, "ws");
    return `${wsBase}${normalized}`;
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${normalized}`;
}

/** Tauri 桌面宿主上报的本地后端准备/运行阶段状态 */
export interface DesktopBackendStatus {
  alive: boolean;
  managed: boolean;
  bundled: boolean;
  phase: "ready" | "extracting" | "starting" | "offline" | "error" | string;
  message: string;
  endpoint: string;
  log_path?: string | null;
}

/** 桌面端自动更新阶段状态 */
export type DesktopUpdatePhase =
  | "idle"
  | "checking"
  | "up_to_date"
  | "available"
  | "downloading"
  | "verifying"
  | "ready"
  | "installing"
  | "error";

/** 持久化在桌面端的自动更新偏好设置 */
export interface DesktopUpdateConfig {
  auto_update_enabled: boolean;
  skipped_version?: string | null;
  last_checked_at?: string | null;
}

/** GitHub Releases 检出的新版本元信息 */
export interface DesktopReleaseInfo {
  version: string;
  tag_name: string;
  name: string;
  body: string;
  published_at?: string | null;
  html_url: string;
  asset_name?: string | null;
  asset_size?: number | null;
  asset_download_url?: string | null;
  checksums_url?: string | null;
}

/** Tauri 桌面宿主上报的完整更新状态快照 */
export interface DesktopUpdateStatus {
  current_version: string;
  releases_url: string;
  config: DesktopUpdateConfig;
  phase: DesktopUpdatePhase | string;
  message: string;
  latest_release?: DesktopReleaseInfo | null;
  downloaded_bytes: number;
  total_bytes: number;
  downloaded_file?: string | null;
  sha256_verified: boolean;
  sha256_expected?: string | null;
  last_error?: string | null;
}

/** 调用 Tauri 2 宿主命令（非桌面端返回 null） */
async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!isTauriRuntime()) return null;
  const win = window as unknown as {
    __TAURI_INTERNALS__?: {
      invoke?: <R>(command: string, payload?: Record<string, unknown>) => Promise<R>;
    };
  };
  const invoke = win.__TAURI_INTERNALS__?.invoke;
  if (typeof invoke !== "function") return null;
  try {
    return await invoke<T>(cmd, args);
  } catch {
    return null;
  }
}

/** 调用 Tauri 2 宿主命令并透传错误信息（供需要明确提示结果的交互操作使用） */
async function invokeTauriStrict<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauriRuntime()) {
    throw new Error("当前非桌面端运行环境");
  }
  const win = window as unknown as {
    __TAURI_INTERNALS__?: {
      invoke?: <R>(command: string, payload?: Record<string, unknown>) => Promise<R>;
    };
  };
  const invoke = win.__TAURI_INTERNALS__?.invoke;
  if (typeof invoke !== "function") {
    throw new Error("未检测到 Tauri 宿主通信通道");
  }
  try {
    return await invoke<T>(cmd, args);
  } catch (err) {
    throw new Error(typeof err === "string" ? err : err instanceof Error ? err.message : String(err));
  }
}

/** 获取桌面端自动更新配置与实时状态（非桌面端返回 null） */
export async function getDesktopUpdateStatus(): Promise<DesktopUpdateStatus | null> {
  return invokeTauri<DesktopUpdateStatus>("desktop_update_status");
}

/** 保存桌面端自动更新开关设置 */
export async function setDesktopUpdateConfig(
  autoUpdateEnabled: boolean
): Promise<DesktopUpdateStatus> {
  return invokeTauriStrict<DesktopUpdateStatus>("desktop_update_set_config", {
    autoUpdateEnabled,
  });
}

/** 立即向 GitHub Releases 发起一次手动版本检查 */
export async function checkDesktopUpdate(): Promise<DesktopUpdateStatus> {
  return invokeTauriStrict<DesktopUpdateStatus>("desktop_update_check");
}

/** 下载当前检出的新版本安装包并执行 SHA-256 校验 */
export async function downloadDesktopUpdate(): Promise<DesktopUpdateStatus> {
  return invokeTauriStrict<DesktopUpdateStatus>("desktop_update_download");
}

/** 取消进行中的安装包下载 */
export async function cancelDesktopUpdateDownload(): Promise<DesktopUpdateStatus | null> {
  return invokeTauri<DesktopUpdateStatus>("desktop_update_cancel_download");
}

/** 刷盘关闭受管后端并启动已校验就绪的安装向导 */
export async function installDesktopUpdate(): Promise<void> {
  await invokeTauriStrict<void>("desktop_update_install");
}

/** 设置或清除要忽略的目标版本号 */
export async function skipDesktopUpdateVersion(version: string | null): Promise<DesktopUpdateStatus> {
  return invokeTauriStrict<DesktopUpdateStatus>("desktop_update_skip_version", { version });
}

/** 使用系统默认浏览器安全打开官方 GitHub Releases 页面 */
export async function openDesktopReleasesPage(url?: string): Promise<void> {
  const safeTarget = sanitizeExternalUrl(url) ?? GITHUB_RELEASES_URL;
  if (isTauriRuntime()) {
    await invokeTauriStrict<void>("desktop_open_releases_page", {
      url: safeTarget.startsWith(GITHUB_RELEASES_URL) ? safeTarget : GITHUB_RELEASES_URL,
    });
    return;
  }
  window.open(GITHUB_RELEASES_URL, "_blank", "noopener,noreferrer");
}

/** 在 Tauri 桌面端查询宿主侧本地后端状态（Web 端返回 null） */
export async function getDesktopBackendStatus(): Promise<DesktopBackendStatus | null> {
  return invokeTauri<DesktopBackendStatus>("backend_status");
}

/** 在 Tauri 桌面端触发宿主重启本地后端服务 */
export async function restartDesktopBackend(): Promise<DesktopBackendStatus | null> {
  return invokeTauri<DesktopBackendStatus>("restart_backend");
}

/** 在 Tauri 桌面端彻底退出应用（执行刷盘并回收受管后端） */
export async function quitDesktopApp(): Promise<void> {
  await invokeTauri<void>("quit_app");
}

/** 触发无边框桌面窗口原生拖拽（支持 Windows 贴边分屏与拖顶最大化） */
export function desktopWindowStartDrag(): void {
  void invokeTauri<void>("window_start_dragging");
}

export function desktopWindowMinimize(): void {
  void invokeTauri<void>("window_minimize");
}

export async function desktopWindowToggleMaximize(): Promise<boolean | null> {
  const next = await invokeTauri<boolean>("window_toggle_maximize");
  if (typeof next === "boolean") {
    window.dispatchEvent(new CustomEvent("alphapulse:window-maximized", { detail: { maximized: next } }));
  }
  return next;
}

export async function desktopWindowIsMaximized(): Promise<boolean> {
  return Boolean(await invokeTauri<boolean>("window_is_maximized"));
}

export function desktopWindowClose(): void {
  void invokeTauri<void>("window_close");
}

const INTERACTIVE_SELECTOR =
  'button, a, input, select, textarea, [role="button"], [role="menuitem"], [data-no-drag]';

function isInteractiveEventTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  return Boolean(target.closest(INTERACTIVE_SELECTOR));
}

/** 无边框顶栏空白区左键拖拽移动窗口（自动避让按钮、输入框等交互控件） */
export function handleDesktopDragMouseDown(e: {
  button: number;
  detail: number;
  target: EventTarget | null;
}): void {
  if (!isTauriRuntime()) return;
  if (e.button !== 0 || e.detail >= 2) return;
  if (isInteractiveEventTarget(e.target)) return;
  desktopWindowStartDrag();
}

/** 无边框顶栏空白区双击切换最大化/还原 */
export function handleDesktopTitleDoubleClick(e: { target: EventTarget | null }): void {
  if (!isTauriRuntime()) return;
  if (isInteractiveEventTarget(e.target)) return;
  void desktopWindowToggleMaximize();
}

/**
 * 校验外部链接协议安全性：仅放行 http:// 与 https://，阻断 javascript:/data: 等潜在 XSS 载体。
 */
export function sanitizeExternalUrl(raw?: string | null): string | null {
  const trimmed = (raw || "").trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

/** 每个标签页使用独立会话，将业务查询快照、对话和草案绑定到同一主体。 */
export function interactionHeaders(includeKey = true): Record<string, string> {
  const key = "alphapulse.v1.interactive";
  let token = sessionStorage.getItem(key);
  if (!token) {
    const bytes = crypto.getRandomValues(new Uint8Array(24));
    token = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    sessionStorage.setItem(key, token);
  }
  const secret = getInteractionKey();
  return { "X-AP-Session": token, ...(secret && includeKey ? { "X-AP-UI-Key": secret } : {}) };
}

export function getInteractionKey() {
  return sessionStorage.getItem("alphapulse.v1.uiKey") ?? "";
}

export function setInteractionKey(value: string) {
  if (value.trim()) sessionStorage.setItem("alphapulse.v1.uiKey", value.trim());
  else sessionStorage.removeItem("alphapulse.v1.uiKey");
}

/** 公开读取可以成功，但助手仍可能缺少个人查询和审批权限。 */
export function reportAccess(response: Response) {
  const mode = response.status === 401 ? "locked" : response.headers.get("X-AP-Access");
  if (mode) window.dispatchEvent(new CustomEvent("ap-access", { detail: mode }));
}
