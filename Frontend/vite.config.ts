import { sentryVitePlugin } from '@sentry/vite-plugin';
import { defineConfig } from 'vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath, URL } from 'url';

export default defineConfig({
    resolve: {
        alias: {
            '@': fileURLToPath(new URL('./src', import.meta.url)),
        },
    },

    plugins: [
        react(),
        babel({ presets: [reactCompilerPreset()] }),

        VitePWA({
            // 'prompt', not 'autoUpdate': in auto mode the pwa client reloads
            // the page by itself the moment a new service worker activates —
            // including when ANOTHER tab activates it — which is the "the site
            // reloads twice a few seconds after opening" the owner reported
            // (28.08.2026). The onNeedRefresh handler in main.tsx was dead
            // code in auto mode; now it is the only update path, and it still
            // reloads unattended screens (kiosk, TV) on its own.
            registerType: 'prompt',
            injectRegister: 'auto',
            workbox: {
                globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2,json}'],
                // three.js is 622 KB raw / 156 KB gzipped and is asked for
                // only by somebody who opened a 3D model. Precaching it would
                // put it on every phone that installs the app, including the
                // director's over 4G, for a picture most sessions never open.
                // Left out of the precache, it is fetched from the server the
                // first time the viewer is mounted and cached by the browser.
                // The station screens (`StationApp-*.js`, the lazy chunk of
                // /station/:code) must stay in the precache: a wall PC has to
                // repaint its station after a Chromium restart while the
                // backend is still booting, so its code comes from the
                // service worker. Never widen this list to it — and never give
                // it a manualChunks group either: a manual chunk pulls in the
                // shared modules it imports, and the entry then loaded the
                // station code on every route (measured 11.09.2026).
                globIgnores: ['**/three-*.js'],
                cleanupOutdatedCaches: true,
                // NetworkOnly, and no cache name: /api used to be NetworkFirst
                // with a 7-day cache, which kept payroll numbers and rosters
                // readable in DevTools on the shared wall tablets long after
                // logout — and served week-old answers on a flaky network.
                // Offline the app shows its own error states; stale personnel
                // data presented as live is worse than an honest failure.
                runtimeCaching: [
                    {
                        urlPattern: /^https?:\/\/.*\/(api)\/.*/i,
                        handler: 'NetworkOnly',
                    },
                ],
            },
            manifest: {
                name: 'Prometheya Factory Hub',
                short_name: 'Prometheya',
                description: 'Система управління виробництвом',
                theme_color: '#09090b',
                background_color: '#09090b',
                display: 'standalone',
                start_url: '/',
                icons: [
                    {
                        src: '/favicon.svg',
                        sizes: '192x192 512x512',
                        type: 'image/svg+xml',
                        purpose: 'any maskable',
                    },
                ],
            },
        }),

        sentryVitePlugin({
            org: 'stas-6t',
            project: 'javascript-react',
        }),
    ],

    server: {
        host: true,
        port: 5173,
        proxy: {
            '/api': {
                target: 'http://backend:8000',
                changeOrigin: true,
            },
            '/ws': {
                target: 'ws://backend:8000',
                ws: true,
            },
        },
    },

    build: {
        sourcemap: true,
        chunkSizeWarningLimit: 1000,
        rollupOptions: {
            output: {
                // A function, not an object: the object form matches by exact module id
                // and silently skipped everything it did not name.
                manualChunks(id) {
                    if (id.includes('node_modules')) {
                        if (id.includes('@sentry')) return 'sentry';
                        // Its own chunk, and asked for only when somebody
                        // opens a model: about 160 KB gzipped that a director
                        // editing a label line must not be made to download.
                        if (id.includes('node_modules/three/')) return 'three';
                        if (
                            id.includes('react') ||
                            id.includes('react-dom') ||
                            id.includes('react-router-dom')
                        )
                            return 'vendor';
                    }
                },
            },
        },
    },
});
