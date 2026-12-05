/**
 * 资讯与公告工作台（NewsCatalystPage, FR-08 · v5.3 高信噪比版）：
 * - 四源真实聚合：财联社 7×24 电报 + 金十数据 + 上市公司正式重大公告 + 同花顺热度；
 * - 全窗口先去重再计数，切换任意数据源时各来源标签数量恒定不跳变；
 * - 默认屏蔽「人气快速攀升/热股榜」等纯盘面人气噪音，让重要政策、外盘冲击与公司公告直达首屏；
 * - 顶部 5 项 KPI 卡可直接点击一键筛选，支持关键词高亮与已读层级弱化。
 */

import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Filter, Search, X } from "lucide-react";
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

export function NewsCatalystPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [importance, setImportance] = useState("ALL");
  const [sentiment, setSentiment] = useState("ALL");
  const [sourceFilter, setSourceFilter] = useState("ALL");
  const [category, setCategory] = useState("ALL");
  const [hideNoise, setHideNoise] = useState(true);
  const [keywordInput, setKeywordInput] = useState("");
  const [appliedKeyword, setAppliedKeyword] = useState("");
  const [readIds, setReadIds] = useState<Set<number>>(loadReadIds);
  const [unseenCount, setUnseenCount] = useState(0);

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

  // 切换任意筛选条件时立即清零未读提示，防止旧提示残留在新视图
  useEffect(() => {
    setUnseenCount(0);
  }, [filterKey]);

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

  return (
    <div className="space-y-4">
      <PageHeader
        title="快讯资讯与公告"
        meta={
          data
            ? `更新于 ${data.updated_at} · 财联社电报 + 金十数据 + 上市公司正式公告去重聚合，自动过滤盘面人气噪音`
            : "财联社电报、金十数据与沪深北上市公司重大公告流"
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
        <div className="pointer-events-none sticky top-1 z-20 -mb-7 flex justify-center">
          <button
            type="button"
            onClick={() => {
              document.querySelector("main")?.scrollTo({ top: 0, behavior: "smooth" });
              setUnseenCount(0);
            }}
            className="overlay-surface pointer-events-auto inline-flex items-center gap-1.5 px-3 py-1 text-xs font-medium text-accent-strong"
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
        {/* 顶部 KPI 概览：严格与当前作用域一致，点击即可一键筛选 */}
        {stats && (
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-2 gap-px bg-line sm:grid-cols-5">
              <button
                type="button"
                onClick={() => {
                  setImportance("ALL");
                  setSentiment("ALL");
                }}
                className="bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised"
              >
                <div className="text-xs text-faint">当前视图去重资讯</div>
                <div className="num mt-1 flex items-baseline gap-2 whitespace-nowrap">
                  <span className="text-lg font-semibold text-fg-strong">{stats.total} 条</span>
                  {stats.matched != null && stats.matched !== stats.total && (
                    <span className="text-2xs text-accent">命中 {stats.matched}</span>
                  )}
                </div>
              </button>

              <button
                type="button"
                onClick={() => setImportance((v) => (v === "S" ? "ALL" : "S"))}
                className={`bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised ${
                  importance === "S" ? "ring-1 ring-inset ring-[var(--color-accent)]" : ""
                }`}
              >
                <div className="text-xs text-faint">S级 重磅宏观 / 外盘冲击</div>
                <div className="num mt-1 text-lg font-semibold text-accent">{stats.S} 条</div>
              </button>

              <button
                type="button"
                onClick={() => setImportance((v) => (v === "A" ? "ALL" : "A"))}
                className={`bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised ${
                  importance === "A" ? "ring-1 ring-inset ring-[var(--color-accent)]" : ""
                }`}
              >
                <div className="text-xs text-faint">A级 重要公告 / 产业催化</div>
                <div className="num mt-1 text-lg font-semibold text-fg-strong">{stats.A} 条</div>
              </button>

              <button
                type="button"
                onClick={() => setSentiment((v) => (v === "bullish" ? "ALL" : "bullish"))}
                className={`bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised ${
                  sentiment === "bullish" ? "ring-1 ring-inset ring-[var(--color-up)]" : ""
                }`}
              >
                <div className="text-xs text-faint">实质利好信号</div>
                <div className="num mt-1 text-lg font-semibold up">{stats.bullish} 条</div>
              </button>

              <button
                type="button"
                onClick={() => setSentiment((v) => (v === "bearish" ? "ALL" : "bearish"))}
                className={`bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised ${
                  sentiment === "bearish" ? "ring-1 ring-inset ring-[var(--color-down)]" : ""
                }`}
              >
                <div className="text-xs text-faint">利空与风险预警</div>
                <div className="num mt-1 text-lg font-semibold down">{stats.bearish} 条</div>
              </button>
            </div>
          </section>
        )}

        <section className="panel">
          {/* 筛选栏第 1 行：恒定计数数据源切换 + 关键词检索 */}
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
                    label: `财联社 (${sc?.["财联社电报"] ?? 0})`,
                  },
                  {
                    value: "金十数据",
                    label: `金十数据 (${sc?.["金十数据"] ?? 0})`,
                  },
                  {
                    value: "上市公司公告",
                    label: `公司公告 (${sc?.["上市公司公告"] ?? 0})`,
                  },
                  {
                    value: "同花顺扶摇",
                    label: `同花顺热度 (${sc?.["同花顺扶摇"] ?? 0})`,
                  },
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
                  placeholder="关键词 / 题材，如 增持、半导体…"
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

          {/* 筛选栏第 2 行：业务分类 + 人气噪音屏蔽开关（独立成行，彻底消除切换时单双行回折跳动） */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/50 px-3.5 py-1.5">
            <Segmented
              size="sm"
              ariaLabel="业务分类过滤"
              value={category}
              onChange={setCategory}
              options={[
                { value: "ALL", label: "全部分类" },
                { value: "宏观政策", label: `宏观政策 (${cc?.["宏观政策"] ?? 0})` },
                { value: "公司公告", label: `公司公告 (${cc?.["公司公告"] ?? 0})` },
                { value: "产业题材", label: `产业题材 (${cc?.["产业题材"] ?? 0})` },
                { value: "外盘映射", label: `外盘映射 (${cc?.["外盘映射"] ?? 0})` },
                { value: "盘面热度", label: `盘面热度 (${cc?.["盘面热度"] ?? 0})` },
              ]}
            />

            <button
              type="button"
              onClick={() => setHideNoise((v) => !v)}
              className={`inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[3px] border px-2 text-xs transition-colors ${
                hideNoise
                  ? "border-[var(--color-accent)] bg-[var(--color-accent-soft)] text-accent"
                  : "border-line bg-panel text-muted hover:text-fg-strong"
              }`}
              title="屏蔽「人气快速攀升」「热股榜」等纯盘面人气播报，聚焦实质消息面与正式公告"
            >
              <Filter className="h-3 w-3 shrink-0" />
              <span className="num">
                {hideNoise
                  ? `已过滤人气榜噪音${stats?.hidden_noise ? ` (${stats.hidden_noise})` : ""}`
                  : "显示人气榜播报"}
              </span>
            </button>
          </div>

          {/* 筛选栏第 3 行：重要级别 + 多空情绪 + 稳定展示计数 */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/30 px-3.5 py-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Segmented
                size="sm"
                ariaLabel="重要级别过滤"
                value={importance}
                onChange={setImportance}
                options={[
                  { value: "ALL", label: "全部级别" },
                  { value: "S", label: "S重磅" },
                  { value: "A", label: "A重要" },
                  { value: "B", label: "B常规" },
                  { value: "C", label: "C参考" },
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
            {stats && (
              <span className="num text-2xs text-faint">
                当前展示 {(data?.items || []).length} / 共 {stats.matched ?? stats.total} 条匹配
              </span>
            )}
          </div>

          <div
            className={`min-h-[480px] divide-y divide-line transition-opacity duration-150 ${
              newsQuery.isPlaceholderData ? "opacity-65" : ""
            }`}
          >
            {(data?.items || []).length === 0 ? (
              <div className="py-12 text-center text-sm text-faint">
                当前筛选条件下暂无匹配的消息面快讯或公告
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
                          {formatImportanceLabel(item.importance)}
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
                            ? `利好 (+${Math.abs(item.sentiment_score).toFixed(2)})`
                            : item.sentiment === "bearish"
                              ? `利空 (${item.sentiment_score.toFixed(2)})`
                              : "中性"}
                        </span>
                        {item.category && (
                          <span className="tag border-line text-muted">{item.category}</span>
                        )}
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

                    {item.impact_hint && (
                      <div className="mt-1.5 rounded-[3px] border border-line bg-canvas/70 px-2.5 py-1 text-xs leading-relaxed text-fg">
                        <span className="mr-1 font-medium text-accent">A股解读：</span>
                        {item.impact_hint}
                      </div>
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
