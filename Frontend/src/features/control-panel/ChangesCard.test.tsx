import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { foremanApi, type SessionCheck } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';
import type { ChangeEntry } from '@/data/changes';

import ChangesCard from './ChangesCard';

const ENTRIES = vi.hoisted<ChangeEntry[]>(() => [
    { published_at: '2026-09-20T10:00:00+03:00', text: 'Старе нововведення.' },
    { published_at: '2026-09-24T23:00:00+03:00', text: 'Нове нововведення.' },
    { published_at: '2026-09-24T23:00:00+03:00', text: 'Ще одне в ту ж хвилину.' },
]);

vi.mock('@/data/changes', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/data/changes')>();
    return {
        ...actual,
        unseenChanges: (seenAt: string | null) => actual.unseenChanges(seenAt, ENTRIES),
    };
});
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));
vi.mock('@/api/authService', () => ({ authApi: { markChangesSeen: vi.fn() } }));

function session(seen: string | null | undefined): SessionCheck {
    const answer: SessionCheck = { status: 'success', worker_id: '001' };
    return seen === undefined ? answer : { ...answer, seen_changes_at: seen };
}

function renderCard(collapsed = false) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ChangesCard collapsed={collapsed} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

async function settle() {
    await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalled());
    await act(async () => {});
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('ChangesCard («Р-24»)', () => {
    it('draws nothing for a server that does not know what was read', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(undefined));

        renderCard();
        await settle();

        expect(screen.queryByText('Нововведення')).not.toBeInTheDocument();
    });

    it('shows every entry, newest first, to somebody who never pressed «Прочитано»', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(null));

        renderCard();

        expect(await screen.findByText('Нововведення')).toBeInTheDocument();
        const texts = screen.getAllByRole('listitem').map((item) => item.textContent);
        expect(texts).toEqual([
            expect.stringContaining('Нове нововведення.'),
            expect.stringContaining('Ще одне в ту ж хвилину.'),
            expect.stringContaining('Старе нововведення.'),
        ]);
        expect(texts[0]).toContain('24.09');
    });

    it('leaves out what was already read', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session('2026-09-20T07:00:00+00:00'));

        renderCard();

        expect(await screen.findByText('Нове нововведення.')).toBeInTheDocument();
        expect(screen.queryByText('Старе нововведення.')).not.toBeInTheDocument();
    });

    it('draws nothing once every entry has been read', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session('2026-09-24T20:00:00+00:00'));

        renderCard();
        await settle();

        expect(screen.queryByText('Нововведення')).not.toBeInTheDocument();
    });

    it('«Прочитано» sends the newest entry shown, not the clock, and the card goes', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(null));
        vi.mocked(authApi.markChangesSeen).mockResolvedValue('2026-09-24T20:00:00+00:00');

        renderCard();
        await userEvent.click(await screen.findByRole('button', { name: 'Прочитано' }));

        expect(authApi.markChangesSeen).toHaveBeenCalledWith('2026-09-24T23:00:00+03:00');
        await waitFor(() => expect(screen.queryByText('Нововведення')).not.toBeInTheDocument());
    });

    it('keeps the list and says why when the read could not be saved', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(null));
        vi.mocked(authApi.markChangesSeen).mockRejectedValue(
            new Error('Забагато запитів. Спробуйте за хвилину.'),
        );

        renderCard();
        await userEvent.click(await screen.findByRole('button', { name: 'Прочитано' }));

        expect(
            await screen.findByText('Забагато запитів. Спробуйте за хвилину.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Нововведення')).toBeInTheDocument();
    });

    // «Розподіл» (16.10.2026): one line, so the board starts on the first screen.
    it('collapsed, says how many are unread in one line and opens the list on «Показати»', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(null));

        renderCard(true);

        expect(
            await screen.findByRole('heading', { name: 'Нововведення: 3 непрочитані' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('listitem')).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Показати' }));

        expect(screen.getAllByRole('listitem')).toHaveLength(3);
        expect(screen.getByRole('button', { name: 'Прочитано' })).toBeInTheDocument();
    });
});
