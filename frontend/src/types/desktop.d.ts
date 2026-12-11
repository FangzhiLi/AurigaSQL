import type { DataEngine } from "../api/bff";

declare global {
  interface Window {
    aurigaDesktop?: {
      platform: NodeJS.Platform;
      /** Only in development, where the page and the backend have different addresses. */
      backendBase?: string;
      selectDatabaseFile?: (engine: Extract<DataEngine, "sqlite" | "duckdb">) => Promise<string>;
      restartBackend?: () => Promise<{ ok: boolean; message?: string }>;
    };
  }
}

export {};
