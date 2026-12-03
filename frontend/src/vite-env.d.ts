/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_BFF_BASE_URL?: string;
  readonly VITE_SHOW_DEMO_RESET?: string; // "true" shows Reset for changed demo databases
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
