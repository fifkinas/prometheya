import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { registerSW } from 'virtual:pwa-register'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import * as Sentry from '@sentry/react'
import { ErrorBoundary } from '@/TabletApp/components/ErrorBoundary';
import { ConfirmProvider, ToastProvider, UpdateBanner } from '@/components/ui'
import { useAppUpdate } from '@/hooks/useAppUpdate'
import { applyThemeEarly } from '@/theme/useTheme'

import '@/index.css'
import App from '@/App/App.tsx'

// Тему ставимо до першого малювання, інакше на кожному завантаженні
// блимне темний екран перед світлим.
applyThemeEarly()

// Пакет @sentry/react і плагін завантаження sourcemap були підключені давно,
// але Sentry.init() не викликався ніде — тобто збірка справно вивантажувала
// мапи, а жодної помилки з цеху так і не надходило.
// Вмикається лише за наявності VITE_SENTRY_DSN: без неї нічого не робимо
// і не шлемо жодного запиту назовні.
const SENTRY_DSN = import.meta.env.VITE_SENTRY_DSN

if (SENTRY_DSN) {
    Sentry.init({
        dsn: SENTRY_DSN,
        environment: import.meta.env.MODE,
        // Трасування вимкнене: заводу потрібні помилки, а не профілювання.
        tracesSampleRate: 0,
        // Не збираємо ПІБ і табельні номери працівників.
        sendDefaultPii: false,
        beforeSend(event) {
            // Cookie сесії не має покидати завод навіть у звіті про помилку.
            if (event.request?.cookies) delete event.request.cookies
            if (event.request?.headers) delete event.request.headers.cookie
            return event
        },
    })
}

// Створюємо клієнт із розумним кешуванням
const queryClient = new QueryClient({
    defaultOptions: {
        queries: {
            refetchOnWindowFocus: true,
            staleTime: 1000 * 30, // Дані вважаються свіжими 30 секунд
        },
    },
})

const updateSW = registerSW({
    onNeedRefresh() {
        // Раніше тут стояв нативний confirm() — модальне вікно браузера, яке
        // блокує сторінку й може виринути просто посеред друку на планшеті.
        // Тепер це звичайна панель у застосунку (див. UpdateBanner).
        useAppUpdate.getState().announce(() => updateSW(true))
    },
    onOfflineReady() {
        console.log('Система готова до роботи в ОФЛАЙН-режимі!')
    },
})

const rootElement = document.getElementById('root')

if(rootElement) {
    createRoot(rootElement).render(
        <StrictMode>
            <ErrorBoundary>
                <QueryClientProvider client={queryClient}>
                    <ToastProvider>
                        <ConfirmProvider>
                            <App />
                            <UpdateBanner />
                        </ConfirmProvider>
                    </ToastProvider>
                </QueryClientProvider>
            </ErrorBoundary>
        </StrictMode>,
    )
}