import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { viewAsApi } from '@/api/viewAs.api';
import { ToastProvider } from '@/components/ui';

import DossierViewAs from './DossierViewAs';

vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));
vi.mock('@/api/viewAs.api', () => ({
    viewAsApi: { current: vi.fn(), enter: vi.fn(), leave: vi.fn() },
}));

function renderSection(props: { workerRole?: string; viewerRole?: string } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <DossierViewAs
                    workerId={7}
                    workerRole={props.workerRole ?? 'worker'}
                    viewerRole={props.viewerRole ?? 'programmer'}
                />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

function session(permissions: string[]) {
    return {
        status: 'success',
        worker_id: 'T001',
        full_name: 'Петренко Петро',
        role: 'programmer',
        permissions,
    };
}

beforeEach(() => {
    vi.clearAllMocks();
});

afterEach(() => {
    vi.unstubAllGlobals();
});

/** «К-N15»: the way into another person's screen, from their own card. */
describe('DossierViewAs', () => {
    it('is not there at all for a reader without the right', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['assign_roles']));
        renderSection();

        await waitFor(() => {
            expect(foremanApi.checkSession).toHaveBeenCalled();
        });
        expect(screen.queryByRole('button', { name: 'Подивитися очима' })).not.toBeInTheDocument();
    });

    it('starts the mode and opens the site as that person', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other']));
        vi.mocked(viewAsApi.enter).mockResolvedValue({
            name: 'Іваненко Іван',
            code: 'T4821',
            expires_at: '2026-09-12T11:35:00+03:00',
        });
        const assign = vi.fn();
        // A plain stand-in rather than a spread of the real Location: spreading
        // a class instance drops its prototype, and `assign` is the only thing
        // this section ever touches.
        vi.stubGlobal('location', { href: '/', pathname: '/', assign, reload: vi.fn() });
        const user = userEvent.setup();
        renderSection();

        await user.click(await screen.findByRole('button', { name: 'Подивитися очима' }));

        await waitFor(() => {
            expect(viewAsApi.enter).toHaveBeenCalledWith(7);
        });
        await waitFor(() => {
            expect(assign).toHaveBeenCalledWith('/');
        });
    });

    it('is drawn for a director, not only for the programmer', async () => {
        // «К-N15b», owner 12.09.2026: the key sits on both top-tier bundles.
        // The card reads the right off the session answer and never off a role
        // code, so this is the same branch — what it pins is that «Директор»
        // now arrives here holding it.
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other']));
        renderSection({ viewerRole: 'super_admin', workerRole: 'sub_admin' });

        expect(await screen.findByRole('button', { name: 'Подивитися очима' })).toBeEnabled();
    });

    it('puts the server refusal in front of the reader word for word', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other']));
        vi.mocked(viewAsApi.enter).mockRejectedValue(
            new ApiError(403, {
                detail:
                    'Дивитися очима цієї людини не можна: у неї є права, яких немає у вас — ' +
                    'Вивантажує зарплатну відомість. Спершу отримайте ці права або оберіть ' +
                    'іншого співробітника.',
            }),
        );
        const user = userEvent.setup();
        renderSection({ viewerRole: 'super_admin', workerRole: 'hr' });

        await user.click(await screen.findByRole('button', { name: 'Подивитися очима' }));

        expect(
            await screen.findByText(
                'Дивитися очима цієї людини не можна: у неї є права, яких немає у вас — ' +
                    'Вивантажує зарплатну відомість. Спершу отримайте ці права або оберіть ' +
                    'іншого співробітника.',
            ),
        ).toBeInTheDocument();
    });

    it('offers nothing to press on somebody above the reader on the ladder', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other']));
        renderSection({ workerRole: 'shift_lead', viewerRole: 'hr' });

        expect(await screen.findByRole('button', { name: 'Подивитися очима' })).toBeDisabled();
        expect(
            screen.getByText(
                'Дивитися очима можна лише того, хто не вищий за вас у драбині посад.',
            ),
        ).toBeInTheDocument();
        expect(viewAsApi.enter).not.toHaveBeenCalled();
    });
});
