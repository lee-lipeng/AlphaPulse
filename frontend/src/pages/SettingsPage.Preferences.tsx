import { Lock } from "lucide-react";
import { DesktopUpdatePanel } from "../components/widgets/DesktopUpdatePanel";
import { Button, PageHeader, Panel, SecretInput, Segmented, Switch } from "../components/ui/primitives";
import { refreshMarketConnection } from "../stores/marketSocket";
import { setExternalApiKey } from "../lib/env";
import {
  CUSTOM_QUOTE_PRESETS,
  DEFAULT_CUSTOM_QUOTE_COLORS,
  QUOTE_MODE_OPTIONS,
  THEME_CATALOG,
  isValidHexColor,
  normalizeHexColor,
  type Density,
  type QuoteColorMode,
} from "../stores/settings";
import { toast } from "../stores/toast";
import type { useSettingsPageState } from "./SettingsPage.state";

export function renderPreferences(state: NonNullable<ReturnType<typeof useSettingsPageState>>) {
  const { queryClient, theme, setTheme, quoteColorMode, setQuoteColorMode, customQuoteColors, setCustomQuoteColors,
    resetCustomQuoteColors, hexDrafts, setHexDrafts, activeThemeMeta, density, setDensity,
    showBottomTape, setShowBottomTape, autoRefresh, setAutoRefresh, tickFlash, setTickFlash, refreshOverrides, setRefreshOverride,
    externalApiKey, setExternalApiKeyState, settingsTab, setSettingsTab,  pluginLoadErrors,
    overrideCount,
  } = state;
  return (<>
      <PageHeader title="系统设置" meta="主题外观、AI 模型接口、行情数据源管理、本地备份与插件运行状态">
        <Segmented<"appearance" | "llm" | "data" | "plugins">
          size="sm"
          ariaLabel="系统设置分组"
          wrap
          value={settingsTab}
          onChange={setSettingsTab}
          options={[
            { value: "appearance", label: "外观与交互" },
            { value: "llm", label: "AI 模型设置" },
            { value: "data", label: "数据源与本地数据" },
            {
              value: "plugins",
              label:
                pluginLoadErrors.length > 0
                  ? `插件与状态 (${pluginLoadErrors.length}异常)`
                  : "插件与运行状态",
            },
          ]}
        />
      </PageHeader>

      {/* 1. 终端皮肤、涨跌语义色与实时交互偏好 */}
      {settingsTab === "appearance" && (
      <>
      <Panel
        title="外观皮肤与实时交互偏好"
        meta="6 套金融级深浅皮肤 · 切换后全站与图表零闪烁热重载并持久化至本地"
      >
        {/* 主题皮肤与涨跌色模式 */}
        <div className="space-y-3 border-b border-line bg-panel p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-fg-strong">终端主题皮肤（6 套专业预设）</div>
              <div className="mt-0.5 text-xs text-faint">
                也可在顶部状态栏随时一键切换或悬停预览
              </div>
            </div>
            <Segmented<QuoteColorMode>
              size="sm"
              ariaLabel="涨跌语义色切换"
              value={quoteColorMode}
              onChange={setQuoteColorMode}
              options={QUOTE_MODE_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
            />
          </div>
          <div className="grid grid-cols-2 gap-2 @[640px]/main:grid-cols-3 @[1020px]/main:grid-cols-6">
            {THEME_CATALOG.map((item) => {
              const active = item.id === theme;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTheme(item.id)}
                  className={`flex flex-col gap-1.5 rounded-[var(--radius-md)] border p-2.5 text-left transition-colors ${
                    active
                      ? "border-accent bg-accent-soft text-fg-strong"
                      : "border-line bg-canvas/55 text-muted hover:border-line-hover hover:text-fg"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-xs font-semibold">{item.name}</span>
                    <span
                      className="flex h-3.5 w-8 shrink-0 overflow-hidden rounded-xs border border-line-strong"
                      aria-hidden="true"
                    >
                      <span className="h-full flex-1" style={{ background: item.canvas }} />
                      <span className="h-full flex-1" style={{ background: item.panel }} />
                      <span className="h-full w-2.5" style={{ background: item.accent }} />
                    </span>
                  </div>
                  <span className="truncate text-2xs text-faint">{item.subtitle}</span>
                </button>
              );
            })}
          </div>

          {/* 自定义涨跌色与界面强调色工作台 */}
          <div className="space-y-2.5 rounded-[var(--radius-md)] border border-line bg-canvas/55 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-xs font-semibold text-fg-strong">
                  涨跌语义色与自定义色板（默认红涨绿跌 · 联动 K 线、ECharts 与全站多空指标）
                </div>
                <div className="mt-0.5 text-2xs text-faint">
                  支持自由调整上涨/看多、下跌/看空、平盘中性及界面强调色，修改后立即热重载并本地持久化
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {CUSTOM_QUOTE_PRESETS.map((p) => {
                  const useUp = activeThemeMeta.isLight ? p.lightUp : p.up;
                  const useDown = activeThemeMeta.isLight ? p.lightDown : p.down;
                  const useFlat = activeThemeMeta.isLight ? p.lightFlat : p.flat;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => {
                        setHexDrafts({});
                        setQuoteColorMode("custom");
                        setCustomQuoteColors({ up: useUp, down: useDown, flat: useFlat });
                        toast.ok(`已应用「${p.name}」配色`, { durationMs: 1800 });
                      }}
                      className="inline-flex items-center gap-1.5 rounded-sm border border-line bg-panel px-2 py-1 text-2xs text-muted hover:border-line-hover hover:text-fg-strong"
                      title={p.desc}
                    >
                      <span className="h-2 w-2 rounded-full" style={{ background: useUp }} />
                      <span className="h-2 w-2 rounded-full" style={{ background: useDown }} />
                      <span>{p.name}</span>
                    </button>
                  );
                })}
                <Button
                  size="sm"
                  onClick={() => {
                    setHexDrafts({});
                    resetCustomQuoteColors();
                    toast.ok("已恢复 A 股默认红涨绿跌与当前皮肤默认强调色", { durationMs: 1800 });
                  }}
                >
                  恢复默认
                </Button>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {(
                [
                  { key: "up", label: "上涨 / 看多 / 顺风色", hint: "--color-up" },
                  { key: "down", label: "下跌 / 看空 / 逆风色", hint: "--color-down" },
                  { key: "flat", label: "平盘 / 中性色", hint: "--color-flat" },
                ] as const
              ).map(({ key, label, hint }) => {
                const curVal = isValidHexColor(customQuoteColors[key])
                  ? customQuoteColors[key]
                  : DEFAULT_CUSTOM_QUOTE_COLORS[key];
                const inputVal = hexDrafts[key] ?? curVal;
                const draftInvalid = hexDrafts[key] !== undefined && normalizeHexColor(hexDrafts[key]) === null;
                return (
                  <div
                    key={key}
                    className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-panel px-2.5 py-2"
                  >
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-fg-strong">{label}</div>
                      <div className={`num text-2xs ${draftInvalid ? "text-danger" : "text-faint"}`}>
                        {draftInvalid ? "请输入 #RRGGBB" : hint}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="color"
                        aria-label={`选择${label}`}
                        value={curVal}
                        onChange={(e) => {
                          setHexDrafts((d) => ({ ...d, [key]: undefined }));
                          setQuoteColorMode("custom");
                          setCustomQuoteColors({ [key]: e.target.value });
                        }}
                        className="h-6 w-7 cursor-pointer rounded-sm border border-line-strong bg-transparent p-0"
                      />
                      <input
                        type="text"
                        aria-invalid={draftInvalid}
                        value={inputVal}
                        onChange={(e) => {
                          const v = e.target.value;
                          setHexDrafts((d) => ({ ...d, [key]: v }));
                          const norm = normalizeHexColor(v);
                          if (norm && v.trim().replace(/^#/, "").length === 6) {
                            setQuoteColorMode("custom");
                            setCustomQuoteColors({ [key]: norm });
                          }
                        }}
                        onBlur={() => {
                          const raw = hexDrafts[key];
                          if (raw !== undefined) {
                            const norm = normalizeHexColor(raw);
                            if (norm) {
                              setQuoteColorMode("custom");
                              setCustomQuoteColors({ [key]: norm });
                            } else {
                              toast.warn("HEX 色值无效，已回滚至上次有效颜色", { durationMs: 1800 });
                            }
                            setHexDrafts((d) => ({ ...d, [key]: undefined }));
                          }
                        }}
                        maxLength={7}
                        className={`num w-[74px] rounded-sm border bg-canvas px-1.5 py-1 text-2xs text-fg focus:outline-none ${
                          draftInvalid ? "border-danger" : "border-line focus:border-accent"
                        }`}
                      />
                    </div>
                  </div>
                );
              })}

              {/* 可选全局强调色 */}
              {(() => {
                const pickerVal = isValidHexColor(customQuoteColors.accent)
                  ? customQuoteColors.accent
                  : activeThemeMeta.accent;
                const inputVal = hexDrafts.accent ?? customQuoteColors.accent;
                const draftInvalid =
                  hexDrafts.accent !== undefined &&
                  hexDrafts.accent.trim() !== "" &&
                  normalizeHexColor(hexDrafts.accent) === null;
                return (
                  <div className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-panel px-2.5 py-2">
                    <div className="min-w-0">
                      <div className="truncate text-xs font-medium text-fg-strong">
                        界面强调色（可选）
                      </div>
                      <div className="text-2xs text-faint">
                        {isValidHexColor(customQuoteColors.accent) ? (
                          <button
                            type="button"
                            onClick={() => {
                              setHexDrafts((d) => ({ ...d, accent: undefined }));
                              setCustomQuoteColors({ accent: "" });
                            }}
                            className="text-accent hover:underline"
                          >
                            恢复皮肤原色
                          </button>
                        ) : (
                          "当前跟随主题皮肤"
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="color"
                        aria-label="选择自定义界面强调色"
                        value={pickerVal}
                        onChange={(e) => {
                          setHexDrafts((d) => ({ ...d, accent: undefined }));
                          setCustomQuoteColors({ accent: e.target.value });
                        }}
                        className="h-6 w-7 cursor-pointer rounded-sm border border-line-strong bg-transparent p-0"
                      />
                      <input
                        type="text"
                        aria-invalid={draftInvalid}
                        placeholder={activeThemeMeta.accent}
                        value={inputVal}
                        onChange={(e) => {
                          const v = e.target.value;
                          setHexDrafts((d) => ({ ...d, accent: v }));
                          if (v.trim() === "") {
                            setCustomQuoteColors({ accent: "" });
                          } else {
                            const norm = normalizeHexColor(v);
                            if (norm && v.trim().replace(/^#/, "").length === 6) {
                              setCustomQuoteColors({ accent: norm });
                            }
                          }
                        }}
                        onBlur={() => {
                          const raw = hexDrafts.accent;
                          if (raw !== undefined) {
                            if (raw.trim() === "") {
                              setCustomQuoteColors({ accent: "" });
                            } else {
                              const norm = normalizeHexColor(raw);
                              if (norm) {
                                setCustomQuoteColors({ accent: norm });
                              } else {
                                toast.warn("强调色 HEX 无效，已回滚", { durationMs: 1800 });
                              }
                            }
                            setHexDrafts((d) => ({ ...d, accent: undefined }));
                          }
                        }}
                        maxLength={7}
                        className={`num w-[74px] rounded-sm border bg-canvas px-1.5 py-1 text-2xs text-fg placeholder:text-faint focus:outline-none ${
                          draftInvalid ? "border-danger" : "border-line focus:border-accent"
                        }`}
                      />
                    </div>
                  </div>
                );
              })()}
            </div>

            {/* 实时预览条 */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-panel px-3 py-2 text-xs">
              <div className="num flex flex-wrap items-center gap-3">
                <span className="text-muted">实时效果预览：</span>
                <span className="up rounded-xs bg-up/10 px-1.5 py-0.5 font-semibold">
                  +5.68% 涨 / 看多共振
                </span>
                <span className="flat rounded-xs border border-line px-1.5 py-0.5">
                  0.00% 平盘中性
                </span>
                <span className="down rounded-xs bg-down/10 px-1.5 py-0.5 font-semibold">
                  -3.12% 跌 / 承压逆风
                </span>
              </div>
              <span className="tag border-accent text-2xs text-accent">
                模式：{QUOTE_MODE_OPTIONS.find((o) => o.value === quoteColorMode)?.label ?? quoteColorMode}
              </span>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-px bg-line @[760px]/main:grid-cols-2 @[1080px]/main:grid-cols-4">
          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[140px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">底部实时行情脉冲带</div>
              <div className="mt-0.5 text-xs text-faint">
                在窗口底部 28px 常驻核心指数、小盘差与数据源状态（快捷键 [）
              </div>
            </div>
            <Switch
              ariaLabel="底部实时行情脉冲带开关"
              on={showBottomTape}
              onChange={() => setShowBottomTape(!showBottomTape)}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[160px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">表格与控件密度</div>
              <div className="mt-0.5 text-xs text-faint">
                紧凑模式将行高由 34px 收敛为 28px，单屏可多容纳约 20% 标的行
              </div>
            </div>
            <Segmented<Density>
              size="sm"
              ariaLabel="界面密度切换"
              value={density}
              onChange={setDensity}
              options={[
                { value: "standard", label: "标准" },
                { value: "compact", label: "紧凑" },
              ]}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[160px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">盘中自适应自动刷新</div>
              <div className="mt-0.5 text-xs text-faint">
                开启后按竞价/连续交易时段自动轮询，切到后台标签页自动暂停
                {overrideCount > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      Object.keys(refreshOverrides).forEach((k) => setRefreshOverride(k, undefined));
                      toast.ok("已恢复全部页面的默认时段轮询策略", { durationMs: 2000 });
                    }}
                    className="ml-1.5 text-accent hover:underline"
                  >
                    (重置 {overrideCount} 个页面自定义频率)
                  </button>
                )}
              </div>
            </div>
            <Switch
              ariaLabel="盘中自动刷新总开关"
              on={autoRefresh}
              onChange={() => setAutoRefresh(!autoRefresh)}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 bg-panel p-3.5">
            <div className="min-w-[160px] flex-1">
              <div className="text-sm font-semibold text-fg-strong">实时报价跳动闪烁</div>
              <div className="mt-0.5 text-xs text-faint">
                WebSocket 推送价格变动时触发 600ms 红/绿微弱底色脉冲
              </div>
            </div>
            <Switch
              ariaLabel="报价跳动闪烁开关"
              on={tickFlash}
              onChange={() => setTickFlash(!tickFlash)}
            />
          </div>
        </div>
      </Panel>

      <DesktopUpdatePanel />

      <Panel
        title={
          <span className="inline-flex items-center gap-1.5">
            <Lock className="h-3.5 w-3.5 text-accent" />
            远程外部访问密钥（X-API-Key）
          </span>
        }
        meta="仅存当前浏览器 localStorage · 当后端通过局域网/公网部署并启用 ALPHAPULSE_EXTERNAL_API_KEY 时自动随 REST、WebSocket 与 SSE 请求注入"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const trimmed = externalApiKey.trim();
            setExternalApiKey(trimmed);
            refreshMarketConnection();
            setExternalApiKeyState(trimmed);
            void queryClient.invalidateQueries();
            toast.ok(trimmed ? "外部访问密钥已保存，正在刷新受保护接口" : "已清空外部访问密钥");
          }}
          className="flex flex-wrap items-center gap-2 p-3.5"
        >
          <SecretInput
            value={externalApiKey}
            onChange={(e) => setExternalApiKeyState(e.target.value)}
            placeholder="本机访问无需填写；远程部署时填入后端 ALPHAPULSE_EXTERNAL_API_KEY"
            className="min-w-[260px] flex-1"
          />
          <Button type="submit" size="sm" variant="primary">
            保存密钥
          </Button>
          {externalApiKey && (
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setExternalApiKey("");
                refreshMarketConnection();
                setExternalApiKeyState("");
                void queryClient.invalidateQueries();
                toast.info("已清除本地外部访问密钥");
              }}
            >
              清除
            </Button>
          )}
        </form>
      </Panel>
      </>
      )}

      {/* 2. 模型网关 */}
      </>);
}
