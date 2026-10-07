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

function renderSection(
    props: { workerRole?: string; workerRank?: number | null; viewerRole?: string } = {},
) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <DossierViewAs
                    workerId={7}
                    workerRole={props.workerRole ?? 'worker'}
                    workerRank={props.workerRank ?? null}
                    viewerRole={props.viewerRole ?? 'programmer'}
                />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

function session(permissions: string[], rank?: number) {
    return {
        status: 'success',
        worker_id: 'T001',
        full_name: 'Петренко Петро',
        role: 'programmer',
        permissions,
        ...(rank === undefined ? {} : { rank }),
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
        // No rank on either side: the shipped map answers, as it does for a
        // client older than the server that started sending one.
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other']));
        renderSection({ workerRole: 'shift_lead', viewerRole: 'hr' });

        expect(await screen.findByRole('button', { name: 'Подивитися очима' })).toBeDisabled();
        expect(
            screen.getByText(
                'Дивитися очима можна лише того, хто стоїть нижче за вас у драбині посад.',
            ),
        ).toBeInTheDocument();
        expect(viewAsApi.enter).not.toHaveBeenCalled();
    });

    it('refuses a peer below the top tier and allows one at it («Х-2»)', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other'], 5));
        const { unmount } = renderSection({
            workerRole: 'shift_lead',
            workerRank: 5,
            viewerRole: 'shift_lead',
        });
        expect(await screen.findByRole('button', { name: 'Подивитися очима' })).toBeDisabled();
        unmount();

        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other'], 6));
        renderSection({ workerRole: 'super_admin', workerRank: 6, viewerRole: 'super_admin' });
        expect(await screen.findByRole('button', { name: 'Подивитися очима' })).toBeEnabled();
    });

    it('takes the ladder off the row, not off a map that never heard of the bundle', async () => {
        // The director on his post's own bundle («Л-2d», fix 8): rank 6 from
        // the server, 0 from the shipped map, which holds the seven builtin
        // codes and nothing else. The HR manager used to be handed his screen
        // and answered 403 by the server that had already said so.
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(['view_as_other'], 4));
        renderSection({ workerRole: 'post_2', workerRank: 6, viewerRole: 'hr' });

        expect(await screen.findByRole('button', { name: 'Подивитися очима' })).toBeDisabled();
        expect(viewAsApi.enter).not.toHaveBeenCalled();
    });
});
