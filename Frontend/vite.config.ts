import { sentryVitePlugin } from "@sentry/vite-plugin";
import { defineConfig } from 'vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';
import { VitePWA } from 'vite-plugin-pwa';
import { fileURLToPath, URL } from 'url'; // 🔥 ДОБАВЛЕНО: для работы с путями

export default defineConfig({
  // 🔥 ДОБАВЛЕНО: Говорим Vite, что @ означает папку src
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },

  plugins: [
    react(),
    babel({ presets: [reactCompilerPreset()] }),

    // --- НАСТРОЙКИ PWA (Оффлайн режим и установка на планшет) ---
    VitePWA({
      registerType: 'autoUpdate', // Планшет сам обновит кэш, если ты выкатишь новую версию кода
      workbox: {
        // Кэшируем все скрипты, стили, картинки и HTML
        globPatterns: ['**/*.{js,css,html,ico,png,svg}']
      },
      manifest: {
        name: 'Prometheya Factory',
        short_name: 'Prometheya',
        description: 'Панель управління виробництвом',
        theme_color: '#09090b', // Темный фон под цвет твоего интерфейса
        background_color: '#09090b',
        display: 'standalone', // Чтобы открывалось на весь экран как родное приложение iPad/Android
        icons: [
          {
            src: '/favicon.svg', // Берет твою иконку из папки public/
            sizes: '192x192 512x512',
            type: 'image/svg+xml'
          }
        ]
      }
    }),

    // Sentry должен оставаться в конце списка плагинов
    sentryVitePlugin({
      org: "stas-6t",
      project: "javascript-react"
    })
  ],

  server: {
    host: true,
    port: 5173
  },

  build: {
    sourcemap: true // Обязательно для Sentry, чтобы он показывал понятные ошибки, а не минифицированный код
  }
});