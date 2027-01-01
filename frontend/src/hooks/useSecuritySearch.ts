import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import type { SecuritySearchItem } from "../types/market";

const EMPTY_RESULTS: SecuritySearchItem[] = [];
const SESSION_CACHE_KEY = "alphapulse.v1.sec_search_cache.v1";

// 进程内 + sessionStorage 轻量证券索引缓存：高频输入与二次回搜实现 <5ms 零等待命中
const localCatalog = new Map<string, SecuritySearchItem>();
const queryCache = new Map<string, SecuritySearchItem[]>();

function hydrateLocalCatalog() {
  if (localCatalog.size > 0) return;
  try {
    const raw = window.sessionStorage.getItem(SESSION_CACHE_KEY);
    if (!raw) return;
    const arr = JSON.parse(raw) as SecuritySearchItem[];
    if (Array.isArray(arr)) {
      for (const it of arr) {
        if (it?.symbol) localCatalog.set(it.symbol.toUpperCase(), it);
      }
    }
  } catch {
    // ignore storage failure
  }
}

export function recordCatalogItems(items: SecuritySearchItem[]) {
  if (!items.length) return;
  for (const it of items) {
    if (it?.symbol) localCatalog.set(it.symbol.toUpperCase(), it);
  }
  try {
    const snapshot = Array.from(localCatalog.values()).slice(-600);
    window.sessionStorage.setItem(SESSION_CACHE_KEY, JSON.stringify(snapshot));
  } catch {
    // ignore quota error
  }
}

/** 从本地轻量证券缓存中按标准代码读取元数据（用于回显外部传入的代码简称） */
export function getCachedSecurity(symbol: string): SecuritySearchItem | undefined {
  const key = symbol.trim().toUpperCase();
  if (!key) return undefined;
  hydrateLocalCatalog();
  const exact = localCatalog.get(key);
  if (exact) return exact;
  if (/^\d{6}$/.test(key)) {
    const matches: SecuritySearchItem[] = [];
    for (const it of localCatalog.values()) {
      if (it.code === key) matches.push(it);
      if (matches.length > 1) return undefined;
    }
    return matches[0];
  }
  return undefined;
}

function matchLocal(keyword: string): { items: SecuritySearchItem[]; exactCached: boolean } {
  hydrateLocalCatalog();
  const kw = keyword.toLowerCase();
  const exact = queryCache.get(kw);
  if (exact) return { items: exact, exactCached: true };

  const compactKw = kw.replace(/[\s'-]+/g, "");
  const ranked: Array<{ score: number; item: SecuritySearchItem }> = [];
  for (const it of localCatalog.values()) {
    const sym = it.symbol.toLowerCase();
    const code = (it.code || "").toLowerCase();
    const nm = (it.name || "").toLowerCase();
    const py = (it.pinyin_abbr || "").toLowerCase();

    let score = 99;
    if (sym === kw || code === kw || nm === kw || (compactKw && py === compactKw)) {
      score = 0;
    } else if (
      sym.startsWith(kw) ||
      code.startsWith(kw) ||
      nm.startsWith(kw) ||
      (compactKw && py.startsWith(compactKw))
    ) {
      score = 1;
    } else if (
      sym.includes(kw) ||
      code.includes(kw) ||
      nm.includes(kw) ||
      (compactKw && py.includes(compactKw))
    ) {
      score = 2;
    }

    if (score < 99) {
      ranked.push({ score, item: it });
    }
  }

  ranked.sort((a, b) => {
    if (a.score !== b.score) return a.score - b.score;
    if (a.item.is_index !== b.item.is_index) return a.item.is_index ? -1 : 1;
    return a.item.code.localeCompare(b.item.code);
  });

  return {
    items: ranked.slice(0, 12).map((r) => r.item),
    exactCached: false,
  };
}

export function useSecuritySearch(input: string, enabled: boolean) {
  const keyword = input.trim();
  const [settled, setSettled] = useState("");
  useEffect(() => {
    if (!enabled || !keyword) return;
    const timer = window.setTimeout(() => setSettled(keyword), 60);
    return () => window.clearTimeout(timer);
  }, [enabled, keyword]);

  const localMatch = useMemo(
    () => (enabled && keyword ? matchLocal(keyword) : { items: EMPTY_RESULTS, exactCached: false }),
    [enabled, keyword]
  );

  const ready = enabled && !!keyword && settled === keyword;
  const search = useQuery({
    queryKey: ["security-search", keyword],
    queryFn: async ({ signal }) => {
      const res = await api.searchSecurities(keyword, 12, { signal });
      const items = res.items ?? [];
      queryCache.set(keyword.toLowerCase(), items);
      recordCatalogItems(items);
      return res;
    },
    enabled: ready,
    staleTime: 180_000,
  });

  const hasRemoteData = ready && search.data !== undefined;
  const remoteItems = search.data?.items ?? EMPTY_RESULTS;
  // 只有命中精确查询缓存或后端权威返回时，结果才可视为完整（避免本地不完整缓存对多市场重码误判唯一）
  const isAuthoritative = hasRemoteData || localMatch.exactCached;

  const results = hasRemoteData
    ? remoteItems
    : localMatch.items.length > 0
      ? localMatch.items
      : EMPTY_RESULTS;

  return {
    results,
    isAuthoritative,
    isFetching:
      enabled &&
      !!keyword &&
      !isAuthoritative &&
      localMatch.items.length === 0 &&
      (!ready || search.isPending || search.isFetching),
    failed: ready && search.isError && !search.data && localMatch.items.length === 0,
    retry: search.refetch,
  };
}
