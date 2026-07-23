import { sentryVitePlugin } from "@sentry/vite-plugin";
import { defineConfig } from 'vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath, URL } from 'url';

export default defineConfig({
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },

  plugins: [
    react(),
    babel({ presets: [reactCompilerPreset()] }),

    // --- НАСТРОЙКИ PWA (Unbreakable Офлайн режим) ---
    VitePWA({
      registerType: 'autoUpdate',
      injectRegister: 'auto',
      workbox: {
        globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2,json}'],
        cleanupOutdatedCaches: true,
        // 🔥 ОПТИМІЗАЦІЯ: Кешуємо API-відповіді.
        // Якщо інтернет зникне, бригадир все одно побачить список працівників з кешу
        runtimeCaching: [
          {
            urlPattern: /^https?:\/\/.*\/(api)\/.*/i,
            handler: 'NetworkFirst', // Спочатку ліземо на сервер, якщо впало - беремо з пам'яті
            options: {
              cacheName: 'api-cache',
              expiration: {
                maxEntries: 100,
                maxAgeSeconds: 60 * 60 * 24 * 7 // Зберігаємо кеш 1 тиждень
              },
              cacheableResponse: {
                statuses: [0, 200]
              }
            }
          }
        ]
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
            purpose: 'any maskable' // Додано для правильної роботи іконки на Android
          }
        ]
      }
    }),

    // 🔥 Sentry ЗАВЖДИ має залишатися в кінці списку плагінів
    sentryVitePlugin({
      org: "stas-6t",
      project: "javascript-react"
    })
  ],

  server: {
    host: true,
    port: 5173,
    // 🔥 ОПТИМІЗАЦІЯ: Proxy для обходу CORS під час розробки
    proxy: {
      '/api': {
        target: 'http://localhost:8000', // Зміни на 'http://backend:8000', якщо фронт у Docker
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://localhost:8000',
        ws: true,
      },
    },
  },

  build: {
    sourcemap: true,
    chunkSizeWarningLimit: 1000,
    // 🔥 ОПТИМІЗАЦІЯ: Розбиваємо бандл, щоб UI вантажився миттєво
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ['react', 'react-dom', 'react-router-dom'],
          sentry: ['@sentry/react', '@sentry/vite-plugin']
        }
      }
    }
  }
});