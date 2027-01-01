/**
 * 系统配置页（SettingsPage · v2.0）：
 * 1. 终端界面与实时交互偏好（标准/紧凑密度模式、盘中自动轮询总开关、报价跳动闪烁开关）；
 * 2. 模型网关（Magpie 本地网关探测与接管 / LiteLLM 多供应商直连，支持 Ctrl+S 保存）；
 * 3. 免费数据源健康监控与同花顺·扶摇掩码密钥配置；
 * 4. 已注册插件启停治理。
 */

import { Save } from "lucide-react";
import { Button, Field, Input, Kbd, SecretInput, Segmented, Select } from "../components/ui/primitives";
import { renderProviders } from "./SettingsPage.Providers";
import { renderPreferences } from "./SettingsPage.Preferences";
import { useSettingsPageState } from "./SettingsPage.state";

export function SettingsPage() {
  const state = useSettingsPageState();
  const { gatewayMode, setGatewayMode, magpieUrl, setMagpieUrl, defaultModel, setDefaultModel, fastModel,
    setFastModel, reasoningModel, setReasoningModel, setKeyDraft, setBaseDraft, magpieModels,
    manualModelInput, setManualModelInput, hydratedLlm, busyAction, settingsTab, llmQuery,
    diagnostics, toMagpieModelValue, providerPrefix, directKey, directBase, saveLLMConfig,
    handleProbeMagpie, handleTestLLM, llmCfg, presets,
  } = state;

  return (
    <div className="space-y-4">{renderPreferences(state)}{settingsTab === "llm" && (
      <>
      {diagnostics && (
        <section className="panel flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-medium text-fg-strong">当日 LLM Token 预算</span>
            <span className="num text-muted">
              已消耗{" "}
              <strong className="text-fg-strong">
                {diagnostics.llm_usage.tokens_used.toLocaleString("zh-CN")}
              </strong>{" "}
              /{" "}
              {diagnostics.llm_usage.daily_token_budget > 0
                ? diagnostics.llm_usage.daily_token_budget.toLocaleString("zh-CN")
                : "不限"}
            </span>
            <span className="num text-faint">调用 {diagnostics.llm_usage.requests} 次</span>
          </div>
          {diagnostics.llm_usage.daily_token_budget > 0 && (
            <div className="flex items-center gap-2">
              <div className="h-1.5 w-32 overflow-hidden rounded-full bg-canvas">
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    width: `${Math.min(100, diagnostics.llm_usage.utilization_pct)}%`,
                    background:
                      diagnostics.llm_usage.utilization_pct >= 85
                        ? "var(--color-danger)"
                        : diagnostics.llm_usage.utilization_pct >= 60
                          ? "var(--color-warn)"
                          : "var(--color-accent)",
                  }}
                />
              </div>
              <span className="num text-2xs text-muted">
                {diagnostics.llm_usage.utilization_pct.toFixed(1)}%
              </span>
            </div>
          )}
        </section>
      )}
      {!hydratedLlm && (
        <p role="status" className="text-sm text-muted">
          {llmQuery.isError ? "无法读取现有模型配置，暂不能保存。" : "正在读取现有模型配置…"}
        </p>
      )}
      <section className="panel">
        <div className="panel-head flex-wrap py-1.5">
          <div className="flex items-center gap-3">
            <span className="panel-title">模型网关</span>
            <Segmented
              size="sm"
              ariaLabel="模型网关模式"
              value={gatewayMode}
              onChange={setGatewayMode}
              options={[
                { value: "magpie", label: "Magpie 本地网关" },
                { value: "litellm_direct", label: "LiteLLM 直连" },
              ]}
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              loading={busyAction === "probe-magpie"}
              disabled={Boolean(busyAction)}
              onClick={() => void handleProbeMagpie(true)}
            >
              探测并切入 Magpie
            </Button>
            <Button
              size="sm"
              loading={busyAction === "test-llm"}
              disabled={Boolean(busyAction)}
              onClick={() => void handleTestLLM()}
            >
              测试已保存配置
            </Button>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void saveLLMConfig();
          }}
          className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-2"
        >
          <div className="space-y-3">
            {gatewayMode === "magpie" ? (
              <Field
                label="Magpie 网关地址"
                hint={
                  <>
                    已内置插件{" "}
                    <code className="num text-muted">integrations/magpie-plugin-alphapulse</code>
                    。在 Magpie 中切换模型会自动写入{" "}
                    <code className="num text-muted">
                      {llmCfg?.config_path || "~/.alphapulse-v1/llm-v1.json"}
                    </code>{" "}
                    并热重载。
                  </>
                }
              >
                <Input
                  mono
                  value={magpieUrl}
                  onChange={(e) => setMagpieUrl(e.target.value)}
                />
              </Field>
            ) : (
              <>
                <Field label="直连供应商 API Key（按主力模型前缀匹配，留空沿用已存密钥）">
                  <SecretInput
                    value={directKey}
                    onChange={(e) => setKeyDraft({ provider: providerPrefix, value: e.target.value })}
                    placeholder="Ollama 本地模型可留空"
                  />
                </Field>
                <Field label="自定义 API Base（可选）">
                  <Input
                    mono
                    value={directBase}
                    onChange={(e) => setBaseDraft({ provider: providerPrefix, value: e.target.value })}
                    placeholder="例如本地 Ollama：http://127.0.0.1:11434"
                  />
                </Field>
                {llmCfg && Object.keys(llmCfg.direct_providers).length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(llmCfg.direct_providers).map(([pid, info]) => (
                      <span key={pid} className="tag num">
                        {pid}: {info.has_api_key ? info.api_key_masked : "无 Key"}
                      </span>
                    ))}
                  </div>
                )}
              </>
            )}
          </div>

          <div className="space-y-3">
            {(() => {
              const useMagpieSelect =
                gatewayMode === "magpie" && magpieModels.length > 0 && !manualModelInput;
              const optionItems = magpieModels.map((m) => ({
                label: m,
                value: toMagpieModelValue(m),
              }));
              const hasDefaultInOptions = optionItems.some((o) => o.value === defaultModel);
              const hasFastInOptions =
                !fastModel || optionItems.some((o) => o.value === fastModel);
              const hasReasoningInOptions =
                !reasoningModel || optionItems.some((o) => o.value === reasoningModel);

              return (
                <>
                  <div>
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <label className="label mb-0">
                        主力模型
                        {useMagpieSelect
                          ? `（Magpie 已探测 ${magpieModels.length} 个可用模型）`
                          : "（LiteLLM 格式）"}
                      </label>
                      {gatewayMode === "magpie" && magpieModels.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setManualModelInput((v) => !v)}
                          className="text-xs text-accent hover:underline"
                        >
                          {manualModelInput ? "切回下拉选择" : "改为手动输入"}
                        </button>
                      )}
                    </div>
                    {useMagpieSelect ? (
                      <Select
                        value={defaultModel}
                        onChange={(e) => setDefaultModel(e.target.value)}
                        className="num"
                      >
                        {!hasDefaultInOptions && defaultModel && (
                          <option value={defaultModel}>{defaultModel}（当前配置）</option>
                        )}
                        {optionItems.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      <Input
                        mono
                        value={defaultModel}
                        onChange={(e) => setDefaultModel(e.target.value)}
                      />
                    )}
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <Field label="快速模型（可选）">
                      {useMagpieSelect ? (
                        <Select
                          value={fastModel}
                          onChange={(e) => setFastModel(e.target.value)}
                          className="num"
                        >
                          <option value="">（留空沿用主力模型）</option>
                          {!hasFastInOptions && fastModel && (
                            <option value={fastModel}>{fastModel}</option>
                          )}
                          {optionItems.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <Input
                          mono
                          value={fastModel}
                          onChange={(e) => setFastModel(e.target.value)}
                          placeholder="留空沿用主力"
                        />
                      )}
                    </Field>
                    <Field label="推理模型（可选）">
                      {useMagpieSelect ? (
                        <Select
                          value={reasoningModel}
                          onChange={(e) => setReasoningModel(e.target.value)}
                          className="num"
                        >
                          <option value="">（留空沿用主力模型）</option>
                          {!hasReasoningInOptions && reasoningModel && (
                            <option value={reasoningModel}>{reasoningModel}</option>
                          )}
                          {optionItems.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <Input
                          mono
                          value={reasoningModel}
                          onChange={(e) => setReasoningModel(e.target.value)}
                          placeholder="deepseek/deepseek-reasoner"
                        />
                      )}
                    </Field>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                    {gatewayMode === "magpie" ? (
                      <div className="flex items-center gap-2 text-xs text-faint">
                        <span>
                          {magpieModels.length > 0
                            ? `下拉列表已同步 Magpie /v1/models（共 ${magpieModels.length} 项）`
                            : "点击右上角「探测并切入 Magpie」自动获取可用模型下拉列表"}
                        </span>
                      </div>
                    ) : (
                      <div className="flex flex-wrap gap-1.5">
                        {presets.slice(0, 6).map((p) => (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() => setDefaultModel(p.example_models[0])}
                            className="tag transition-colors hover:border-line-hover hover:text-fg-strong"
                          >
                            {p.name.replace(/\s*\(.*\)$/, "")}
                          </button>
                        ))}
                      </div>
                    )}
                    <Button
                      type="submit"
                      variant="primary"
                      loading={busyAction === "save-llm"}
                      disabled={!hydratedLlm || Boolean(busyAction)}
                    >
                      {busyAction !== "save-llm" && <Save className="h-3 w-3" />}
                      保存配置 <Kbd className="ml-1">Ctrl+S</Kbd>
                    </Button>
                  </div>
                </>
              );
            })()}
          </div>
        </form>
      </section>
      </>
      )}{renderProviders(state)}</div>
  );
}
