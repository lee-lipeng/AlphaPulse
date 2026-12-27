/**
 * 全局键盘快捷键参考面板（快捷键 ? 唤起）。
 */

import { useRef } from "react";
import { X } from "lucide-react";
import { useFocusTrap, useOverlayDismiss } from "../../stores/overlayStack";
import { Kbd } from "../ui/Tooltip";
import type { NavGroup } from "./navConfig";

interface Props {
  open: boolean;
  onClose: () => void;
  navGroups: NavGroup[];
}

const GLOBAL_SHORTCUTS: Array<{ keys: string[]; desc: string }> = [
  { keys: ["Ctrl+K"], desc: "打开统一命令、证券检索与 AI 问答" },
  { keys: ["Ctrl+J"], desc: "停靠 / 收起右侧 AI 助手" },
  { keys: ["["], desc: "显示 / 隐藏底部实时行情脉冲带" },
  { keys: ["]"], desc: "展开 / 收起右侧快捷盯盘窄栏" },
  { keys: ["Alt+1~5"], desc: "切换当前复合工作台的子标签页" },
  { keys: ["Alt+[", "Alt+]"], desc: "个股分析页按自选/最近顺序上下切票" },
  { keys: ["右键标的"], desc: "唤起 Fey 全局标的快捷上下文菜单" },
  { keys: ["R"], desc: "立即刷新当前工作台数据" },
  { keys: ["?"], desc: "打开 / 关闭快捷键帮助面板" },
  { keys: ["Ctrl+S"], desc: "保存当前复盘手记或配置表单" },
  { keys: ["Space"], desc: "聚焦行情行时打开标的极速预览" },
  { keys: ["↑", "↓", "Enter"], desc: "在数据表格行间移动焦点并打开标的" },
  { keys: ["Esc"], desc: "关闭当前最上层浮层或取消 G 序列" },
];

export function ShortcutHelpModal({ open, onClose, navGroups }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  useOverlayDismiss("shortcut-help", open, onClose);
  useFocusTrap(ref, open);

  if (!open) return null;

  return (
    <div
      style={{ zIndex: "var(--z-modal)" }}
      className="fixed inset-0 flex items-center justify-center bg-black/70 p-4"
      onClick={onClose}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-label="键盘快捷键一览"
        className="overlay-surface animate-overlay-in w-full max-w-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
          <span className="text-base font-semibold text-fg-strong">终端键盘快捷键一览</span>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭快捷键帮助"
            className="p-0.5 text-faint transition-colors hover:text-fg-strong"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid grid-cols-1 gap-4 p-4 md:grid-cols-2">
          <div className="space-y-2">
            <div className="text-xs font-semibold text-accent">全局控制与表格交互</div>
            <div className="divide-y divide-line rounded-sm border border-line bg-panel px-3">
              {GLOBAL_SHORTCUTS.map((item) => (
                <div
                  key={item.desc}
                  className="flex items-center justify-between gap-2 py-2 text-xs"
                >
                  <span className="text-fg">{item.desc}</span>
                  <span className="inline-flex shrink-0 items-center gap-1">
                    {item.keys.map((k) => (
                      <Kbd key={k}>{k}</Kbd>
                    ))}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-2">
            <div className="text-xs font-semibold text-accent">
              G 序列模块秒跳（先按 G，再按模块键）
            </div>
            <div className="divide-y divide-line rounded-sm border border-line bg-panel px-3">
              {navGroups
                .flatMap((g) => g.items)
                .map((nav) => (
                  <div
                    key={nav.id}
                    className="flex items-center justify-between gap-2 py-1.5 text-xs"
                  >
                    <span className="text-fg">{nav.label}</span>
                    <span className="inline-flex items-center gap-1">
                      <Kbd>G</Kbd>
                      <span className="text-2xs text-faint">→</span>
                      <Kbd>{nav.chordKey}</Kbd>
                    </span>
                  </div>
                ))}
            </div>
          </div>
        </div>

        <div className="border-t border-line bg-canvas px-4 py-2 text-xs text-faint">
          提示：单字母快捷键（G / R / [ / ] / ?）仅在焦点不在输入框时生效，不会干扰代码与笔记输入。
        </div>
      </div>
    </div>
  );
}
