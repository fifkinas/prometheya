import { sentryVitePlugin } from "@sentry/vite-plugin";
import { defineConfig } from 'vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath, URL } from 'url';

export default defineConfig({
  // 🔥 Говоримо Vite, що @ означає папку src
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
      registerType: 'autoUpdate', // Планшет сам оновить кеш, коли ти викатиш нову версію
      injectRegister: 'auto',     // Автоматично реєструє Service Worker у браузері
      workbox: {
        // Кешуємо ВСЕ: скрипти, стилі, картинки, HTML, ШРИФТИ (woff2) та конфіги (json)
        globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2,json}'],
        cleanupOutdatedCaches: true, // Знищує старий кеш при оновленні версії
      },
      manifest: {
        name: 'Prometheya Factory',
        short_name: 'Prometheya',
        description: 'Панель управління виробництвом',
        theme_color: '#09090b',
        background_color: '#09090b',
        display: 'standalone', // Відкривається на весь екран як нативний додаток iOS/Android
        start_url: '/',        // Завжди стартує з головної
        icons: [
          {
            src: '/favicon.svg',
            sizes: '192x192 512x512',
            type: 'image/svg+xml'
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
    host: true, // Дозволяє доступ по локальній мережі заводу (192.168.x.x)
    port: 5173
  },

  build: {
    sourcemap: true, // Обов'язково для Sentry, щоб бачити зрозумілі логи помилок
    chunkSizeWarningLimit: 1000 // Не лаятись на розмір бандлу (бо Sentry + PWA важать трохи більше)
  }
});