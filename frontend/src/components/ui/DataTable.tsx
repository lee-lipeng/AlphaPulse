import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

interface DataTableProps<T> {
  rows: readonly T[];
  header: ReactNode;
  empty: ReactNode;
  columns: number;
  rowHeight: number;
  renderRow: (row: T, index: number) => ReactNode;
}

/** 固定行高的长表格只挂载可视行及相邻缓冲区，排序与选择仍基于完整数据。 */
export function DataTable<T>({ rows, header, empty, columns, rowHeight, renderRow }: DataTableProps<T>) {
  const viewport = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const [height, setHeight] = useState(640);
  const virtual = rows.length > 60;
  const start = virtual ? Math.max(0, Math.min(rows.length - 1, Math.floor(top / rowHeight)) - 8) : 0;
  const end = virtual ? Math.min(rows.length, start + Math.ceil(height / rowHeight) + 18) : rows.length;

  useLayoutEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setHeight(el.clientHeight));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (viewport.current) viewport.current.scrollTop = 0;
    setTop(0);
  }, [rows]);

  const spacer = (count: number) => count > 0 && (
    <tr aria-hidden="true"><td colSpan={columns} style={{ height: count * rowHeight, padding: 0, border: 0 }} /></tr>
  );

  return (
    <div ref={viewport} className="overflow-auto" style={{ maxHeight: virtual ? "65vh" : undefined, overflowAnchor: "none" }}
      onScroll={(event) => setTop(event.currentTarget.scrollTop)}
      onKeyDown={(event) => {
        if (!(event.target instanceof HTMLTableRowElement)) return;
        const delta = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
        if (!delta) return;
        event.preventDefault();
        const sibling = delta === 1 ? event.target.nextElementSibling : event.target.previousElementSibling;
        if (sibling instanceof HTMLTableRowElement && !sibling.hasAttribute("aria-hidden")) {
          sibling.focus();
          sibling.scrollIntoView({ block: "nearest" });
        }
      }}
    >
      <table className="dt" aria-rowcount={rows.length + 1}>
        <thead className="sticky top-0 z-10 bg-panel">{header}</thead>
        <tbody>
          {rows.length === 0 && empty}
          {spacer(start)}
          {rows.slice(start, end).map((row, i) => renderRow(row, start + i))}
          {spacer(rows.length - end)}
        </tbody>
      </table>
    </div>
  );
}
