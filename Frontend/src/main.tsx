import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { registerSW } from 'virtual:pwa-register'
import '@/App/App.scss'
import App from '@/App/App.tsx'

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
            <App />
        </StrictMode>,
    )
}