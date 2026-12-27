import { marketApi } from "./apiMarket";
import { researchApi } from "./apiResearch";
import { toolsApi } from "./apiTools";
import { derivativesApi } from "./apiDerivatives";
import { evolutionApi } from "./apiEvolution";

export { ApiError, downloadApiFile, type RequestOptions } from "./apiClient";
export * from "./apiStreams";

export const api = {
  ...marketApi,
  ...researchApi,
  ...toolsApi,
  ...derivativesApi,
  ...evolutionApi,
};
