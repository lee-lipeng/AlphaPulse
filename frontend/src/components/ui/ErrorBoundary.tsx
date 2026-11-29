/**
 * 路由级与面板级错误边界（ErrorBoundary）：
 * - 捕获任意页面渲染异常或懒加载 chunk 网络失败，将故障隔离在当前工作区内，不波及侧边栏与顶栏；
 * - 自动识别动态模块加载失败并引导用户刷新获取最新静态资源。
 */

import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertCircle, RefreshCw } from "lucide-react";

interface Props {
  children: ReactNode;
  resetKey?: string;
}

interface State {
  error: Error | null;
}

function isChunkLoadError(err: Error): boolean {
  const msg = err.message || "";
  return (
    msg.includes("Failed to fetch dynamically imported module") ||
    msg.includes("Importing a module script failed") ||
    err.name === "ChunkLoadError"
  );
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidUpdate(prevProps: Props) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("[AlphaPulse ErrorBoundary]", error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;

    const chunkFailed = isChunkLoadError(error);
    return (
      <section role="alert" className="panel mx-auto my-8 max-w-lg p-5">
        <div className="flex items-start gap-3">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />
          <div className="min-w-0 flex-1 space-y-2">
            <h2 className="text-md font-semibold text-fg-strong">
              {chunkFailed ? "模块静态资源已更新或加载中断" : "当前工作台渲染出现异常"}
            </h2>
            <p className="text-sm leading-relaxed text-muted">
              {chunkFailed
                ? "检测到前端模块分片加载失败，刷新页面即可载入最新版本。"
                : "异常已被隔离在当前视图内，其他工作台与实时行情连接不受影响。"}
            </p>
            <pre className="num max-h-28 overflow-auto rounded-[2px] border border-line bg-canvas px-2.5 py-1.5 text-xs text-faint">
              {error.message || String(error)}
            </pre>
            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  if (chunkFailed) window.location.reload();
                  else this.setState({ error: null });
                }}
                className="btn btn-primary"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                {chunkFailed ? "刷新应用" : "重新渲染此页"}
              </button>
              {!chunkFailed && (
                <button
                  type="button"
                  onClick={() => window.location.reload()}
                  className="btn"
                >
                  整页重载
                </button>
              )}
            </div>
          </div>
        </div>
      </section>
    );
  }
}
