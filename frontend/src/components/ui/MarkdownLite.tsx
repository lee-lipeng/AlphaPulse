/**
 * 轻量交互式 Markdown 渲染器（不依赖第三方库、不使用 innerHTML）：
 * - 覆盖标题、粗体、行内代码、多行 fenced 代码块、表格、引用、分隔线与列表；
 * - 自动识别正文中的 A 股标准代码（如 600519.SH / 300750.SZ / 510300.SH），
 *   渲染为可点击标的胶囊，点击即呼出个股速览浮窗，让 AI 回答成为可执行的交易副驾驶。
 */

import { Fragment, type ReactNode } from "react";
import { useQuickPeek } from "../../stores/quickPeek";

const TICKER_INLINE_RE = /\b((?:00|30|60|68|51|56|58|15|16|39|43|83|87|88|89|92)\d{4}\.(?:SH|SZ|BJ))\b/gi;

function renderTextWithTickers(text: string, keyBase: string): ReactNode[] {
  const parts = text.split(TICKER_INLINE_RE);
  if (parts.length === 1) return [text];
  return parts.map((part, idx) => {
    if (idx % 2 === 1) {
      const std = part.toUpperCase();
      return (
        <button
          key={`${keyBase}-tk-${idx}`}
          type="button"
          onClick={() => useQuickPeek.getState().openPeek(std)}
          title={`点击速览 ${std} 分时与日 K`}
          className="num mx-0.5 inline-flex items-center rounded-[var(--radius-xs)] border border-accent/40 bg-accent-deep/70 px-1.5 py-0 text-xs font-medium text-accent-strong transition-colors hover:border-accent hover:bg-accent-soft"
        >
          {std}
        </button>
      );
    }
    return part ? <Fragment key={`${keyBase}-tx-${idx}`}>{part}</Fragment> : null;
  });
}

function renderInline(text: string, keyBase: string): ReactNode[] {
  return text
    .split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^\s*](?:[^*\n]*[^\s*])?\*)/g)
    .filter(Boolean)
    .map((seg, i) => {
      const key = `${keyBase}-${i}`;
      if (seg.length > 4 && seg.startsWith("**") && seg.endsWith("**")) {
        return (
          <strong key={key} className="font-semibold text-fg-strong">
            {renderTextWithTickers(seg.slice(2, -2), key)}
          </strong>
        );
      }
      if (seg.length > 2 && seg.startsWith("*") && seg.endsWith("*") && !seg.startsWith("**")) {
        return (
          <em key={key} className="italic text-muted">
            {renderTextWithTickers(seg.slice(1, -1), key)}
          </em>
        );
      }
      if (seg.length > 2 && seg.startsWith("`") && seg.endsWith("`")) {
        const inner = seg.slice(1, -1);
        if (/^(?:00|30|60|68|51|56|58|15|16|39|43|83|87|88|89|92)\d{4}\.(?:SH|SZ|BJ)$/i.test(inner)) {
          const std = inner.toUpperCase();
          return (
            <button
              key={key}
              type="button"
              onClick={() => useQuickPeek.getState().openPeek(std)}
              title={`点击速览 ${std} 分时与日 K`}
              className="num mx-0.5 inline-flex items-center rounded-[var(--radius-xs)] border border-accent/40 bg-accent-deep/70 px-1.5 py-0 text-xs font-medium text-accent-strong transition-colors hover:border-accent hover:bg-accent-soft"
            >
              {std}
            </button>
          );
        }
        return (
          <code key={key} className="num rounded-[var(--radius-xs)] bg-surface px-1.5 py-0.5 text-xs text-fg-strong">
            {inner}
          </code>
        );
      }
      return <Fragment key={key}>{renderTextWithTickers(seg, key)}</Fragment>;
    });
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((cell) => cell.trim());
}

export function MarkdownLite({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i].trimEnd();
    const trimmed = line.trim();
    const key = `b${i}`;

    if (!trimmed) {
      blocks.push(<div key={key} className="h-1.5" />);
      i += 1;
      continue;
    }

    // Fenced 代码块支持
    if (trimmed.startsWith("```")) {
      const lang = trimmed.slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push(
        <div
          key={key}
          className="my-2 overflow-x-auto rounded-[var(--radius-sm)] border border-line bg-canvas"
        >
          {lang && (
            <div className="border-b border-line bg-surface/60 px-2.5 py-1 text-2xs text-faint">
              {lang}
            </div>
          )}
          <pre className="num p-2.5 text-xs leading-relaxed text-fg">
            <code>{codeLines.join("\n")}</code>
          </pre>
        </div>
      );
      continue;
    }

    if (trimmed.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const cells = splitTableRow(lines[i]);
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) rows.push(cells);
        i += 1;
      }
      const [head, ...body] = rows;
      if (head) {
        blocks.push(
          <div key={key} className="my-2 overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr>
                  {head.map((c, ci) => (
                    <th
                      key={ci}
                      className="border-b border-line-strong px-2 py-1 text-left font-medium whitespace-nowrap text-muted"
                    >
                      {renderInline(c, `${key}h${ci}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {body.map((row, ri) => (
                  <tr key={ri}>
                    {row.map((c, ci) => (
                      <td key={ci} className="border-b border-line px-2 py-1 align-top">
                        {renderInline(c, `${key}r${ri}c${ci}`)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      }
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(trimmed);
    if (heading) {
      const level = heading[1].length;
      blocks.push(
        <div
          key={key}
          className={`mt-3 mb-0.5 font-semibold text-fg-strong ${level <= 2 ? "text-md" : "text-base"}`}
        >
          {renderInline(heading[2], key)}
        </div>
      );
      i += 1;
      continue;
    }

    if (/^([-*_])\1{2,}$/.test(trimmed)) {
      blocks.push(<hr key={key} className="my-2.5 border-line" />);
      i += 1;
      continue;
    }

    const quote = /^>\s?(.*)$/.exec(trimmed);
    if (quote) {
      blocks.push(
        <div key={key} className="border-l-2 border-line-strong pl-3 text-muted">
          {renderInline(quote[1], key)}
        </div>
      );
      i += 1;
      continue;
    }

    const bullet = /^(\s*)[-*•]\s+(.*)$/.exec(line);
    if (bullet) {
      const depth = Math.min(3, Math.floor(bullet[1].length / 2));
      blocks.push(
        <div key={key} className="flex gap-2" style={{ paddingLeft: depth * 14 }}>
          <span className="shrink-0 text-faint">–</span>
          <span className="min-w-0 flex-1">{renderInline(bullet[2], key)}</span>
        </div>
      );
      i += 1;
      continue;
    }

    const ordered = /^(\s*)(\d+)[.)、]\s+(.*)$/.exec(line);
    if (ordered) {
      const depth = Math.min(3, Math.floor(ordered[1].length / 2));
      blocks.push(
        <div key={key} className="flex gap-2" style={{ paddingLeft: depth * 14 }}>
          <span className="num shrink-0 text-faint">{ordered[2]}.</span>
          <span className="min-w-0 flex-1">{renderInline(ordered[3], key)}</span>
        </div>
      );
      i += 1;
      continue;
    }

    blocks.push(<p key={key}>{renderInline(trimmed, key)}</p>);
    i += 1;
  }

  return <div className="space-y-1">{blocks}</div>;
}
