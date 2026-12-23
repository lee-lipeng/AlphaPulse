/**
 * AlphaPulse 应用路由总入口（Data Router 架构 + 自定义路由级 errorElement + 按需代码分割）。
 */

import { Suspense, lazy, useCallback, useState, type ReactNode } from "react";
import {
  Navigate,
  RouterProvider,
  createBrowserRouter,
  isRouteErrorResponse,
  useLocation,
  useRouteError,
} from "react-router-dom";
import { AlertCircle, RefreshCw } from "lucide-react";
import { DesktopBootScreen } from "./components/layout/DesktopBootScreen";
import { TerminalLayout } from "./components/layout/TerminalLayout";
import { ErrorBoundary, SkeletonMetrics, SkeletonTable } from "./components/ui/primitives";
import { isTauriRuntime } from "./lib/env";
import { queryClient } from "./lib/queryClient";
import type { SystemHealth } from "./types/market";

const OverviewPage = lazy(() =>
  import("./pages/OverviewPage").then((m) => ({ default: m.OverviewPage }))
);

const IntradayStrategyPage = lazy(() =>
  import("./pages/IntradayStrategyPage").then((m) => ({ default: m.IntradayStrategyPage }))
);
const AuctionPage = lazy(() =>
  import("./pages/AuctionPage").then((m) => ({ default: m.AuctionPage }))
);
const AnomalyCapitalPage = lazy(() =>
  import("./pages/AnomalyCapitalPage").then((m) => ({ default: m.AnomalyCapitalPage }))
);
const SectorLinkagePage = lazy(() =>
  import("./pages/SectorLinkagePage").then((m) => ({ default: m.SectorLinkagePage }))
);
const SentimentLadderPage = lazy(() =>
  import("./pages/SentimentLadderPage").then((m) => ({ default: m.SentimentLadderPage }))
);
const DailyReviewPage = lazy(() =>
  import("./pages/DailyReviewPage").then((m) => ({ default: m.DailyReviewPage }))
);
const TrendSidesPage = lazy(() =>
  import("./pages/TrendSidesPage").then((m) => ({ default: m.TrendSidesPage }))
);
const GlobalMacroPage = lazy(() =>
  import("./pages/GlobalMacroPage").then((m) => ({ default: m.GlobalMacroPage }))
);
const NationalEtfPage = lazy(() =>
  import("./pages/NationalEtfPage").then((m) => ({ default: m.NationalEtfPage }))
);
const OptionsDerivativesPage = lazy(() =>
  import("./pages/OptionsDerivativesPage").then((m) => ({ default: m.OptionsDerivativesPage }))
);
const NewsCatalystPage = lazy(() =>
  import("./pages/NewsCatalystPage").then((m) => ({ default: m.NewsCatalystPage }))
);
const ScreenerPage = lazy(() =>
  import("./pages/ScreenerPage").then((m) => ({ default: m.ScreenerPage }))
);
const AgentsResearchPage = lazy(() =>
  import("./pages/AgentsResearchPage").then((m) => ({ default: m.AgentsResearchPage }))
);
const TechnicalPage = lazy(() =>
  import("./pages/TechnicalPage").then((m) => ({ default: m.TechnicalPage }))
);
const NotificationsPage = lazy(() =>
  import("./pages/NotificationsPage").then((m) => ({ default: m.NotificationsPage }))
);
const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage }))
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
            <pre className="num max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-[2px] border border-line bg-canvas px-2.5 py-1.5 text-xs text-faint">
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
                返回市场全景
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

const router = createBrowserRouter([
  {
    element: <TerminalLayout />,
    errorElement: <RouteErrorFallback />,
    children: [
      { path: "/", element: <LazyBoundary><OverviewPage /></LazyBoundary> },
      { path: "/intraday", element: <LazyBoundary><IntradayStrategyPage /></LazyBoundary> },
      { path: "/auction", element: <LazyBoundary><AuctionPage /></LazyBoundary> },
      { path: "/anomaly", element: <LazyBoundary><AnomalyCapitalPage /></LazyBoundary> },
      { path: "/linkage", element: <LazyBoundary><SectorLinkagePage /></LazyBoundary> },
      { path: "/sentiment", element: <LazyBoundary><SentimentLadderPage /></LazyBoundary> },
      { path: "/review", element: <LazyBoundary><DailyReviewPage /></LazyBoundary> },
      { path: "/trend", element: <LazyBoundary><TrendSidesPage /></LazyBoundary> },
      { path: "/global-macro", element: <LazyBoundary><GlobalMacroPage /></LazyBoundary> },
      { path: "/national-etf", element: <LazyBoundary><NationalEtfPage /></LazyBoundary> },
      { path: "/options", element: <LazyBoundary><OptionsDerivativesPage /></LazyBoundary> },
      { path: "/news", element: <LazyBoundary><NewsCatalystPage /></LazyBoundary> },
      { path: "/screener", element: <LazyBoundary><ScreenerPage /></LazyBoundary> },
      { path: "/agents", element: <LazyBoundary><AgentsResearchPage /></LazyBoundary> },
      { path: "/technical", element: <LazyBoundary><TechnicalPage /></LazyBoundary> },
      { path: "/technical/:symbol", element: <LazyBoundary><TechnicalPage /></LazyBoundary> },
      { path: "/notifications", element: <LazyBoundary><NotificationsPage /></LazyBoundary> },
      { path: "/settings", element: <LazyBoundary><SettingsPage /></LazyBoundary> },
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

  return <RouterProvider router={router} />;
}

export default App;
