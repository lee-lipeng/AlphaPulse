/**
 * 前端运行环境与 API 端点隔离层（Web / Nginx 反向代理 / Tauri 2.x 桌面端通用）。
 *
 * - Web 开发态 / Nginx 生产代理：默认走同源相对路径（开发态由 Vite proxy 转发至 127.0.0.1:18000）；
 * - Tauri 桌面端打包态（tauri://localhost 或 http://tauri.localhost）：未显式指定 VITE_API_BASE_URL 时，
 *   自动直连桌面宿主托管的本地后端 http://127.0.0.1:18000；
 * - 独立分离部署：通过 VITE_API_BASE_URL 覆盖为任意后端基址。
 */

const DEFAULT_DESKTOP_API_BASE = "http://127.0.0.1:18000";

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
  // Tauri 生产打包态运行于 tauri://localhost 或 http(s)://tauri.localhost，需直连本地后端端口
  if (
    typeof window !== "undefined" &&
    (window.location.protocol === "tauri:" || window.location.hostname === "tauri.localhost")
  ) {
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
