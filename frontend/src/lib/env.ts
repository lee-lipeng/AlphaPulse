/**
 * 前端运行环境与 API 端点隔离层（Web / Nginx 反向代理 / Tauri 2.x 桌面端通用）。
 *
 * - Web 开发态 / Nginx 生产代理：默认走同源相对路径（开发态由 Vite proxy 转发至 127.0.0.1:18000）；
 * - Tauri 桌面端打包态（tauri://localhost 或 http://tauri.localhost）：未显式指定 VITE_API_BASE_URL 时，
 *   自动直连桌面宿主托管的本地后端 http://127.0.0.1:18000；
 * - 独立分离部署：通过 VITE_API_BASE_URL 覆盖为任意后端基址。
 */

const DEFAULT_DESKTOP_API_BASE = "http://127.0.0.1:18000";
const EXTERNAL_API_KEY_STORAGE_KEY = "alphapulse.external_api_key";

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
