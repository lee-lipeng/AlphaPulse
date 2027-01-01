import { useEffect, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { KeyRound, X } from "lucide-react";
import { discardQueryCache } from "../../lib/apiClient";
import {
  buildApiUrl, getExternalApiKey, getInteractionKey, interactionHeaders,
  reportAccess, setExternalApiKey, setInteractionKey,
} from "../../lib/env";
import { refreshMarketConnection } from "../../stores/marketSocket";
import { toast } from "../../stores/toast";
import { Button, SecretInput } from "../ui/primitives";

export function AccessForm() {
  const client = useQueryClient();
  const [api, setApi] = useState(getExternalApiKey);
  const [ui, setUi] = useState(getInteractionKey);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function refresh() {
    discardQueryCache();
    refreshMarketConnection();
    await client.cancelQueries();
    client.removeQueries({ type: "inactive" });
    void client.invalidateQueries();
  }

  async function verify(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(buildApiUrl("/api/v1/actions"), {
        cache: "no-store", redirect: "error", signal: AbortSignal.timeout(10000),
        headers: {
          ...interactionHeaders(false),
          ...(api.trim() ? { "X-API-Key": api.trim() } : {}),
          ...(ui.trim() ? { "X-AP-UI-Key": ui.trim() } : {}),
        },
      });
      if (response.status === 401) throw new Error("API 密钥校验失败，请核对服务端配置。");
      if (response.status === 403) {
        throw new Error("请核对页面来源和交互密钥。远程或反代服务需配置独立的 ALPHAPULSE_UI_KEY。");
      }
      if (!response.ok || response.headers.get("X-AP-Access") !== "interactive") {
        throw new Error("暂时无法验证工作台权限，请检查服务状态。");
      }
      setExternalApiKey(api);
      setInteractionKey(ui);
      reportAccess(response);
      await refresh();
      toast.ok("访问已验证，正在刷新工作台");
    } catch (err) {
      setError(err instanceof Error ? err.message : "密钥校验失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={verify} className="flex flex-wrap items-end gap-3 p-3.5 text-xs">
      <label className="grid min-w-0 flex-1 basis-56 gap-1.5">
        API 密钥
        <SecretInput aria-label="API 密钥" autoComplete="off" value={api}
          onChange={e => setApi(e.target.value)} placeholder="未设置外部密钥可留空" />
      </label>
      <label className="grid min-w-0 flex-1 basis-56 gap-1.5">
        交互密钥
        <SecretInput aria-label="交互密钥" autoComplete="off" value={ui}
          onChange={e => setUi(e.target.value)} placeholder="仅当前标签页有效" />
      </label>
      <div className="flex gap-1">
        <Button type="submit" variant="primary" size="sm" disabled={busy}>{busy ? "验证中…" : "验证并保存"}</Button>
        <Button type="button" size="sm" disabled={busy} onClick={() => {
          setApi("");
          setUi("");
          setError("");
          setExternalApiKey("");
          setInteractionKey("");
          void refresh();
        }}>清除</Button>
      </div>
      {error && <p role="alert" className="w-full text-danger">{error}</p>}
    </form>
  );
}

export function AccessPrompt() {
  const [mode, setMode] = useState("");
  const [open, setOpen] = useState(false);
  useEffect(() => {
    function update(event: Event) {
      const next = (event as CustomEvent<string>).detail;
      setMode(next);
      if (next === "interactive") setOpen(false);
    }
    window.addEventListener("ap-access", update);
    return () => window.removeEventListener("ap-access", update);
  }, []);
  if (mode !== "locked" && mode !== "public") return null;
  return (
    <aside className="panel fixed bottom-9 right-3 z-[95] max-w-[calc(100vw-1.5rem)] shadow-xl" aria-label="工作台授权">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 p-3 text-xs text-accent">
        <KeyRound className="h-4 w-4 shrink-0" />
        {mode === "locked" ? "连接工作台需验证访问密钥" : "助手仅可查询公开数据，点此验证交互权限"}
        {open && <X className="ml-auto h-4 w-4" />}
      </button>
      {open && <div className="w-[360px] max-w-full border-t border-line">
        <p className="px-3.5 pt-3 text-xs text-muted">API 密钥保存在当前浏览器。交互密钥用于个人数据、任务和审批，请勿粘贴到对话框。</p>
        <AccessForm />
      </div>}
    </aside>
  );
}
