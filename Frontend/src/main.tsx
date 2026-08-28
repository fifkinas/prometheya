import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { registerSW } from 'virtual:pwa-register';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as Sentry from '@sentry/react';
import { ErrorBoundary } from '@/TabletApp/components/ErrorBoundary';
import { ConfirmProvider, ToastProvider, UpdateBanner } from '@/components/ui';
import { useAppUpdate } from '@/hooks/useAppUpdate';
import { isUnattendedRoute } from '@/App/unattendedRoutes';
import { applyThemeEarly } from '@/theme/useTheme';
import { log } from '@/lib/log';

import '@/index.css';
import App from '@/App/App.tsx';

// The theme is applied before the first paint, otherwise every load
// flashes a dark screen before the light one.
applyThemeEarly();

// The @sentry/react package and the sourcemap upload plugin were wired up long
// ago, but Sentry.init() was never called anywhere -- so the build dutifully
// uploaded the maps while not a single error ever arrived from the shop.
// Enabled only when VITE_SENTRY_DSN is present: without it we do nothing
// and send no request outward at all.
const SENTRY_DSN = import.meta.env.VITE_SENTRY_DSN;

if (SENTRY_DSN) {
    Sentry.init({
        dsn: SENTRY_DSN,
        environment: import.meta.env.MODE,
        // Tracing is off: the plant needs errors, not profiling.
        tracesSampleRate: 0,
        // We do not collect workers' names or payroll numbers.
        sendDefaultPii: false,
        beforeSend(event) {
            // The session cookie must not leave the plant, not even in an error report.
            if (event.request?.cookies) delete event.request.cookies;
            if (event.request?.headers) delete event.request.headers.cookie;
            return event;
        },
    });
}

// Create the client with sensible caching
const queryClient = new QueryClient({
    defaultOptions: {
        queries: {
            refetchOnWindowFocus: true,
            staleTime: 1000 * 30, // Data is treated as fresh for 30 seconds
        },
    },
});

const updateSW = registerSW({
    onNeedRefresh() {
        // The kiosk and the TV have nobody in front of them to tap a banner,
        // so they take the new version immediately — the reload lands on the
        // QR screen / the leaderboard, where it costs nothing. Everyone else
        // gets the in-app panel (UpdateBanner) instead of a page that reloads
        // itself out from under a half-filled form.
        if (isUnattendedRoute(window.location.pathname)) {
            void updateSW(true);
            return;
        }
        useAppUpdate.getState().announce(() => {
            void updateSW(true);
        });
    },
    onOfflineReady() {
        log.info('[pwa] offline mode ready');
    },
});

const rootElement = document.getElementById('root');

if (rootElement) {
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
    );
}
