import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import type { SecuritySearchItem } from "../types/market";

const EMPTY_RESULTS: SecuritySearchItem[] = [];

export function useSecuritySearch(input: string, enabled: boolean) {
  const keyword = input.trim();
  const [settled, setSettled] = useState("");
  useEffect(() => {
    if (!enabled || !keyword) return;
    const timer = window.setTimeout(() => setSettled(keyword), 85);
    return () => window.clearTimeout(timer);
  }, [enabled, keyword]);

  const ready = enabled && !!keyword && settled === keyword;
  const search = useQuery({
    queryKey: ["security-search", keyword],
    queryFn: ({ signal }) => api.searchSecurities(keyword, 12, { signal }),
    enabled: ready,
    staleTime: 60_000,
  });

  return {
    results: ready ? (search.data?.items ?? EMPTY_RESULTS) : EMPTY_RESULTS,
    isFetching: enabled && !!keyword && (!ready || search.isPending || search.isFetching),
    failed: ready && search.isError && !search.data,
    retry: search.refetch,
  };
}
