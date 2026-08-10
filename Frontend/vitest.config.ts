import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'url';

/**
 * Окремий конфіг, а не блок `test` усередині vite.config.ts.
 *
 * Причина проста: у vite.config.ts підключені sentryVitePlugin (лізе по
 * токен релізу), VitePWA (генерує service worker) і React Compiler. Жодне
 * з цього тестам не потрібне, зате кожне сповільнює запуск і може впасти
 * без змінних оточення, яких у тестовому середовищі немає.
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
        // Явні import { describe, it, expect } у кожному файлі замість
        // глобалів: так видно, звідки що береться, і не треба тягнути
        // окремий блок types у tsconfig.
        globals: false,
        include: ['src/**/*.test.{ts,tsx}'],
        coverage: {
            provider: 'v8',
            reporter: ['text-summary'],
            include: ['src/**'],
            exclude: ['src/test/**', 'src/**/*.test.*', 'src/vite-env.d.ts'],
            // Measured reality (2026-08-10) over the WHOLE tree, not an aspiration:
            // the previous scope counted only api/ui/hooks and flattered the number.
            // Raise these as Phase E lands tests; never lower them.
            thresholds: {
                statements: 11,
                branches: 10,
                functions: 8,
                lines: 11,
            },
        },
    },
});
