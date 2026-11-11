import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { viewAsApi } from '@/api/viewAs.api';

import { ViewAsBanner } from './ViewAsBanner';

vi.mock('@/api/viewAs.api', () => ({
    viewAsApi: { current: vi.fn(), enter: vi.fn(), leave: vi.fn() },
}));

const MODE = {
    name: 'Іваненко Іван',
    code: 'T4821',
    expires_at: '2026-09-12T11:35:00+03:00',
};

function renderBanner(route = '/') {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>{children}</MemoryRouter>
        </QueryClientProvider>
    );
    return render(<ViewAsBanner />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

afterEach(() => {
    vi.unstubAllGlobals();
});

/**
 * «К-N15»: for thirty minutes every screen belongs to somebody else, and
 * nothing else on any of them says so.
 */
describe('ViewAsBanner', () => {
    it('draws nothing in the usual case, where the browser is nobody else', async () => {
        vi.mocked(viewAsApi.current).mockResolvedValue(null);
        renderBanner();

        await waitFor(() => {
            expect(viewAsApi.current).toHaveBeenCalled();
        });
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('names whose screen this is and when the mode runs out', async () => {
        vi.mocked(viewAsApi.current).mockResolvedValue(MODE);
        renderBanner();

        expect(
            await screen.findByText(
                /Ви бачите сайт очима: Іваненко Іван\. Режим лише для перегляду\./,
            ),
        ).toBeInTheDocument();
        expect(screen.getByText('до 11:35')).toBeInTheDocument();
    });

    it('ends the mode and loads the real site back', async () => {
        vi.mocked(viewAsApi.current).mockResolvedValue(MODE);
        vi.mocked(viewAsApi.leave).mockResolvedValue({ status: 'success' });
        const reload = vi.fn();
        // A plain stand-in rather than a spread of the real Location: spreading
        // a class instance drops its prototype, and `reload` is the only thing
        // the banner ever touches.
        vi.stubGlobal('location', { href: '/', pathname: '/', reload, assign: vi.fn() });
        const user = userEvent.setup();
        renderBanner();

        await user.click(await screen.findByRole('button', { name: 'Вийти з режиму' }));

        await waitFor(() => {
            expect(viewAsApi.leave).toHaveBeenCalled();
        });
        // A reload rather than a cache invalidation: every screen behind the
        // banner was rendered from the other person's answers.
        await waitFor(() => {
            expect(reload).toHaveBeenCalled();
        });
    });

    it('stays off the screens with nobody in front of them', async () => {
        vi.mocked(viewAsApi.current).mockResolvedValue(MODE);
        renderBanner('/station/weld_1');

        await waitFor(() => {
            expect(screen.queryByRole('status')).not.toBeInTheDocument();
        });
        // Not even asked for: a station screen holds no personal session at all.
        expect(viewAsApi.current).not.toHaveBeenCalled();
    });
});
