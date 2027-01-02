/**
 * 资讯与公告工作台（NewsCatalystPage, FR-08 · v5.3 高信噪比版）：
 * - 四源真实聚合：财联社 7×24 电报 + 金十数据 + 上市公司正式重大公告 + 同花顺热度；
 * - 全窗口先去重再计数，切换任意数据源时各来源标签数量恒定不跳变；
 * - 默认屏蔽「人气快速攀升/热股榜」等纯盘面人气噪音，让重要政策、外盘冲击与公司公告直达首屏；
 * - 顶部 5 项 KPI 卡可直接点击一键筛选，支持关键词高亮与已读层级弱化。
 */

import { ArrowUp, Filter, Radar, Search, Star, X, Zap } from "lucide-react";
import { WorkspaceBar } from "../components/layout/WorkspaceHub";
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
import { formatPct, trendClass } from "../lib/format";
import { highlightMatch, formatImportanceLabel } from "./NewsCatalystPage.state";
import { useNewsCatalystPageState } from "./NewsCatalystPage.state";

export function NewsCatalystPage() {
  const state = useNewsCatalystPageState();
  const { navigate, openLinkage, importance, setImportance, sentiment, setSentiment, sourceFilter,
    setSourceFilter, category, setCategory, hideNoise, setHideNoise, onlyWatchHeld, setOnlyWatchHeld,
    keywordInput, setKeywordInput, appliedKeyword, setAppliedKeyword, readIds, unseenCount,
    setUnseenCount, newsQuery, data, stats, sc, cc, processedNews, markRead, handleForceRefresh,
    handleApplyThemeKeyword,
  } = state;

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
        <WorkspaceBar>
          <button
            type="button"
            onClick={() => {
              document.querySelector("main")?.scrollTo({ top: 0, behavior: "smooth" });
              setUnseenCount(0);
            }}
            className="my-1 inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-3 py-1 text-xs font-medium text-accent-strong hover:bg-accent/25"
          >
            <ArrowUp className="h-3.5 w-3.5" />
            收到 {unseenCount} 条新电报，点击回到顶部
          </button>
        </WorkspaceBar>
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
            <div className="grid grid-cols-2 gap-px bg-line @[720px]/main:grid-cols-5">
              <button
                type="button"
                onClick={() => {
                  setImportance("ALL");
                  setSentiment("ALL");
                }}
                className="col-span-2 flex flex-wrap items-center justify-between gap-x-2 bg-panel px-3.5 py-2.5 text-left transition-colors hover:bg-raised @[720px]/main:col-span-1 @[720px]/main:block"
              >
                <div className="text-xs text-faint">当前视图去重资讯</div>
                <div className="num flex flex-wrap items-baseline gap-x-2 @[720px]/main:mt-1">
                  <span className="text-lg font-semibold text-fg-strong">
                    {processedNews.totalDeduped} 条
                  </span>
                  <span className="text-2xs text-faint">
                    原始 {stats.matched ?? stats.total}
                  </span>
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
            <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
              <Segmented
                wrap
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
                    label: `交易所公告 (${sc?.["上市公司公告"] ?? 0})`,
                  },
                  ...((sc?.["同花顺快讯"] ?? 0) > 0
                    ? [{ value: "同花顺快讯", label: `同花顺快讯 (${sc?.["同花顺快讯"] ?? 0})` }]
                    : []),
                  ...((sc?.["同花顺专题"] ?? 0) > 0
                    ? [{ value: "同花顺专题", label: `同花顺专题 (${sc?.["同花顺专题"] ?? 0})` }]
                    : []),
                  ...((sc?.["同花顺异动解读"] ?? 0) > 0
                    ? [{ value: "同花顺异动解读", label: `同花顺异动 (${sc?.["同花顺异动解读"] ?? 0})` }]
                    : []),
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
              className="flex min-w-0 max-w-full items-center gap-1.5"
            >
              <div className="relative min-w-0">
                <Input
                  controlSize="sm"
                  value={keywordInput}
                  onChange={(e) => setKeywordInput(e.target.value)}
                  placeholder="关键词 / 题材，如 增持、半导体…"
                  aria-label="快讯关键词检索"
                  className="w-52 max-w-full pr-6"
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
              wrap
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
                { value: "市场快讯", label: `市场快讯 (${cc?.["市场快讯"] ?? 0})` },
                { value: "盘面热度", label: `盘面热度 (${cc?.["盘面热度"] ?? 0})` },
              ]}
            />

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setOnlyWatchHeld((v) => !v)}
                className={`inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-sm border px-2 text-xs transition-colors ${
                  onlyWatchHeld
                    ? "border-accent bg-accent-deep/60 font-medium text-accent-strong"
                    : "border-line bg-panel text-muted hover:border-accent hover:text-fg-strong"
                }`}
                title="仅展示命中当前自选股或模拟持仓标的（含名称/代码提及）的快讯与公告"
              >
                <Star className={`h-3 w-3 shrink-0 ${onlyWatchHeld ? "fill-accent text-accent" : ""}`} />
                <span className="num">
                  仅看自选与持仓 ({processedNews.watchHits})
                </span>
              </button>
              <button
                type="button"
                onClick={() => setHideNoise((v) => !v)}
                className={`inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-sm border px-2 text-xs transition-colors ${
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
          </div>

          {/* 筛选栏第 3 行：重要级别 + 多空情绪 + 稳定展示计数 */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas/30 px-3.5 py-1.5">
            <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2">
              <Segmented
                wrap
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
                wrap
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
                当前展示 {processedNews.visible.length} 条（去重后 {processedNews.totalDeduped} / 原始 {stats.matched ?? stats.total}）
              </span>
            )}
          </div>

          <div
            className={`min-h-[480px] divide-y divide-line transition-opacity duration-150 ${
              newsQuery.isPlaceholderData ? "opacity-65" : ""
            }`}
          >
            {processedNews.visible.length === 0 ? (
              <div className="py-12 text-center text-sm text-faint">
                {onlyWatchHeld
                  ? "当前时段暂无命中自选股或持仓标的的快讯与公告"
                  : "当前筛选条件下暂无匹配的消息面快讯或公告"}
              </div>
            ) : (
              processedNews.visible.map(({ item, mergedCount, matchedFocusNames }) => {
                const isRead = readIds.has(item.id);
                return (
                  <article
                    key={item.id}
                    onClick={() => markRead(item.id)}
                    className={`group px-4 py-3 transition-colors hover:bg-raised/60 ${
                      matchedFocusNames.length > 0 ? "border-l-2 border-l-accent bg-accent-deep/10" : ""
                    } ${isRead ? "opacity-80" : ""}`}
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
                        {matchedFocusNames.length > 0 && (
                          <span className="tag border-accent bg-accent-deep/50 font-semibold text-accent-strong">
                            ★ 持仓/自选: {matchedFocusNames.join("、")}
                          </span>
                        )}
                        {mergedCount > 1 && (
                          <span
                            className="tag text-2xs text-faint"
                            title="客户端已自动合并跨来源重复快讯"
                          >
                            合并 {mergedCount} 源
                          </span>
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
                      <div className="mt-1.5 rounded-sm border border-line bg-canvas/70 px-2.5 py-1 text-xs leading-relaxed text-fg">
                        <span className="mr-1 font-medium text-accent">A股解读：</span>
                        {item.impact_hint}
                      </div>
                    )}

                    {(item.themes.length > 0 ||
                      item.symbols.length > 0 ||
                      (item.live_symbols?.length ?? 0) > 0 ||
                      (item.hot_mapped_stocks?.length ?? 0) > 0) && (
                      <div
                        className="mt-2 space-y-1.5"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.themes.map((t) => (
                            <span
                              key={t}
                              className={`inline-flex items-center rounded-xs border text-2xs ${
                                appliedKeyword === t
                                  ? "border-accent bg-accent-deep/30 text-accent"
                                  : "border-line bg-canvas text-muted"
                              }`}
                            >
                              <button
                                type="button"
                                onClick={() => handleApplyThemeKeyword(t)}
                                className="px-1.5 py-0.5 hover:text-fg-strong"
                                title="点击按该题材过滤资讯流"
                              >
                                #{t}
                              </button>
                              <button
                                type="button"
                                onClick={() => openLinkage({ concept: t })}
                                className="border-l border-line px-1 py-0.5 text-faint hover:text-accent"
                                title={`秒开「${t}」同板块五角色分时联动与防诱多`}
                              >
                                <Radar className="h-2.5 w-2.5" />
                              </button>
                            </span>
                          ))}

                          {item.live_symbols && item.live_symbols.length > 0
                            ? item.live_symbols.map((ls) => (
                                <span key={ls.symbol} className="inline-flex items-center gap-1">
                                  <button
                                    type="button"
                                    onClick={() => {
                                      markRead(item.id);
                                      navigate(`/technical/${encodeURIComponent(ls.symbol)}`);
                                    }}
                                    className="num inline-flex items-center gap-1 rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs transition-colors hover:border-accent"
                                  >
                                    <span className="font-medium text-fg-strong">{ls.name}</span>
                                    <span className={trendClass(ls.pct_chg)}>
                                      {formatPct(ls.pct_chg)}
                                    </span>
                                    {ls.is_limit_up && (
                                      <span className="rounded bg-[var(--color-up-soft)] px-1 text-2xs font-semibold up">
                                        涨停
                                      </span>
                                    )}
                                  </button>
                                  <QuickSymActions
                                    symbol={ls.symbol}
                                    name={ls.name}
                                    price={ls.price}
                                  />
                                </span>
                              ))
                            : item.symbols.map((sym) => (
                                <span key={sym} className="inline-flex items-center gap-1">
                                  <button
                                    type="button"
                                    onClick={() => {
                                      markRead(item.id);
                                      navigate(`/technical/${encodeURIComponent(sym)}`);
                                    }}
                                    className="num rounded-xs border border-line-strong bg-canvas px-1.5 py-0.5 text-2xs text-accent transition-colors hover:border-accent"
                                  >
                                    {sym}
                                  </button>
                                  <QuickSymActions symbol={sym} />
                                </span>
                              ))}
                        </div>

                        {/* v5.0 突发催化 → 实时异动前排映射条 */}
                        {item.hot_mapped_stocks && item.hot_mapped_stocks.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5 rounded-xs border border-accent/30 bg-canvas/80 px-2 py-1 text-2xs">
                            <span className="inline-flex items-center gap-0.5 font-semibold text-accent">
                              <Zap className="h-3 w-3" />
                              催化异动前排:
                            </span>
                            {item.hot_mapped_stocks.map((hm) => (
                              <span key={hm.symbol} className="inline-flex items-center gap-1">
                                <button
                                  type="button"
                                  onClick={() => {
                                    markRead(item.id);
                                    navigate(`/technical/${encodeURIComponent(hm.symbol)}`);
                                  }}
                                  className="num inline-flex items-center gap-1 rounded border border-line-strong bg-panel px-1.5 py-0.5 hover:border-accent"
                                  title={`${hm.theme} · 3分钟涨速 ${formatPct(hm.ret_3m)}`}
                                >
                                  <span className="font-medium text-fg-strong">{hm.name}</span>
                                  {hm.is_20cm && (
                                    <span className="text-2xs text-accent">20cm</span>
                                  )}
                                  <span className={`font-semibold ${trendClass(hm.pct_chg)}`}>
                                    {formatPct(hm.pct_chg)}
                                  </span>
                                  {hm.ret_3m >= 1.5 && (
                                    <span className="text-2xs up">3m+{hm.ret_3m.toFixed(1)}%</span>
                                  )}
                                  {hm.is_limit_up && (
                                    <span className="rounded bg-[var(--color-up-soft)] px-1 text-2xs font-semibold up">
                                      板
                                    </span>
                                  )}
                                </button>
                                <QuickSymActions
                                  symbol={hm.symbol}
                                  name={hm.name}
                                  price={hm.price}
                                  theme={hm.theme}
                                />
                              </span>
                            ))}
                          </div>
                        )}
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
