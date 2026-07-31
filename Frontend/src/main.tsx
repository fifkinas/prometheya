import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { registerSW } from 'virtual:pwa-register'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ErrorBoundary } from '@/TabletApp/components/ErrorBoundary';

import '@/index.scss'
import '@/App/App.scss'
import App from '@/App/App.tsx'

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
        if (confirm('Доступно оновлення системи. Оновити зараз?')) {
            updateSW(true)
        }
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
                    <App />
                </QueryClientProvider>
            </ErrorBoundary>
        </StrictMode>,
    )
}