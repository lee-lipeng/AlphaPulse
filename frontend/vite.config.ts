import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

function localPort(value: string | undefined, fallback: number): number {
  if (!value?.trim()) return fallback;
  const port = Number(value);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("开发端口必须是 1 至 65535 的整数");
  }
  return port;
}

// 与本地后端共用端口设置，只在 Vite 配置进程读取，不向浏览器注入后端环境变量。
const ports = loadEnv("development", "../backend", ["ALPHAPULSE_PORT", "ALPHAPULSE_WEB_PORT"]);
const backend = "127.0.0.1:" + localPort(ports.ALPHAPULSE_PORT, 18000);

/**
 * Vite 构建配置：
 * - 开发态将 /api 与 /ws 代理至本地 Python 3.12 FastAPI 后端；
 * - 函数式 manualChunks 保留 echarts/core 按需 Tree-shaking 成果，独立分包框架与两套图表引擎。
 */
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "127.0.0.1",
    port: localPort(ports.ALPHAPULSE_WEB_PORT, 15173),
    strictPort: true,
    warmup: {
      clientFiles: ["./src/main.tsx", "./src/index.css", "./src/App.tsx", "./src/pages/OverviewPage.tsx"],
    },
    proxy: {
      "/api": {
        target: "http://" + backend,
        changeOrigin: true,
      },
      "/ws": {
        target: "ws://" + backend,
        ws: true,
      },
    },
  },
  build: {
    target: "es2022",
    sourcemap: false,
    chunkSizeWarningLimit: 1100,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules/echarts") || id.includes("node_modules/zrender")) {
            return "vendor-echarts";
          }
          if (id.includes("node_modules/lightweight-charts") || id.includes("node_modules/fancy-canvas")) {
            return "vendor-kline";
          }
          if (
            id.includes("node_modules/react/") ||
            id.includes("node_modules/react-dom/") ||
            id.includes("node_modules/react-router") ||
            id.includes("node_modules/@tanstack/react-query")
          ) {
            return "vendor-react";
          }
          return undefined;
        },
      },
    },
  },
});
