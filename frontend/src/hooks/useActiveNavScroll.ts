import { useCallback } from "react";

/** 路由切换或停靠栏挤窄导航时，保持当前入口在横向可视范围内。 */
export function useActiveNavScroll(activeKey: string) {
  return useCallback((nav: HTMLElement | null) => {
    if (!nav) return;
    const reveal = () => {
      if (!nav.clientWidth || nav.scrollWidth <= nav.clientWidth) return;
      nav.querySelector<HTMLElement>('[aria-current="page"], [aria-selected="true"]')
        ?.scrollIntoView({ block: "nearest", inline: "nearest" });
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [activeKey]);
}
