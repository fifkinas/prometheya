import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi, type WorkerJournalRow } from '@/api/admin.api';
import PersonJournal from './PersonJournal';

vi.mock('@/api/admin.api', () => ({
    adminApi: { getWorkerJournal: vi.fn() },
}));

const JOURNAL_ROW: WorkerJournalRow = {
    kind: 'journal',
    action_type: 'payout',
    actor_name: 'Іванов Іван Петрович',
    details: 'Оплачено «Коваль Петро»: 3 дн. за 01.09.2026–03.09.2026, 3600 ₴',
    created_at: '2026-09-03T14:30:00+03:00',
};

const ATTENDANCE_ROW: WorkerJournalRow = {
    kind: 'attendance',
    action_type: 'override_all',
    actor_name: 'Іванов Іван Петрович',
    details: 'перезаписав явку всіх бригадирів: відсутній (Прогул)',
    work_date: '2026-08-14',
    created_at: '2026-08-14T14:00:00+03:00',
};

function renderJournal() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<PersonJournal workerId={3} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('PersonJournal', () => {
    it('asks for this person alone, not for the plant-wide log', async () => {
        vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([JOURNAL_ROW]);

        renderJournal();

        expect(await screen.findByText(/Оплачено/)).toBeInTheDocument();
        expect(adminApi.getWorkerJournal).toHaveBeenCalledWith(3);
    });

    it('names each line by what kind of change it was, and who made it', async () => {
        vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([JOURNAL_ROW]);

        renderJournal();

        expect(await screen.findByText('Оплата')).toBeInTheDocument();
        // The actor is shortened the way every other dossier block shortens it.
        expect(screen.getByText('Хто: Іванов І. П.')).toBeInTheDocument();
    });

    it('labels an attendance line «Явка» and says which day it was about', async () => {
        // The other table entirely, merged into the same list by the server:
        // its vocabulary is `override_all`/`reset`, and the day it corrected
        // is the fact that makes the line readable at all.
        vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([ATTENDANCE_ROW]);

        renderJournal();

        expect(await screen.findByText('Явка')).toBeInTheDocument();
        expect(screen.getByText('за 14.08.2026')).toBeInTheDocument();
    });

    it('falls back to «Інше» for a code this build has never heard of', async () => {
        // The vocabulary is a CHECK constraint that can gain a code before the
        // frontend hears about it; an English token on a director's screen is
        // the failure this guards against.
        vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([
            { ...JOURNAL_ROW, action_type: 'transport' },
        ]);

        renderJournal();

        expect(await screen.findByText('Інше')).toBeInTheDocument();
    });

    it('draws the rows in the order the server sent them', async () => {
        vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([JOURNAL_ROW, ATTENDANCE_ROW]);

        renderJournal();

        await screen.findByText('Оплата');
        const chips = screen.getAllByText(/^(Оплата|Явка)$/).map((el) => el.textContent);
        expect(chips).toEqual(['Оплата', 'Явка']);
    });

    it('says the journal is empty and that its lines are kept for all time', async () => {
        vi.mocked(adminApi.getWorkerJournal).mockResolvedValue([]);

        renderJournal();

        expect(await screen.findByText('Журнал порожній')).toBeInTheDocument();
        // «Ш-1» (16.10.2026): nothing ages out of this tab any more.
        expect(screen.getByText(/Записи зберігаються назавжди\./)).toBeInTheDocument();
        expect(screen.queryByText(/термін задає директор/)).not.toBeInTheDocument();
    });

    it("shows the server's own sentence when the read is refused", async () => {
        vi.mocked(adminApi.getWorkerJournal).mockRejectedValue(new Error('Недостатньо прав'));

        renderJournal();

        expect(await screen.findByText('Недостатньо прав')).toBeInTheDocument();
    });
});
