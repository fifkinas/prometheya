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
        // 15 s rather than the 5 s default (11.09.2026): the post-rights
        // confirm test flaked at 5 s when the full suite ran with four
        // workers on this machine — a slow runner, not a slow screen. A test
        // that genuinely hangs still fails, only later.
        testTimeout: 15000,
        coverage: {
            provider: 'v8',
            reporter: ['text-summary'],
            include: ['src/**'],
            exclude: ['src/test/**', 'src/**/*.test.*', 'src/vite-env.d.ts'],
            // Measured reality over the WHOLE tree, not an aspiration: an
            // earlier scope counted only api/ui/hooks and flattered the number.
            // Raise these as new tests land; never lower them.
            //
            // 2026-08-25: 65.43 / 59.92 / 56.77 / 66.50, set a few points under
            // so an honest refactor does not fail the build while a whole
            // untested screen still does. The old floor said 21 — measured on
            // 2026-08-11 and left behind by every batch of tests since, which
            // is what a floor nobody runs turns into. It is a gate now: `pr.yml`
            // runs `npm run test:coverage` on every push to `dev`.
            thresholds: {
                statements: 63,
                branches: 57,
                functions: 54,
                lines: 64,
            },
        },
    },
});
