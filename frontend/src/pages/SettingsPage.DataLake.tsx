import { AlertTriangle, Database, Download, Lock, Upload } from "lucide-react";
import { Button, Panel, SecretInput, Select } from "../components/ui/primitives";
import { api } from "../lib/api";
import { downloadTextFile } from "../lib/exportDoc";
import { toast } from "../stores/toast";
import type { useSettingsPageState } from "./SettingsPage.state";

export function renderDataLake(state: NonNullable<ReturnType<typeof useSettingsPageState>>) {
  const {
    queryClient, busyAction, setBusyAction, settingsTab, backupPass, setBackupPass,
    restorePass, setRestorePass, restoreMode, setRestoreMode, backupFileRef, lakeHealth,
    handleLakeAction,
  } = state;
  if (settingsTab !== "data") return null;

  return (
  <>
  <Panel
    title={
      <span className="inline-flex items-center gap-1.5">
        <Database className="h-3.5 w-3.5 text-accent" />
        本地行情数据库体检与一键补齐
      </span>
    }
    meta={
      lakeHealth
        ? `完整日K覆盖(≥120日) ${lakeHealth.mature_symbols_120d} / ${lakeHealth.total_symbols} 只 (${lakeHealth.mature_ratio_pct.toFixed(1)}%)`
        : "检查中..."
    }
    actions={
      <div className="flex flex-wrap items-center gap-1.5">
        <Button
          size="sm"
          loading={busyAction === "lake-eod"}
          onClick={() => void handleLakeAction("eod")}
          title="盘后结算完成后将已核验的日线和估值快照同步至本地数据库"
        >
          同步今日收盘快照
        </Button>
        <Button
          size="sm"
          loading={busyAction === "lake-hydrate"}
          onClick={() => void handleLakeAction("hydrate")}
          title="为历史日K线不足 120 天的个股批量下载近一年日线，用于支撑选股、回测和均线计算（每次最多 80 只）"
        >
          补齐历史日K (+80只)
        </Button>
        <Button
          size="sm"
          loading={busyAction === "lake-options"}
          onClick={() => void handleLakeAction("options")}
          title="回补近 15 个交易日的 ETF 期权统计与中金所股指期货机构持仓"
        >
          补齐期权/期指(15日)
        </Button>
      </div>
    }
  >
    {lakeHealth ? (
      <div className="space-y-3 p-3.5 text-xs">
        <div className="space-y-1">
          <div className="flex items-center justify-between text-2xs text-muted">
            <span>近一年历史日K覆盖进度（满 120 个交易日即可参与选股与策略回测）</span>
            <span className="num font-semibold text-fg-strong">
              {lakeHealth.mature_symbols_120d} / {lakeHealth.total_symbols} ({lakeHealth.mature_ratio_pct.toFixed(1)}%)
            </span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-canvas">
            <div
              className="h-full rounded-full bg-accent transition-all"
              style={{ width: `${Math.max(2, Math.min(100, lakeHealth.mature_ratio_pct))}%` }}
            />
          </div>
        </div>

        {lakeHealth.gaps.length > 0 && (
          <div className="space-y-1">
            {lakeHealth.gaps.map((g, i) => (
              <div
                key={i}
                className="flex items-center gap-1.5 rounded-sm border border-warn/40 bg-warn/10 px-2.5 py-1 text-2xs text-fg"
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-warn" />
                <span>{g}</span>
              </div>
            ))}
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="dt w-full text-2xs">
            <thead>
              <tr>
                <th>数据表</th>
                <th>说明</th>
                <th className="text-right">记录行数</th>
                <th className="text-right">标的数量</th>
                <th className="text-right">覆盖周期</th>
                <th className="text-right">状态</th>
              </tr>
            </thead>
            <tbody>
              {lakeHealth.tables.map((tb) => (
                <tr key={tb.table}>
                  <td className="num font-medium text-fg-strong">{tb.table}</td>
                  <td className="text-muted">{tb.label}</td>
                  <td className="num text-right">{tb.row_count.toLocaleString("zh-CN")}</td>
                  <td className="num text-right">{tb.entity_count.toLocaleString("zh-CN")}</td>
                  <td className="num text-right text-faint">
                    {tb.earliest_date && tb.latest_date
                      ? `${tb.earliest_date} ~ ${tb.latest_date}`
                      : "—"}
                  </td>
                  <td className="text-right">
                    <span
                      className={
                        tb.status === "healthy" ? "font-medium text-ok" : "text-warn"
                      }
                    >
                      {tb.status === "healthy" ? "正常" : "待同步"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    ) : (
      <div className="p-4 text-xs text-faint">正在扫描 DuckDB 数据湖 12 张核心表...</div>
    )}
  </Panel>

  {/* 本地隐私数据端到端加密备份与一键还原 */}
  <Panel
    title={
      <span className="inline-flex items-center gap-1.5">
        <Lock className="h-3.5 w-3.5 text-accent" />
        本地隐私数据加密备份与还原（PBKDF2 + AES-256-GCM）
      </span>
    }
    meta="涵盖自选及动态分组、模拟账本与本金、日志和复盘、策略与回测摘要、预警、作战计划、黑名单、席位标签及联盯分组。排除接口密钥、通知凭据和审批会话。"
  >
    <div className="grid grid-cols-1 gap-4 p-3.5 text-xs md:grid-cols-2">
      <div className="space-y-2.5 rounded-sm border border-line bg-canvas p-3">
        <div className="font-medium text-fg-strong">导出加密备份包 (.apbak)</div>
        <p className="text-2xs leading-relaxed text-muted">
          设置不少于 6 位的加密口令，系统将在本地完成 AES-256-GCM 认证加密并下载 `.apbak` 文件，适合跨电脑迁移或云盘防泄露存档。
        </p>
        <div className="flex items-center gap-2">
          <SecretInput
            value={backupPass}
            onChange={(e) => setBackupPass(e.target.value)}
            placeholder="设置加密备份口令（至少 6 位）"
            className="flex-1"
          />
          <Button
            size="sm"
            variant="primary"
            loading={busyAction === "backup-export"}
            onClick={async () => {
              if (backupPass.trim().length < 6) {
                toast.error("请输入至少 6 位加密口令");
                return;
              }
              setBusyAction("backup-export");
              try {
                const res = await api.exportEncryptedBackup(backupPass);
                downloadTextFile(res.content, res.filename, "application/json;charset=utf-8");
                const total = Object.values(res.counts).reduce((a, b) => a + b, 0);
                toast.ok(`已导出加密备份 ${res.filename}（共 ${total} 条私有记录）`);
                setBackupPass("");
              } catch (err) {
                toast.error((err as Error).message || "导出加密备份失败");
              } finally {
                setBusyAction("");
              }
            }}
          >
            <Download className="h-3.5 w-3.5" />
            加密导出
          </Button>
        </div>
      </div>

      <div className="space-y-2.5 rounded-sm border border-line bg-canvas p-3">
        <div className="font-medium text-fg-strong">从 .apbak 文件解密还原</div>
        <p className="text-2xs leading-relaxed text-muted">
          选择此前导出的 `.apbak` 文件并输入对应口令，支持「幂等合并（推荐，不覆盖现有记录）」或「清空覆盖还原」。
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <SecretInput
            value={restorePass}
            onChange={(e) => setRestorePass(e.target.value)}
            placeholder="输入解密口令"
            className="min-w-[140px] flex-1"
          />
          <Select
            controlSize="sm"
            value={restoreMode}
            onChange={(e) => setRestoreMode(e.target.value as "merge" | "replace")}
          >
            <option value="merge">幂等合并（推荐）</option>
            <option value="replace">覆盖重建</option>
          </Select>
          <input
            ref={backupFileRef}
            type="file"
            accept=".apbak,.json"
            className="hidden"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (!file) return;
              if (restorePass.trim().length < 6) {
                toast.error("请先输入至少 6 位解密口令再选择备份文件");
                return;
              }
              setBusyAction("backup-restore");
              try {
                const text = await file.text();
                const res = await api.restoreEncryptedBackup({
                  raw_text: text,
                  passphrase: restorePass,
                  mode: restoreMode,
                });
                toast.ok(`加密备份还原成功（${res.mode} 模式，新增恢复 ${res.total_records_added} 条记录）`);
                setRestorePass("");
                void queryClient.invalidateQueries();
              } catch (err) {
                toast.error((err as Error).message || "解密或还原失败");
              } finally {
                setBusyAction("");
              }
            }}
          />
          <Button
            size="sm"
            variant="primary"
            loading={busyAction === "backup-restore"}
            onClick={() => {
              if (restorePass.trim().length < 6) {
                toast.error("请先输入至少 6 位解密口令");
                return;
              }
              backupFileRef.current?.click();
            }}
          >
            <Upload className="h-3.5 w-3.5" />
            选择 .apbak 还原
          </Button>
        </div>
      </div>
    </div>
  </Panel>
  </>
  );
}
