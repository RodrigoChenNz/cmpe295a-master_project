/// <reference types="vite/client" />

/* The variables this app reads. Declared, so a typo in a component is a
 * type error rather than an undefined at runtime. */
interface ImportMetaEnv {
  /** The API's URL, 'auto' for the console's own host on VITE_API_PORT, or 'origin' for the same origin. */
  readonly VITE_API_URL?: string;
  readonly VITE_WS_URL?: string;
  readonly VITE_API_PORT?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
