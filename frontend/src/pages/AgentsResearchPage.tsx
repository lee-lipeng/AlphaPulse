/**
 * 多角色多空辩论投研与双向 MCP 生态工作台（AgentsResearchPage, FR-14 · v2.0）：
 * - 新增 7 节点 DAG 状态时间线（等待 / 进行中 / 完成 / 失败），统一图标+语义色表达；
 * - 流式推演期间已完成专家节点支持单独折叠收起，方便聚焦对抗辩论与终审结论；
 * - 修正远端 MCP 在线状态徽章为系统语义色（ok / warn），替代原误用的上涨红。
 */

import { PageHeader, Segmented } from "../components/ui/primitives";
import { renderResearchDesk } from "./AgentsResearchPage.ResearchDesk";
import { useAgentsResearchPageState } from "./AgentsResearchPage.state";

export function AgentsResearchPage() {
  const state = useAgentsResearchPageState();
  const { engineMode, setEngineMode,
  } = state;

  return (
    <div className="space-y-4">
      <PageHeader
        title="AI 多视角深度研报"
        meta="基本面/技术面/资金面/消息面多角度分析 → 多空辩论 → 综合投资建议与风险提示"
      >
        <Segmented<"llm" | "quant">
          size="sm"
          ariaLabel="推演引擎模式"
          value={engineMode}
          onChange={setEngineMode}
          options={[
            { value: "llm", label: "大模型推演 (自动兜底)" },
            { value: "quant", label: "极速量化引擎 (0 Token)" },
          ]}
        />
      </PageHeader>{renderResearchDesk(state)}</div>
  );
}
