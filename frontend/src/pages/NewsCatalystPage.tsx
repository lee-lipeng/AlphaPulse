/**
 * 消息面与舆情催化剂工作台（NewsCatalystPage, FR-08 · v2.0）：
 * - 按交易时段自适应自动刷新（盘中 30s / 午休 60s / 收盘 120s），浏览中到达新快讯弹出置顶回顶提示；
 * - 支持检索关键词命中片段高亮展示；
 * - 记录当前会话已读快讯，已读项自动弱化文本层级，未读催化剂一目了然。
 */

import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Search, X } from "lucide-react";
import {
  AutoRefreshControl,
  Button,
  DataState,
  Input,
  PageHeader,
  QuickSymActions,
  Segmented,
  SkeletonMetrics,
} from "../components/ui/primitives";
import { useRefreshPolicy } from "../hooks/useRefreshPolicy";
import { api } from "../lib/api";
import { toast } from "../stores/toast";

const READ_STORAGE_KEY = "alphapulse.news.read_ids";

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
      <mark key={idx} className="rounded-[2px] bg-accent-soft px-0.5 text-accent-strong">
        {part}
      </mark>
    ) : (
      <Fragment key={idx}>{part}</Fragment>
    )
  );
}

export function NewsCatalystPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [importance, setImportance] = useState("ALL");
  const [sentiment, setSentiment] = useState("ALL");
  const [sourceFilter, setSourceFilter] = useState("ALL");
  const [keywordInput, setKeywordInput] = useState("");
  const [appliedKeyword, setAppliedKeyword] = useState("");
  const [readIds, setReadIds] = useState<Set<number>>(loadReadIds);
  const [unseenCount, setUnseenCount] = useState(0);

  const seenIdsRef = useRef<Set<number> | null>(null);

  const policy = useRefreshPolicy("news");
  const queryKey = ["news-feed", importance, sentiment, sourceFilter, appliedKeyword] as const;

  const newsQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) =>
      api.getNewsFeed(
        {
          importance,
          sentiment,
          source: sourceFilter,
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

  // 新快讯检测：若用户已向下滚动主容器，提示有新电报到达
  useEffect(() => {
    if (!data?.items) return;
    const nextIds = new Set(data.items.map((x) => x.id));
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
  }, [data?.items]);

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
        keyword: appliedKeyword,
        refresh: true,
      });
      queryClient.setQueryData(queryKey, fresh);
      toast.ok("已并发拉取最新三源电报", { durationMs: 1800 });
    } catch (err) {
      toast.error((err as Error).message || "同步电报失败");
    }
  };

  const handleApplyThemeKeyword = (theme: string) => {
    const nextKw = appliedKeyword === theme ? "" : theme;
    setKeywordInput(nextKw);
    setAppliedKeyword(nextKw);
  };

  return (
    <div className="space-y-4">
      <PageHeader
        title="消息面与舆情催化剂"
        meta={
          data
            ? `源端快照 ${data.updated_at} · 财联社电报 + 金十数据 + 同花顺扶摇三源并发聚合去重`
            : "财联社 7×24 电报、金十数据与同花顺扶摇事件催化剂流"
        }
      >
        <AutoRefreshControl
          page="news"
          updatedAt={newsQuery.dataUpdatedAt}
          isFetching={newsQuery.isFetching}
          onRefresh={() => void handleForceRefresh()}
        />
      </PageHeader>

      {unseenCount > 0 && (
        <div className="sticky top-0 z-20 flex justify-center">
          <button
            type="button"
            onClick={() => {
              document.querySelector("main")?.scrollTo({ top: 0, behavior: "smooth" });
              setUnseenCount(0);
            }}
            className="overlay-surface inline-flex items-center gap-1.5 px-3 py-1 text-xs font-medium text-accent-strong"
          >
            <ArrowUp className="h-3.5 w-3.5" />
            收到 {unseenCount} 条新电报，点击回到顶部
          </button>
        </div>
      )}

      <DataState
        loading={newsQuery.isLoading && !data}
        error={!data ? newsQuery.error : null}
        onRetry={() => void newsQuery.refetch()}
        skeleton={<SkeletonMetrics cols={5} />}
      >
        {stats && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-5">
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">已入库去重资讯</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">
                  {stats.total} 条
                </div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">S级重磅宏观 / 政策</div>
                <div className="num mt-1 text-lg font-semibold text-accent">{stats.S} 条</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">A级产业 / 题材催化</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">{stats.A} 条</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">偏多利好信号</div>
                <div className="num mt-1 text-lg font-semibold up">{stats.bullish} 条</div>
              </div>
              <div className="bg-panel px-3.5 py-2.5">
                <div className="text-xs text-faint">偏空风险提示</div>
                <div className="num mt-1 text-lg font-semibold down">{stats.bearish} 条</div>
              </div>
            </div>
          </section>
        )}

        <section className="panel">
          <div className="panel-head flex-wrap gap-2 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <Segmented
                size="sm"
                ariaLabel="资讯来源过滤"
                value={sourceFilter}
                onChange={setSourceFilter}
                options={[
                  { value: "ALL", label: "全部来源" },
                  {
                    value: "财联社电报",
                    label: `财联社 (${data?.source_counts?.["财联社电报"] ?? 0})`,
                  },
                  {
                    value: "金十数据",
                    label: `金十数据 (${data?.source_counts?.["金十数据"] ?? 0})`,
                  },
                  {
                    value: "同花顺扶摇",
                    label: `同花顺扶摇 (${data?.source_counts?.["同花顺扶摇"] ?? 0})`,
                  },
                ]}
              />
              <Segmented
                size="sm"
                ariaLabel="重要级别过滤"
                value={importance}
                onChange={setImportance}
                options={[
                  { value: "ALL", label: "全部级别" },
                  { value: "S", label: "S级" },
                  { value: "A", label: "A级" },
                  { value: "B", label: "B级" },
                  { value: "C", label: "C级" },
                ]}
              />
              <Segmented
                size="sm"
                ariaLabel="多空情绪过滤"
                value={sentiment}
                onChange={setSentiment}
                options={[
                  { value: "ALL", label: "全部情绪" },
                  { value: "bullish", label: "利好" },
                  { value: "neutral", label: "中性" },
                  { value: "bearish", label: "利空" },
                ]}
              />
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                setAppliedKeyword(keywordInput.trim());
              }}
              className="flex items-center gap-1.5"
            >
              <div className="relative">
                <Input
                  controlSize="sm"
                  value={keywordInput}
                  onChange={(e) => setKeywordInput(e.target.value)}
                  placeholder="关键词 / 题材，如 算力、降准…"
                  aria-label="快讯关键词检索"
                  className="w-52 pr-6"
                />
                {keywordInput && (
                  <button
                    type="button"
                    onClick={() => {
                      setKeywordInput("");
                      setAppliedKeyword("");
                    }}
                    className="absolute inset-y-0 right-1.5 flex items-center text-faint hover:text-fg-strong"
                    aria-label="清空关键词"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              <Button type="submit" size="sm" variant="primary">
                <Search className="h-3 w-3" />
                筛选
              </Button>
            </form>
          </div>

          <div className="divide-y divide-line">
            {(data?.items || []).length === 0 ? (
              <div className="py-12 text-center text-sm text-faint">
                当前筛选条件下暂无匹配的消息面快讯
              </div>
            ) : (
              (data?.items || []).map((item) => {
                const isRead = readIds.has(item.id);
                return (
                  <article
                    key={item.id}
                    onClick={() => markRead(item.id)}
                    className={`group px-4 py-3 transition-colors hover:bg-raised/60 ${
                      isRead ? "opacity-80" : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        {!isRead && (
                          <span
                            className="dot"
                            style={{ background: "var(--color-accent)" }}
                            title="未读电报"
                          />
                        )}
                        <span
                          className="tag font-semibold"
                          style={{
                            color:
                              item.importance === "S"
                                ? "var(--color-accent)"
                                : item.importance === "A"
                                  ? "var(--color-fg-strong)"
                                  : undefined,
                            borderColor:
                              item.importance === "S" ? "var(--color-accent)" : undefined,
                          }}
                        >
                          {item.importance}级
                        </span>
                        <span
                          className="tag"
                          style={{
                            color:
                              item.sentiment === "bullish"
                                ? "var(--color-up)"
                                : item.sentiment === "bearish"
                                  ? "var(--color-down)"
                                  : undefined,
                            borderColor:
                              item.sentiment === "bullish"
                                ? "var(--color-up)"
                                : item.sentiment === "bearish"
                                  ? "var(--color-down)"
                                  : undefined,
                          }}
                        >
                          {item.sentiment === "bullish"
                            ? "利好"
                            : item.sentiment === "bearish"
                              ? "利空"
                              : "中性"}{" "}
                          ({item.sentiment_score > 0 ? "+" : ""}
                          {item.sentiment_score.toFixed(2)})
                        </span>
                        <span className="text-xs text-faint">{item.source}</span>
                      </div>
                      <span className="num text-xs text-faint">{item.published_at}</span>
                    </div>

                    <h3
                      className={`mt-1.5 text-base ${
                        isRead ? "font-medium text-muted" : "font-semibold text-fg-strong"
                      }`}
                    >
                      {highlightMatch(item.title, appliedKeyword)}
                    </h3>
                    {item.content && item.content !== item.title && (
                      <p className="mt-1 text-sm leading-relaxed text-muted">
                        {highlightMatch(item.content, appliedKeyword)}
                      </p>
                    )}

                    {(item.themes.length > 0 || item.symbols.length > 0) && (
                      <div
                        className="mt-2 flex flex-wrap items-center gap-1.5"
                        onClick={(e) => e.stopPropagation()}
                      >
                        {item.themes.map((t) => (
                          <button
                            key={t}
                            type="button"
                            onClick={() => handleApplyThemeKeyword(t)}
                            className={`tag text-2xs transition-colors hover:border-accent hover:text-fg-strong ${
                              appliedKeyword === t ? "border-accent text-accent" : ""
                            }`}
                            title="点击按该题材过滤资讯流"
                          >
                            #{t}
                          </button>
                        ))}
                        {item.symbols.map((sym) => (
                          <span key={sym} className="inline-flex items-center gap-1">
                            <button
                              type="button"
                              onClick={() => {
                                markRead(item.id);
                                navigate(`/technical/${encodeURIComponent(sym)}`);
                              }}
                              className="num rounded-[2px] border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-accent transition-colors hover:border-accent"
                            >
                              {sym}
                            </button>
                            <QuickSymActions symbol={sym} />
                          </span>
                        ))}
                      </div>
                    )}
                  </article>
                );
              })
            )}
          </div>
        </section>
      </DataState>
    </div>
  );
}
