/**
 * 桌面端程序自动更新全局状态中心（仅在 Tauri 桌面端激活）：
 * - 实时接收宿主派发的 `alphapulse:update-state` CustomEvent，跨页面同步检查/下载进度与配置；
 * - 提供开关切换、手动检查、后台下载、取消下载、忽略版本、安全安装重启及跳转 GitHub Releases 动作。
 */

import { create } from "zustand";
import {
  cancelDesktopUpdateDownload,
  checkDesktopUpdate,
  downloadDesktopUpdate,
  getDesktopUpdateStatus,
  installDesktopUpdate,
  isTauriRuntime,
  openDesktopReleasesPage,
  setDesktopUpdateConfig,
  skipDesktopUpdateVersion,
  type DesktopUpdateStatus,
} from "../lib/env";
import { toast } from "./toast";

interface DesktopUpdaterStore {
  status: DesktopUpdateStatus | null;
  loaded: boolean;
  busyConfig: boolean;
  installing: boolean;
  refreshStatus: () => Promise<void>;
  applyEventStatus: (next: DesktopUpdateStatus) => void;
  setAutoUpdate: (enabled: boolean) => Promise<void>;
  setAutoDownload: (autoDownload: boolean) => Promise<void>;
  checkNow: () => Promise<void>;
  downloadNow: () => Promise<void>;
  cancelDownload: () => Promise<void>;
  installNow: () => Promise<void>;
  skipVersion: (version: string | null) => Promise<void>;
  openReleases: (url?: string) => Promise<void>;
}

export const useDesktopUpdater = create<DesktopUpdaterStore>((set, get) => ({
  status: null,
  loaded: false,
  busyConfig: false,
  installing: false,

  refreshStatus: async () => {
    if (!isTauriRuntime()) return;
    const status = await getDesktopUpdateStatus();
    if (status) {
      set({ status, loaded: true });
    } else {
      set({ loaded: true });
    }
  },

  applyEventStatus: (next) => {
    set({
      status: next,
      loaded: true,
      installing: next.phase === "installing",
    });
  },

  setAutoUpdate: async (enabled) => {
    if (get().busyConfig) return;
    set({ busyConfig: true });
    try {
      const autoDownload = get().status?.config.auto_download ?? true;
      const next = await setDesktopUpdateConfig(enabled, autoDownload);
      set({ status: next, loaded: true });
      toast.ok(
        enabled
          ? "已开启桌面端程序自动更新，正在检查 GitHub Releases 最新版本"
          : "已关闭桌面端程序自动更新（仍可随时手动检查）",
        { durationMs: 2600 }
      );
    } catch (err) {
      toast.error((err as Error).message || "保存自动更新设置失败");
    } finally {
      set({ busyConfig: false });
    }
  },

  setAutoDownload: async (autoDownload) => {
    if (get().busyConfig) return;
    set({ busyConfig: true });
    try {
      const enabled = get().status?.config.auto_update_enabled ?? false;
      const next = await setDesktopUpdateConfig(enabled, autoDownload);
      set({ status: next, loaded: true });
      toast.ok(
        autoDownload ? "已切换为「自动下载并提示安装」" : "已切换为「仅检查并提醒」",
        { durationMs: 2000 }
      );
    } catch (err) {
      toast.error((err as Error).message || "更新下载策略失败");
    } finally {
      set({ busyConfig: false });
    }
  },

  checkNow: async () => {
    try {
      const next = await checkDesktopUpdate();
      set({ status: next, loaded: true });
      if (next.phase === "up_to_date") {
        toast.ok(`当前已是最新版本 v${next.current_version}`, { durationMs: 2400 });
      } else if (next.phase === "available" && next.latest_release) {
        toast.info(`发现新版本 v${next.latest_release.version}`, { durationMs: 3200 });
      } else if (next.phase === "ready" && next.latest_release) {
        toast.ok(`新版本 v${next.latest_release.version} 安装包已就绪`, { durationMs: 3200 });
      } else if (next.phase === "error") {
        toast.error(next.last_error || next.message || "检查更新失败");
      }
    } catch (err) {
      toast.error((err as Error).message || "检查更新失败");
    }
  },

  downloadNow: async () => {
    try {
      const next = await downloadDesktopUpdate();
      set({ status: next, loaded: true });
      if (next.phase === "ready" && next.latest_release) {
        toast.ok(`新版本 v${next.latest_release.version} 下载并校验完成，可点击安装重启`, {
          durationMs: 4000,
        });
      } else if (next.phase === "error") {
        toast.error(next.last_error || next.message || "下载更新包失败");
      }
    } catch (err) {
      toast.error((err as Error).message || "下载更新包失败");
    }
  },

  cancelDownload: async () => {
    const next = await cancelDesktopUpdateDownload();
    if (next) {
      set({ status: next, loaded: true });
    }
    toast.info("正在取消下载…", { durationMs: 1800 });
  },

  installNow: async () => {
    if (get().installing) return;
    set({ installing: true });
    try {
      await installDesktopUpdate();
    } catch (err) {
      set({ installing: false });
      toast.error((err as Error).message || "启动更新安装程序失败");
    }
  },

  skipVersion: async (version) => {
    try {
      const next = await skipDesktopUpdateVersion(version);
      set({ status: next, loaded: true });
      toast.info(version ? `已忽略版本 v${version}` : "已恢复提醒该版本", { durationMs: 2200 });
    } catch (err) {
      toast.error((err as Error).message || "更新忽略版本设置失败");
    }
  },

  openReleases: async (url) => {
    try {
      await openDesktopReleasesPage(url);
    } catch (err) {
      toast.error((err as Error).message || "无法打开 GitHub Releases 页面");
    }
  },
}));
