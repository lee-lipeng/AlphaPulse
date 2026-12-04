/**
 * 本地离线文档导出工具：支持一键导出 Markdown (.md) 与打印友好独立 HTML (.html) 研报/复盘，
 * 以及兼容 Windows GBK/UTF-8 券商导出的文件 Base64 读取。
 */

import type { AgentReportEvent, DailyReviewResponse, DebateDossierMeta } from "../types/market";

export function downloadTextFile(
  content: string,
  filename: string,
  mime = "text/plain;charset=utf-8"
): void {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = typeof reader.result === "string" ? reader.result : "";
      const commaIdx = res.indexOf(",");
      resolve(commaIdx >= 0 ? res.slice(commaIdx + 1) : res);
    };
    reader.onerror = () => reject(reader.error || new Error("读取本地文件失败"));
    reader.readAsDataURL(file);
  });
}

function escapeHtml(raw: string): string {
  return raw
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderInlineMd(raw: string): string {
  let s = escapeHtml(raw);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  return s;
}

/** 将轻量 Markdown 转为排版清晰的独立打印友好 HTML 文档。 */
export function markdownToStandaloneHtml(title: string, markdown: string): string {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const out: string[] = [];
  let inList = false;
  let inCode = false;

  const closeList = () => {
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
  };

  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      closeList();
      if (!inCode) {
        out.push("<pre><code>");
        inCode = true;
      } else {
        out.push("</code></pre>");
        inCode = false;
      }
      continue;
    }
    if (inCode) {
      out.push(escapeHtml(line));
      continue;
    }
    const trimmed = line.trim();
    if (!trimmed) {
      closeList();
      continue;
    }
    if (trimmed.startsWith("### ")) {
      closeList();
      out.push(`<h3>${renderInlineMd(trimmed.slice(4))}</h3>`);
    } else if (trimmed.startsWith("## ")) {
      closeList();
      out.push(`<h2>${renderInlineMd(trimmed.slice(3))}</h2>`);
    } else if (trimmed.startsWith("# ")) {
      closeList();
      out.push(`<h1>${renderInlineMd(trimmed.slice(2))}</h1>`);
    } else if (trimmed.startsWith("> ")) {
      closeList();
      out.push(`<blockquote>${renderInlineMd(trimmed.slice(2))}</blockquote>`);
    } else if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      out.push(`<li>${renderInlineMd(trimmed.slice(2))}</li>`);
    } else if (trimmed === "---") {
      closeList();
      out.push("<hr />");
    } else {
      closeList();
      out.push(`<p>${renderInlineMd(trimmed)}</p>`);
    }
  }
  closeList();
  if (inCode) out.push("</code></pre>");

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>${escapeHtml(title)}</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; color: #18181b; background: #fafafa; margin: 0; padding: 32px 20px; line-height: 1.75; }
  main { max-width: 860px; margin: 0 auto; background: #fff; border: 1px solid #e4e4e7; border-radius: 6px; padding: 32px 36px; box-shadow: 0 2px 10px rgba(0,0,0,0.03); }
  h1 { font-size: 22px; border-bottom: 2px solid #18181b; padding-bottom: 10px; margin-top: 0; }
  h2 { font-size: 16px; margin-top: 26px; border-left: 3px solid #2563eb; padding-left: 10px; color: #0f172a; }
  h3 { font-size: 14px; margin-top: 18px; color: #334155; }
  p, li { font-size: 13.5px; color: #27272a; }
  ul { padding-left: 20px; }
  blockquote { margin: 12px 0; padding: 8px 14px; border-left: 3px solid #94a3b8; background: #f8fafc; color: #475569; font-size: 13px; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12.5px; background: #f1f5f9; padding: 1px 5px; border-radius: 3px; }
  pre { background: #0f172a; color: #e2e8f0; padding: 12px 14px; border-radius: 4px; overflow-x: auto; }
  pre code { background: transparent; color: inherit; padding: 0; }
  hr { border: none; border-top: 1px solid #e4e4e7; margin: 20px 0; }
  footer { margin-top: 28px; padding-top: 12px; border-top: 1px solid #e4e4e7; font-size: 12px; color: #71717a; }
  @media print { body { background: #fff; padding: 0; } main { border: none; box-shadow: none; padding: 0; } }
</style>
</head>
<body>
<main>
${out.join("\n")}
<footer>由 AlphaPulse 本地投研工作台导出 · 仅供投研辅助分析，不构成投资建议</footer>
</main>
</body>
</html>`;
}

export function buildAiDebateMarkdown(
  dossier: DebateDossierMeta | null,
  reports: AgentReportEvent[]
): string {
  const header = dossier
    ? `# ${dossier.name} (${dossier.symbol}) 多智能体投研辩论报告\n\n` +
      `> 现价: ${dossier.price} (${dossier.pct_chg >= 0 ? "+" : ""}${dossier.pct_chg}%) | 左侧低吸分: ${dossier.left_score.toFixed(1)} | 右侧动量分: ${dossier.right_score.toFixed(1)} | 大盘情绪: ${dossier.sentiment_stage} (${dossier.sentiment_score})\n`
    : `# AlphaPulse 多智能体投研辩论报告\n`;
  const sections = reports.map(
    (r) => `\n## ${r.role_name} (${r.mode === "llm" ? "大模型推演" : "确定性量化"})\n\n${r.content.trim()}\n`
  );
  return `${header}${sections.join("\n---\n")}\n`;
}

export function buildDailyReviewMarkdown(
  data: DailyReviewResponse,
  aiText: string,
  personalNote: string
): string {
  const s = data.sentiment;
  const liq = data.liquidity;
  const lines: string[] = [
    `# AlphaPulse 每日复盘报告 (${data.trade_date})`,
    "",
  ];
  if (s) {
    lines.push("## 1. 情绪周期与市场水位");
    lines.push(`- 情绪阶段：**${s.stage}**（情绪分 ${s.score}）`);
    lines.push(`- 最高连板：${s.max_continuous_board}板 | 涨停/跌停：${s.limit_up_count} / ${s.limit_down_count}`);
    lines.push(`- 昨日涨停溢价：${s.prev_zt_premium >= 0 ? "+" : ""}${s.prev_zt_premium}% | 炸板率：${s.broken_board_rate}%`);
    if (liq) {
      const amtYi = (liq.current_total_amount / 1e8).toFixed(0);
      const vsPrev =
        liq.vs_prev_day_pct != null
          ? `（较前日 ${liq.vs_prev_day_pct >= 0 ? "+" : ""}${liq.vs_prev_day_pct.toFixed(1)}%）`
          : "";
      lines.push(`- 全市场成交额：${amtYi} 亿${vsPrev}`);
    }
    lines.push(`- 仓位纪律建议：${s.position_advice}`);
    lines.push("");
  }
  if (data.next_day_watch_pool?.length) {
    lines.push("## 2. 次日竞价锚定观察池");
    for (const w of data.next_day_watch_pool) {
      lines.push(`- **${w.name} (${w.symbol})** [${w.theme} · ${w.role}] 现价 ${w.price} (${w.pct_chg >= 0 ? "+" : ""}${w.pct_chg}%) — ${w.anchor_rule}`);
    }
    lines.push("");
  }
  if (aiText.trim()) {
    lines.push("## 3. AI 盘后复盘摘要");
    lines.push(aiText.trim());
    lines.push("");
  }
  if (personalNote.trim()) {
    lines.push("## 4. 个人复盘手记");
    lines.push(personalNote.trim());
    lines.push("");
  }
  if (data.journals?.length) {
    lines.push("## 5. 当日交易日志与错题归因");
    for (const j of data.journals) {
      const pnl = j.pnl_pct != null ? ` | 盈亏 ${j.pnl_pct >= 0 ? "+" : ""}${j.pnl_pct}%` : "";
      lines.push(`- **${j.symbol}** [${j.direction} · ${j.mistake_tag}${pnl}] 反思：${j.reflection || "—"} | 次日计划：${j.next_plan || "—"}`);
    }
    lines.push("");
  }
  return lines.join("\n");
}
