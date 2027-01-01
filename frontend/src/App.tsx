/**
 * AlphaPulse 应用路由总入口（v5.0 十大高内聚工作台架构 + 旧路由 100% 无损重定向 + 按需代码分割）。
 */

import { Suspense, lazy, useCallback, useState, type ReactNode } from "react";
import {
  Navigate,
  RouterProvider,
  createBrowserRouter,
  isRouteErrorResponse,
  useLocation,
  useParams,
  useRouteError,
} from "react-router-dom";
import { AlertCircle, RefreshCw } from "lucide-react";
import { AccessPrompt } from "./components/layout/AccessPrompt";
import { DesktopBootScreen } from "./components/layout/DesktopBootScreen";
import { TerminalLayout } from "./components/layout/TerminalLayout";
import { ErrorBoundary, SkeletonMetrics, SkeletonTable } from "./components/ui/primitives";
import { isTauriRuntime } from "./lib/env";
import { queryClient } from "./lib/queryClient";
import type { SystemHealth } from "./types/market";

const OverviewPage = lazy(() =>
  import("./pages/OverviewPage").then((m) => ({ default: m.OverviewPage }))
);
const BattleRoomHubPage = lazy(() =>
  import("./pages/WorkspaceHubs").then((m) => ({ default: m.BattleRoomHubPage }))
);
const ShortTermHubPage = lazy(() =>
  import("./pages/WorkspaceHubs").then((m) => ({ default: m.ShortTermHubPage }))
);
const TechnicalPage = lazy(() =>
  import("./pages/TechnicalPage").then((m) => ({ default: m.TechnicalPage }))
);
const MarketsAssetHubPage = lazy(() =>
  import("./pages/WorkspaceHubs").then((m) => ({ default: m.MarketsAssetHubPage }))
);
const MacroNewsHubPage = lazy(() =>
  import("./pages/WorkspaceHubs").then((m) => ({ default: m.MacroNewsHubPage }))
);
const ScreenerPage = lazy(() =>
  import("./pages/ScreenerPage").then((m) => ({ default: m.ScreenerPage }))
);
const ReviewEvolutionHubPage = lazy(() =>
  import("./pages/WorkspaceHubs").then((m) => ({ default: m.ReviewEvolutionHubPage }))
);
const AgentsResearchPage = lazy(() =>
  import("./pages/AgentsResearchPage").then((m) => ({ default: m.AgentsResearchPage }))
);
const SystemCenterHubPage = lazy(() =>
  import("./pages/WorkspaceHubs").then((m) => ({ default: m.SystemCenterHubPage }))
);

function RouteSkeleton() {
  return (
    <div className="space-y-4">
      <SkeletonMetrics cols={6} />
      <div className="panel">
        <SkeletonTable rows={8} cols={6} />
      </div>
    </div>
  );
}

function RouteErrorFallback() {
  const err = useRouteError();
  const message = isRouteErrorResponse(err)
    ? `${err.status} ${err.statusText}`
    : err instanceof Error
      ? err.message
      : String(err);

  return (
    <div className="flex min-h-screen w-full items-center justify-center bg-canvas p-4 text-fg">
      <section role="alert" className="panel w-full max-w-lg p-5">
        <div className="flex items-start gap-3">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <div className="min-w-0 flex-1 space-y-2">
            <h1 className="text-md font-semibold text-fg-strong">终端视图渲染异常</h1>
            <p className="text-sm leading-relaxed text-muted">
              已捕获运行时错误，点击下方按钮即可重新加载工作台。
            </p>
            <pre className="num max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-[var(--radius-xs)] border border-line bg-canvas px-2.5 py-1.5 text-xs text-faint">
              {message}
            </pre>
            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="btn btn-primary"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                刷新终端
              </button>
              <a href="/" className="btn">
                返回市场总览
              </a>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

function LazyBoundary({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  return (
    <ErrorBoundary resetKey={pathname}>
      <Suspense fallback={<RouteSkeleton />}>{children}</Suspense>
    </ErrorBoundary>
  );
}

/** 保留旧路由查询参数并无损重定向至对应新复合工作台 Tab */
function LegacyTabRedirect({ toPath, tab }: { toPath: string; tab?: string }) {
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  if (tab && !params.has("tab")) {
    params.set("tab", tab);
  }
  const qs = params.toString();
  return <Navigate to={qs ? `${toPath}?${qs}` : toPath} replace />;
}

function LegacyTechnicalRedirect() {
  const { symbol } = useParams();
  const { search } = useLocation();
  const base = symbol ? `/stock/${encodeURIComponent(symbol)}` : "/stock";
  return <Navigate to={`${base}${search}`} replace />;
}

const router = createBrowserRouter([
  {
    element: <TerminalLayout />,
    errorElement: <RouteErrorFallback />,
    children: [
      // === 十大核心工作台（v5.0） ===
      { path: "/", element: <LazyBoundary><OverviewPage /></LazyBoundary> },
      { path: "/battle", element: <LazyBoundary><BattleRoomHubPage /></LazyBoundary> },
      { path: "/short-term", element: <LazyBoundary><ShortTermHubPage /></LazyBoundary> },
      { path: "/stock", element: <LazyBoundary><TechnicalPage /></LazyBoundary> },
      { path: "/stock/:symbol", element: <LazyBoundary><TechnicalPage /></LazyBoundary> },
      { path: "/markets", element: <LazyBoundary><MarketsAssetHubPage /></LazyBoundary> },
      { path: "/macro", element: <LazyBoundary><MacroNewsHubPage /></LazyBoundary> },
      { path: "/screener", element: <LazyBoundary><ScreenerPage /></LazyBoundary> },
      { path: "/review", element: <LazyBoundary><ReviewEvolutionHubPage /></LazyBoundary> },
      { path: "/research-ai", element: <LazyBoundary><AgentsResearchPage /></LazyBoundary> },
      { path: "/settings", element: <LazyBoundary><SystemCenterHubPage /></LazyBoundary> },

      // === 旧 19 路由 100% 自动兼容重定向 ===
      { path: "/intraday", element: <LegacyTabRedirect toPath="/battle" tab="intraday" /> },
      { path: "/auction", element: <LegacyTabRedirect toPath="/battle" tab="auction" /> },
      { path: "/monitor", element: <LegacyTabRedirect toPath="/battle" tab="monitor" /> },
      { path: "/sentiment", element: <LegacyTabRedirect toPath="/short-term" tab="sentiment" /> },
      { path: "/linkage", element: <LegacyTabRedirect toPath="/short-term" tab="linkage" /> },
      { path: "/anomaly", element: <LegacyTabRedirect toPath="/short-term" tab="anomaly" /> },
      { path: "/technical", element: <LegacyTechnicalRedirect /> },
      { path: "/technical/:symbol", element: <LegacyTechnicalRedirect /> },
      { path: "/trend", element: <LegacyTabRedirect toPath="/markets" tab="trend" /> },
      { path: "/national-etf", element: <LegacyTabRedirect toPath="/markets" tab="etf" /> },
      { path: "/options", element: <LegacyTabRedirect toPath="/markets" tab="options" /> },
      { path: "/global-macro", element: <LegacyTabRedirect toPath="/macro" tab="global" /> },
      { path: "/news", element: <LegacyTabRedirect toPath="/macro" tab="news" /> },
      { path: "/evolution", element: <LegacyTabRedirect toPath="/review" tab="evolution" /> },
      { path: "/agents", element: <LegacyTabRedirect toPath="/research-ai" /> },
      { path: "/notifications", element: <LegacyTabRedirect toPath="/settings" tab="notifications" /> },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
]);

export function App() {
  const isDesktop = isTauriRuntime();
  const [bootReady, setBootReady] = useState(!isDesktop);

  const handleDesktopReady = useCallback((health: SystemHealth) => {
    queryClient.setQueryData(["system-health"], health);
    setBootReady(true);
  }, []);

  if (!bootReady) {
    return <DesktopBootScreen onReady={handleDesktopReady} />;
  }

  return <><RouterProvider router={router} /><AccessPrompt /></>;
}

export default App;
