import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { useLinkageDrawer } from "../stores/linkageDrawer";
import { toast } from "../stores/toast";

const READ_STORAGE_KEY = "alphapulse.v1.news.read_ids";

function loadReadIds(): Set<number> {
  try {
    const raw = window.sessionStorage.getItem(READ_STORAGE_KEY);
    if (!raw) return new Set();
    return new Set(JSON.parse(raw) as number[]);
  } catch {
    return new Set();
  }
}

function highlightMatch(text: string, kw: string): ReactNode {
  const clean = kw.trim();
  if (!clean) return text;
  const escaped = clean.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = text.split(new RegExp(`(${escaped})`, "gi"));
  if (parts.length <= 1) return text;
  return parts.map((part, idx) =>
    part.toLowerCase() === clean.toLowerCase() ? (
      <mark key={idx} className="rounded-xs bg-accent-soft px-0.5 text-accent-strong">
        {part}
      </mark>
    ) : (
      <Fragment key={idx}>{part}</Fragment>
    )
  );
}

function formatImportanceLabel(level: "S" | "A" | "B" | "C"): string {
  switch (level) {
    case "S":
      return "S级 重磅";
    case "A":
      return "A级 重要";
    case "B":
      return "B级 常规";
    default:
      return "C级 参考";
  }
}

export { READ_STORAGE_KEY, loadReadIds, highlightMatch, formatImportanceLabel };

export function useNewsCatalystPageState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const openLinkage = useLinkageDrawer((s) => s.openLinkage);

  const [importance, setImportance] = useState("ALL");
  const [sentiment, setSentiment] = useState("ALL");
  const [sourceFilter, setSourceFilter] = useState("ALL");
  const [category, setCategory] = useState("ALL");
  const [hideNoise, setHideNoise] = useState(true);
  const [onlyWatchHeld, setOnlyWatchHeld] = useState(false);
  const [keywordInput, setKeywordInput] = useState("");
  const [appliedKeyword, setAppliedKeyword] = useState("");
  const [readIds, setReadIds] = useState<Set<number>>(loadReadIds);
  const [unseenCount, setUnseenCount] = useState(0);

  const watchQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: ({ signal }) => api.getWatchlist({ signal }),
    staleTime: 60_000,
  });
  const portfolioQuery = useQuery({
    queryKey: ["portfolio"],
    queryFn: ({ signal }) => api.getPortfolio({ signal }),
    staleTime: 60_000,
  });

  const focusMatcher = useMemo(() => {
    const syms = new Set<string>();
    const names = new Set<string>();
    for (const w of watchQuery.data?.items || []) {
      syms.add(w.symbol.toUpperCase());
      syms.add(w.symbol.slice(0, 6));
      if (w.name && w.name.length >= 2) names.add(w.name);
    }
    for (const p of portfolioQuery.data?.positions || []) {
      syms.add(p.symbol.toUpperCase());
      syms.add(p.symbol.slice(0, 6));
      if (p.name && p.name.length >= 2) names.add(p.name);
    }
    return { syms, names, count: syms.size / 2 };
  }, [watchQuery.data?.items, portfolioQuery.data?.positions]);

  const seenIdsRef = useRef<Set<number> | null>(null);
  const lastFilterKeyRef = useRef<string>("");

  const policy = useRefreshPolicy("news");
  const filterKey = `${importance}|${sentiment}|${sourceFilter}|${category}|${hideNoise}|${appliedKeyword}`;
  const queryKey = [
    "news-feed",
    importance,
    sentiment,
    sourceFilter,
    category,
    hideNoise,
    appliedKeyword,
  ] as const;

  const newsQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) =>
      api.getNewsFeed(
        {
          importance,
          sentiment,
          source: sourceFilter,
          category,
          hide_noise: hideNoise,
          keyword: appliedKeyword,
          refresh: false,
        },
        { signal }
      ),
    refetchInterval: policy.intervalMs,
    placeholderData: keepPreviousData,
  });

  const data = newsQuery.data;
  const stats = data?.stats;
  const sc = data?.source_counts;
  const cc = data?.category_counts;

  // 客户端增强跨源指纹去重（解决财联社/金十/同花顺同条快讯连刷）+ 自选/持仓关联识别与过滤
  const processedNews = useMemo(() => {
    const raw = data?.items || [];
    const seenFp = new Map<string, number>();
    const deduped: Array<{
      item: (typeof raw)[number];
      mergedCount: number;
      matchedFocusNames: string[];
    }> = [];

    const normFp = (title: string) =>
      title
        .replace(/【[^】]{1,16}】/g, "")
        .replace(/[\s，。！？、：:;；,.!?（）()《》“”"'【】\[\]-]/g, "")
        .slice(0, 22)
        .toLowerCase();

    for (const item of raw) {
      const fp = normFp(item.title || "");
      const existingIdx = fp.length >= 10 ? seenFp.get(fp) : undefined;
      if (existingIdx !== undefined) {
        deduped[existingIdx].mergedCount += 1;
        continue;
      }

      const matched: string[] = [];
      for (const s of item.symbols || []) {
        const up = s.toUpperCase();
        if (focusMatcher.syms.has(up) || focusMatcher.syms.has(up.slice(0, 6))) {
          matched.push(up);
        }
      }
      for (const ls of item.live_symbols || []) {
        const up = ls.symbol.toUpperCase();
        if (focusMatcher.syms.has(up) || focusMatcher.names.has(ls.name)) {
          if (!matched.includes(ls.name)) matched.push(ls.name);
        }
      }
      if (matched.length === 0 && focusMatcher.names.size > 0) {
        const haystack = `${item.title || ""} ${item.content || ""}`;
        for (const nm of focusMatcher.names) {
          if (haystack.includes(nm)) {
            matched.push(nm);
            if (matched.length >= 3) break;
          }
        }
      }

      if (fp.length >= 10) seenFp.set(fp, deduped.length);
      deduped.push({ item, mergedCount: 1, matchedFocusNames: matched });
    }

    const watchHits = deduped.filter((x) => x.matchedFocusNames.length > 0).length;
    const visible = onlyWatchHeld
      ? deduped.filter((x) => x.matchedFocusNames.length > 0)
      : deduped;
    return { visible, totalDeduped: deduped.length, watchHits };
  }, [data?.items, focusMatcher, onlyWatchHeld]);

  // 切换任意筛选条件时立即清零未读提示，防止旧提示残留在新视图
  useEffect(() => {
    setUnseenCount(0);
  }, [filterKey]);

  // 手动滚回页首或使用全局回顶按钮时，同样清除新电报提示。
  useEffect(() => {
    if (!unseenCount) return;
    const main = document.querySelector("main");
    if (!main) return;
    const clearAtTop = () => {
      if (main.scrollTop <= 1) setUnseenCount(0);
    };
    main.addEventListener("scroll", clearAtTop, { passive: true });
    return () => main.removeEventListener("scroll", clearAtTop);
  }, [unseenCount]);

  // 新快讯检测：跳过 isPlaceholderData 过渡帧，仅在同一筛选条件下的真实后台轮询到达新电报时提示
  useEffect(() => {
    if (!data?.items || newsQuery.isPlaceholderData) return;
    const nextIds = new Set(data.items.map((x) => x.id));
    if (lastFilterKeyRef.current !== filterKey) {
      lastFilterKeyRef.current = filterKey;
      seenIdsRef.current = nextIds;
      setUnseenCount(0);
      return;
    }
    if (seenIdsRef.current === null) {
      seenIdsRef.current = nextIds;
      return;
    }
    let added = 0;
    for (const id of nextIds) {
      if (!seenIdsRef.current.has(id)) added += 1;
    }
    seenIdsRef.current = nextIds;
    const mainEl = document.querySelector("main");
    if (added > 0 && mainEl && mainEl.scrollTop > 120) {
      setUnseenCount((prev) => prev + added);
    }
  }, [data?.items, filterKey, newsQuery.isPlaceholderData]);

  const markRead = (id: number) => {
    setReadIds((prev) => {
      if (prev.has(id)) return prev;
      const next = new Set(prev);
      next.add(id);
      try {
        window.sessionStorage.setItem(
          READ_STORAGE_KEY,
          JSON.stringify(Array.from(next).slice(-200))
        );
      } catch {
        // ignore
      }
      return next;
    });
  };

  const handleForceRefresh = async () => {
    try {
      const fresh = await api.getNewsFeed({
        importance,
        sentiment,
        source: sourceFilter,
        category,
        hide_noise: hideNoise,
        keyword: appliedKeyword,
        refresh: true,
      });
      queryClient.setQueryData(queryKey, fresh);
      toast.ok("已同步最新财联社、金十与上市公司重大公告", { durationMs: 1800 });
    } catch (err) {
      toast.error((err as Error).message || "同步资讯失败");
    }
  };

  const handleApplyThemeKeyword = (theme: string) => {
    const nextKw = appliedKeyword === theme ? "" : theme;
    setKeywordInput(nextKw);
    setAppliedKeyword(nextKw);
  };
  return { navigate, openLinkage, importance, setImportance, sentiment, setSentiment, sourceFilter,
    setSourceFilter, category, setCategory, hideNoise, setHideNoise, onlyWatchHeld, setOnlyWatchHeld,
    keywordInput, setKeywordInput, appliedKeyword, setAppliedKeyword, readIds, unseenCount,
    setUnseenCount, newsQuery, data, stats, sc, cc, processedNews, markRead, handleForceRefresh,
    handleApplyThemeKeyword,
  } as const;
}
