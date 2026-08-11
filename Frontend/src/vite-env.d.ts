/// <reference types="vite/client" />
/// <reference types="vite-plugin-pwa/client" />
// Typed access to the env vars this app actually reads - without this every
// import.meta.env.* is `any` and poisons its consumers.
interface ImportMetaEnv {
    readonly VITE_API_BASE_URL?: string;
    readonly VITE_SENTRY_DSN?: string;
}

interface ImportMeta {
    readonly env: ImportMetaEnv;
}
