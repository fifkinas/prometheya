import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import ForemanDashboardDirect from '@/TabletApp/components/ForemanDashboardDirect';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { ControlPanelRedirect } from '@/features/panel/PanelRedirects';
import { controlPanelTarget } from '@/features/panel/panelLanding';

const checkSession = vi.hoisted(() => vi.fn());
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession } }));
vi.mock('@/TabletApp/components/ForemanLogin', () => ({
    default: () => <p>sign-in form</p>,
}));

/**
 * The old addresses of the three pages «Панель» replaced («Р-27», pass 3):
 * bookmarks, the board's «Відкрити картку» and muscle memory keep working.
 */
describe('controlPanelTarget', () => {
    it('keeps an item that still exists, under its section', () => {
        expect(controlPanelTarget('orders', '')).toBe('/panel/production/orders');
        expect(controlPanelTarget('printers/', '')).toBe('/panel/system/printers');
    });

    it('sends the bare address and an unknown item to the landing', () => {
        expect(controlPanelTarget('', '')).toBe('/panel');
        expect(controlPanelTarget('nowhere', '')).toBe('/panel');
    });

    it('takes a person to «Люди» and the scheme to «Розподіл», keeping the ask', () => {
        expect(controlPanelTarget('', '?worker=57')).toBe('/panel/people/list?worker=57');
        expect(controlPanelTarget('', '?mode=scheme')).toBe('/panel/people/board?mode=scheme');
    });
});

function Where() {
    const { pathname, search } = useLocation();
    return (
        <p>
            at:{pathname}
            {search}
        </p>
    );
}

describe('the old routes', () => {
    it('lead from `/control-panel/<item>` to the same item in «Панель»', () => {
        render(
            <MemoryRouter initialEntries={['/control-panel/audit']}>
                <Routes>
                    <Route path="/control-panel/*" element={<ControlPanelRedirect />} />
                    <Route path="*" element={<Where />} />
                </Routes>
            </MemoryRouter>,
        );
        expect(screen.getByText('at:/panel/security/journal')).toBeInTheDocument();
    });

    it('lead from the board’s «Відкрити картку» to the person in «Люди»', () => {
        render(
            <MemoryRouter initialEntries={['/control-panel?worker=12']}>
                <Routes>
                    <Route path="/control-panel/*" element={<ControlPanelRedirect />} />
                    <Route path="*" element={<Where />} />
                </Routes>
            </MemoryRouter>,
        );
        expect(screen.getByText('at:/panel/people/list?worker=12')).toBeInTheDocument();
    });
});

/** `/foreman-dashboard`: still the management sign-in (D-2), no longer the book. */
describe('the foreman’s old address', () => {
    const renderAt = (entry: string) =>
        render(
            <QueryClientProvider client={new QueryClient()}>
                <ToastProvider>
                    <ConfirmProvider>
                        <MemoryRouter initialEntries={[entry]}>
                            <Routes>
                                <Route
                                    path="/foreman-dashboard"
                                    element={<ForemanDashboardDirect />}
                                />
                                <Route path="*" element={<Where />} />
                            </Routes>
                        </MemoryRouter>
                    </ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>,
        );

    it('sends a signed-in foreman on to «Зміна › Люди і години», the query along', async () => {
        checkSession.mockResolvedValue({
            status: 'success',
            worker_id: '7',
            permissions: ['submit_reports'],
        });
        renderAt('/foreman-dashboard?person=17');
        expect(await screen.findByText('at:/panel/shift/hours?person=17')).toBeInTheDocument();
    });

    it('keeps the sign-in form for a visit without a session', async () => {
        checkSession.mockResolvedValue({ status: 'error', detail: 'Не авторизовано' });
        renderAt('/foreman-dashboard');
        expect(await screen.findByText('sign-in form')).toBeInTheDocument();
    });
});
