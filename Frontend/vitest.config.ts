import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'url';

/**
 * A separate config, not a `test` block inside vite.config.ts.
 *
 * The reason is simple: vite.config.ts wires up sentryVitePlugin (which
 * reaches for a release token), VitePWA (which generates a service worker)
 * and the React Compiler. Tests need none of that, while each one slows
 * startup and can fail without env vars the test environment does not have.
 */
export default defineConfig({
    plugins: [react()],

    resolve: {
        alias: {
            '@': fileURLToPath(new URL('./src', import.meta.url)),
        },
    },

    test: {
        environment: 'jsdom',
        setupFiles: ['./src/test/setup.ts'],
        css: false,
        // Explicit import { describe, it, expect } in every file instead of
        // globals: it is visible where things come from, and no separate
        // types block is needed in tsconfig.
        globals: false,
        include: ['src/**/*.test.{ts,tsx}'],
        coverage: {
            provider: 'v8',
            reporter: ['text-summary'],
            include: ['src/**'],
            exclude: ['src/test/**', 'src/**/*.test.*', 'src/vite-env.d.ts'],
            // Measured reality (2026-08-11) over the WHOLE tree, not an aspiration:
            // the previous scope counted only api/ui/hooks and flattered the number.
            // Raise these as Phase E lands tests; never lower them.
            thresholds: {
                statements: 18,
                branches: 13,
                functions: 11,
                lines: 19,
            },
        },
    },
});
