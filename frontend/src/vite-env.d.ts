/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL for API requests. Empty (the default) means same-origin, which is what we want. */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
