import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import { App } from "./App";
import { queryClient } from "./lib/queryClient";
import { applyDensity, applyTheme, useSettings } from "./stores/settings";
import "./index.css";

// 首屏挂载前同步主题、涨跌语义色与界面密度令牌，杜绝浅色模式闪黑 FOUC
const initState = useSettings.getState();
applyTheme(initState.theme, initState.quoteColorMode, initState.customQuoteColors);
applyDensity(initState.density);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>
);
