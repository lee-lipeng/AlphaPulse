import type { ReactNode } from "react";
import { useRightDockResize } from "../../hooks/useRightDockResize";
import {
  ACTIVITY_DEFAULT_WIDTH, ACTIVITY_MIN_WIDTH, COPILOT_DEFAULT_WIDTH, COPILOT_MIN_WIDTH,
  WATCHLIST_RAIL_DEFAULT_WIDTH, WATCHLIST_RAIL_MIN_WIDTH, useSettings,
} from "../../stores/settings";

const docks = {
  activity: {
    label: "任务与审批中心", width: "activityWidth", setWidth: "setActivityWidth",
    minWidth: ACTIVITY_MIN_WIDTH, defaultWidth: ACTIVITY_DEFAULT_WIDTH,
  },
  copilot: {
    label: "AI 助手", width: "copilotWidth", setWidth: "setCopilotWidth",
    minWidth: COPILOT_MIN_WIDTH, defaultWidth: COPILOT_DEFAULT_WIDTH,
  },
  watchlist: {
    label: "自选个股栏", width: "watchlistRailWidth", setWidth: "setWatchlistRailWidth",
    minWidth: WATCHLIST_RAIL_MIN_WIDTH, defaultWidth: WATCHLIST_RAIL_DEFAULT_WIDTH,
  },
} as const;

/** 三个右侧停靠栏共用边距和调宽手柄，分别记住各自宽度。保留已挂载的助手会话。 */
export function RightDock({ kind, open = true, children }: {
  kind: keyof typeof docks;
  open?: boolean;
  children: ReactNode;
}) {
  const config = docks[kind];
  const width = useSettings((s) => s[config.width]);
  const setWidth = useSettings((s) => s[config.setWidth]);
  const resize = useRightDockResize({
    width, setWidth, minWidth: config.minWidth, defaultWidth: config.defaultWidth,
  });

  return (
    <div
      style={{ width: resize.clampedWidth }}
      className={`relative my-2.5 mr-2.5 h-[calc(100%-20px)] shrink-0 max-md:absolute max-md:inset-0 max-md:z-[15] max-md:m-0 max-md:h-full max-md:w-full! max-md:bg-canvas ${open ? "flex" : "hidden"}`}
    >
      <div
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label={`拖拽调节${config.label}宽度`}
        aria-valuemin={resize.minWidth}
        aria-valuemax={resize.maxWidth}
        aria-valuenow={resize.clampedWidth}
        title="拖拽或用左右键调宽，双击恢复默认宽度"
        onMouseDown={resize.startResize}
        onDoubleClick={resize.resetWidth}
        onKeyDown={resize.handleResizeKeyDown}
        className="group/resize absolute inset-y-2 -left-1.5 z-10 flex w-3 cursor-col-resize max-md:hidden items-center justify-center focus-visible:outline-none"
      >
        <span className={`h-full w-[2px] rounded-full transition-colors ${
          resize.isResizing
            ? "bg-accent"
            : "bg-transparent group-hover/resize:bg-accent/65 group-focus-visible/resize:bg-accent/80"
        }`} />
      </div>
      {children}
    </div>
  );
}
