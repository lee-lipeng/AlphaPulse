/**
 * AlphaPulse v5.0 十大高内聚复合工作台路由容器（WorkspaceHubs）：
 * 将原先分散的 19 个页面按真实交易动线聚合为 10 个核心工作台，所有子视图按需懒加载。
 */

import { lazy } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Bell,
  ClipboardCheck,
  Code2,
  Compass,
  Cpu,
  Crosshair,
  Flame,
  Globe,
  Grid2x2,
  Landmark,
  Newspaper,
  Radar,
  Scale,
  Settings,
  Sliders,
  TrendingUp,
} from "lucide-react";
import { WorkspaceHub } from "../components/layout/WorkspaceHub";
import { OpenApiCenterPanel } from "../components/widgets/OpenApiCenterPanel";
import { RuntimeConfigPanel } from "../components/widgets/RuntimeConfigPanel";
import { api } from "../lib/api";
import { queryKeys } from "../lib/queryKeys";

const IntradayStrategyPage = lazy(() =>
  import("./IntradayStrategyPage").then((m) => ({ default: m.IntradayStrategyPage }))
);
const AuctionPage = lazy(() =>
  import("./AuctionPage").then((m) => ({ default: m.AuctionPage }))
);
const MultiMonitorPage = lazy(() =>
  import("./MultiMonitorPage").then((m) => ({ default: m.MultiMonitorPage }))
);
const SentimentLadderPage = lazy(() =>
  import("./SentimentLadderPage").then((m) => ({ default: m.SentimentLadderPage }))
);
const SectorLinkagePage = lazy(() =>
  import("./SectorLinkagePage").then((m) => ({ default: m.SectorLinkagePage }))
);
const AnomalyCapitalPage = lazy(() =>
  import("./AnomalyCapitalPage").then((m) => ({ default: m.AnomalyCapitalPage }))
);
const TrendSidesPage = lazy(() =>
  import("./TrendSidesPage").then((m) => ({ default: m.TrendSidesPage }))
);
const NationalEtfPage = lazy(() =>
  import("./NationalEtfPage").then((m) => ({ default: m.NationalEtfPage }))
);
const OptionsDerivativesPage = lazy(() =>
  import("./OptionsDerivativesPage").then((m) => ({ default: m.OptionsDerivativesPage }))
);
const GlobalMacroPage = lazy(() =>
  import("./GlobalMacroPage").then((m) => ({ default: m.GlobalMacroPage }))
);
const NewsCatalystPage = lazy(() =>
  import("./NewsCatalystPage").then((m) => ({ default: m.NewsCatalystPage }))
);
const DailyReviewPage = lazy(() =>
  import("./DailyReviewPage").then((m) => ({ default: m.DailyReviewPage }))
);
const EvolutionStudioPage = lazy(() =>
  import("./EvolutionStudioPage").then((m) => ({ default: m.EvolutionStudioPage }))
);
const SettingsPage = lazy(() =>
  import("./SettingsPage").then((m) => ({ default: m.SettingsPage }))
);
const NotificationsPage = lazy(() =>
  import("./NotificationsPage").then((m) => ({ default: m.NotificationsPage }))
);

/** 2. 盘中作战室（盘中机会 + 集合竞价 + 多股盯盘墙） */
export function BattleRoomHubPage() {
  const cnTime = new Date().toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "Asia/Shanghai",
  });
  const defaultTab = cnTime >= "08:30" && cnTime <= "09:30" ? "auction" : "intraday";
  return (
    <WorkspaceHub
      defaultTab={defaultTab}
      tabs={[
        { id: "intraday", label: "盘中机会与总闸门", icon: Crosshair, render: () => <IntradayStrategyPage /> },
        { id: "auction", label: "集合竞价与盘前", icon: Activity, render: () => <AuctionPage /> },
        { id: "monitor", label: "多股分时盯盘墙", icon: Grid2x2, render: () => <MultiMonitorPage /> },
      ]}
    />
  );
}

/** 3. 短线情绪与联动（连板情绪 + 板块联动 + 资金异动） */
export function ShortTermHubPage() {
  return (
    <WorkspaceHub
      defaultTab="sentiment"
      tabs={[
        { id: "sentiment", label: "涨停连板与情绪周期", icon: TrendingUp, render: () => <SentimentLadderPage /> },
        { id: "linkage", label: "短线板块分时联动", icon: Radar, render: () => <SectorLinkagePage /> },
        { id: "anomaly", label: "资金异动与主力流", icon: Flame, render: () => <AnomalyCapitalPage /> },
      ]}
    />
  );
}

/** 5. 趋势与大类资产（趋势与行业 RRG + 宽基 ETF 与国家队 + 期权与中金所期指） */
export function MarketsAssetHubPage() {
  return (
    <WorkspaceHub
      defaultTab="trend"
      tabs={[
        { id: "trend", label: "趋势周期与行业 RRG", icon: Compass, render: () => <TrendSidesPage /> },
        { id: "etf", label: "宽基 ETF 与国家队", icon: Landmark, render: () => <NationalEtfPage /> },
        { id: "options", label: "期权波动与中金所期指", icon: Scale, render: () => <OptionsDerivativesPage /> },
      ]}
    />
  );
}

/** 6. 全球宏观与资讯（华尔街五层宏观 + 四源资讯与巨潮公告） */
export function MacroNewsHubPage() {
  return (
    <WorkspaceHub
      defaultTab="global"
      tabs={[
        { id: "global", label: "全球宏观五层终端", icon: Globe, render: () => <GlobalMacroPage /> },
        { id: "news", label: "资讯电报与巨潮公告", icon: Newspaper, render: () => <NewsCatalystPage /> },
      ]}
    />
  );
}

/** 8. 复盘与进化中心（每日复盘与作战计划 + AI 自进化中心） */
export function ReviewEvolutionHubPage() {
  return (
    <WorkspaceHub
      defaultTab="review"
      tabs={[
        { id: "review", label: "每日复盘与交割归因", icon: ClipboardCheck, render: () => <DailyReviewPage /> },
        { id: "evolution", label: "AI 自进化中心", icon: Cpu, render: () => <EvolutionStudioPage /> },
      ]}
    />
  );
}

function OpenApiSettingsTab() {
  const mcpQuery = useQuery({
    queryKey: queryKeys.mcpStatus(),
    queryFn: ({ signal }) => api.getMcpStatus({ signal }),
    refetchOnMount: "always",
    refetchInterval: 30_000,
  });
  return (
    <OpenApiCenterPanel
      activeSymbol="600519.SH"
      mcpStatus={mcpQuery.data}
      loading={mcpQuery.isFetching}
      onRefresh={() => void mcpQuery.refetch()}
    />
  );
}

/** 10. 系统与集成中心（终端设置与数据湖 + 预警与推送 + 开放API/MCP + L1 运行时配置中心） */
export function SystemCenterHubPage() {
  return (
    <WorkspaceHub
      defaultTab="settings"
      tabs={[
        { id: "settings", label: "终端外观、AI 与数据湖", icon: Settings, render: () => <SettingsPage /> },
        { id: "notifications", label: "预警规则与推送渠道", icon: Bell, render: () => <NotificationsPage /> },
        { id: "runtime", label: "L1 运行时配置中心", badge: "热生效", icon: Sliders, render: () => <RuntimeConfigPanel /> },
        { id: "openapi", label: "开放 API 与双向 MCP", icon: Code2, render: () => <OpenApiSettingsTab /> },
      ]}
    />
  );
}
