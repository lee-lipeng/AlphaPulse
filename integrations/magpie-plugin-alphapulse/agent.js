/**
 * AlphaPulse 官方 Magpie 生态 Agent 插件
 *
 * 遵循 yetone/magpie 与 magpie-community/plugins 规范：
 * - 允许 Magpie 在菜单栏 / 托盘 / TUI / WebUI 中发现并管理 AlphaPulse；
 * - 切换模型或路由组时，原子更新 ~/.alphapulse-v1/llm-v1.json，AlphaPulse 后端自动热重载生效。
 */

export const agent = {
  id: "alphapulse",
  name: "AlphaPulse",
  // 若本地配置了 alphapulse CLI 入口，可供 Magpie 自动检测安装状态
  bin: "alphapulse",
  // AlphaPulse 声明式 LLM 配置文件路径（支持 JSON 热监听）
  config: "~/.alphapulse-v1/llm-v1.json",
  // 主默认模型字段名，对应 LiteLLM 模型标识符
  model: "default_model",
  // 通过 Magpie OpenAI 兼容网关转发时，LiteLLM 统一添加 openai/ 前缀
  prefix: "openai/",
  // 供 Magpie 网关识别来源流量、执行分流与日志追踪的 User-Agent 特征
  ua: ["alphapulse", "litellm"],
};

/**
 * 当用户在 Magpie 中激活或切换 AlphaPulse 绑定的模型/路由组时触发。
 * 返回需写入 ~/.alphapulse-v1/llm-v1.json 的键值映射。
 *
 * @param {object} params
 * @param {{ url: string, v1: string, key: string }} params.gateway Magpie 本地网关坐标
 * @param {string} params.model 当前选中的模型 ID
 * @param {string[]} [params.models] 当前网关可用模型列表
 * @returns {Record<string, unknown>}
 */
export function connect({ gateway, model, models }) {
  const normalizedModel =
    model && !model.startsWith("openai/") ? `openai/${model}` : model;

  return {
    gateway_mode: "magpie",
    api_base: gateway.v1,
    api_key: gateway.key,
    ...(normalizedModel ? { default_model: normalizedModel } : {}),
    magpie_gateway_url: gateway.url,
    available_models_snapshot: Array.isArray(models) ? models.slice(0, 50) : [],
  };
}
