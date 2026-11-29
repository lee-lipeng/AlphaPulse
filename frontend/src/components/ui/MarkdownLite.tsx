/**
 * 轻量 Markdown 渲染器（不依赖第三方库、不使用 innerHTML）。
 *
 * 覆盖大模型输出常见语法：标题、粗体、行内代码、无序/有序列表、引用、分隔线与简单表格。
 */

import { Fragment, type ReactNode } from "react";

function renderInline(text: string, keyBase: string): ReactNode[] {
  return text
    .split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
    .filter(Boolean)
    .map((seg, i) => {
      const key = `${keyBase}-${i}`;
      if (seg.length > 4 && seg.startsWith("**") && seg.endsWith("**")) {
        return (
          <strong key={key} className="font-semibold text-fg-strong">
            {seg.slice(2, -2)}
          </strong>
        );
      }
      if (seg.length > 2 && seg.startsWith("`") && seg.endsWith("`")) {
        return (
          <code key={key} className="num rounded-[2px] bg-raised px-1 text-xs text-fg-strong">
            {seg.slice(1, -1)}
          </code>
        );
      }
      return <Fragment key={key}>{seg}</Fragment>;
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
                      className="border-b border-line-strong px-2 py-1 text-left font-normal whitespace-nowrap text-muted"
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
