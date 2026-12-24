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
            // reloads unattended screens (the stations) on its own.
            //
            // «Ю-7» (23.10.2026): the app now applies a waiting build by
            // itself at the first safe moment — the tab hidden, or a minute
            // without a touch with no dialog open, no write in flight and no
            // half-typed field (`src/lib/appUpdate.ts`). 'prompt' stays: the
            // worker still waits for the app's word; the word is the app's
            // own now. `injectRegister: null` because the worker is
            // registered by hand with `workbox-window`: the plugin's client
            // reloads every tab on `controlling`, and that listener cannot be
            // switched off — it is the 28.08 reload under a half-filled form.
            registerType: 'prompt',
            injectRegister: null,
            workbox: {
                // «M2-20b»: the service worker gets no map of its own; the
                // Dockerfile deletes every map, and a sw.js pointing at one
                // would only point at a 404.
                sourcemap: false,
                // «ПГ-5b»: `webp` is the pictures of «Допомога за столом» — the
                // station's drawer must open them with no server (P-174 D2).
                globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2,json,webp}'],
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
                //
                // The instructions knowledge base («З-11») is left out the same
                // way, and for the same reason: a station screen installs this
                // precache and opens an instruction from its drawer rarely,
                // fetching the chunk then (the wall tablet and the shop-floor
                // TV, which never opened one, were retired on 11.11.2026).
                // `MarkdownRenderer-*.js` is react-markdown + remark-gfm and
                // their parser, the one module that imports them, loaded
                // lazily by `InstructionBody`; `InstructionsViewer-*.js` is the
                // lazy `/instructions` route and the cabinet's tab. Both are
                // named after the module a dynamic import points at, so no
                // manualChunks group is needed (see below for why that
                // matters). The station's drawer (`StationInstructions`) must
                // never import either module statically: it imports
                // `InstructionRows` / `InstructionDetail`, which land in the
                // precached code, and a station importing an ignored chunk
                // would need the network to repaint after a restart.
                globIgnores: [
                    '**/three-*.js',
                    '**/MarkdownRenderer-*.js',
                    '**/InstructionsViewer-*.js',
                ],
                cleanupOutdatedCaches: true,
                // The navigation fallback answers every top-level request with the
                // precached app shell, and it is registered ahead of the /api rule
                // below, so it wins even for a request that rule was meant to pass
                // through. A link opened in a new tab is a navigation: the QR sheet,
                // a table's sticker and the Excel exports all point at /api with
                // target="_blank", and every one of them was answered with
                // index.html — the app then booted on a URL no route matches and
                // painted its dark background. That is the black screen the sheet
                // opened with until Ctrl+Shift+R bypassed the worker (19.09.2026).
                //
                // The password vault («И-5a») lives on this origin at /vault/,
                // behind the same nginx, and is a different application: a
                // phone that has this worker installed would otherwise get the
                // ERP's index.html for every visit to the vault.
                // The open scanner check (/skaner/, «P-206»), the tablet setup
                // guide (/planshet) and the shell's APK (/kiosk/) are static files
                // of nginx too; the worker answered the guide's address and the
                // APK's with the ERP (found 24.12.2026). A new static location in
                // nginx needs its line here: `src/test/static-pages.test.ts`.
                navigateFallbackDenylist: [
                    /^\/api\//,
                    /^\/vault(?:\/|\?|$)/,
                    /^\/skaner(?:\/|\?|$)/,
                    /^\/planshet(?:\/|\?|$)/,
                    /^\/kiosk(?:\/|\?|$)/,
                ],
                // NetworkOnly, and no cache name: /api used to be NetworkFirst
                // with a 7-day cache, which kept payroll numbers and rosters
                // readable in DevTools on the shared plant tablets long after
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
                name: 'Promethea Factory Hub',
                short_name: 'Promethea',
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
            // «СК-42»: the plugin reports its own usage to Sentry by default, on
            // every build, token or not — a CI or e2e build must not phone home.
            telemetry: false,
        }),
    ],

    server: {
        host: true,
        port: 5173,
        // `VITE_PROXY_TARGET` points the dev server at a backend outside the
        // compose network -- the screenshot stand of «ПГ-5b»
        // (`scripts/worker_guide/shoot.mjs`); unset, it is the compose service.
        proxy: {
            '/api': {
                target: process.env.VITE_PROXY_TARGET ?? 'http://backend:8000',
                changeOrigin: true,
            },
            '/ws': {
                target: (process.env.VITE_PROXY_TARGET ?? 'http://backend:8000').replace(
                    /^http/,
                    'ws',
                ),
                ws: true,
            },
        },
    },

    build: {
        // «M2-20b»: 'hidden' writes the maps for the Sentry upload and leaves
        // the sourceMappingURL comment out of the bundle; the Dockerfile then
        // deletes the files, so no map reaches the docroot.
        sourcemap: 'hidden',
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
                        // Left to Rollup, so it joins the lazy
                        // `MarkdownRenderer` chunk with the rest of its parser.
                        // Without this line the substring test below would
                        // put it in `vendor`, which every route loads.
                        if (id.includes('node_modules/react-markdown/')) return undefined;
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
