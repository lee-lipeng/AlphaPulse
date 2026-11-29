import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import { App } from "./App";
import { queryClient } from "./lib/queryClient";
import { applyDensity, useSettings } from "./stores/settings";
import "./index.css";

// 首屏挂载前同步界面密度令牌，避免闪跳
applyDensity(useSettings.getState().density);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>
);
