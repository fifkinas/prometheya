import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi, type PeopleJournalPage, type PeopleJournalRow } from '@/api/admin.api';
import { ApiError } from '@/api/client';

import PeopleJournal from './PeopleJournal';

vi.mock('@/api/admin.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/admin.api')>();
    return { ...actual, adminApi: { ...actual.adminApi, getPeopleJournal: vi.fn() } };
});

const line = (id: number, over: Partial<PeopleJournalRow> = {}): PeopleJournalRow => ({
    id,
    at: '2026-12-18T10:05:00+02:00',
    kind: 'profile',
    actor: 'Кадровичка Ольга',
    worker_id: id,
    worker_name: `Людина ${id}`,
    worker_archived: false,
    details: `Змінено дані ${id}`,
    ...over,
});

const page = (over: Partial<PeopleJournalPage> = {}): PeopleJournalPage => ({
    data: [line(1)],
    next: null,
    from: '2026-11-19',
    to: '2026-12-18',
    kinds: ['registration', 'post', 'profile', 'archive', 'other'],
    ...over,
});

function renderJournal(onOpenPerson = vi.fn()) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <PeopleJournal onOpenPerson={onOpenPerson} />
        </QueryClientProvider>,
    );
    return onOpenPerson;
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('«Люди › Журнал» («Ж-14»)', () => {
    it('asks for the next page by the server’s cursor and keeps the first', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.getPeopleJournal)
            .mockResolvedValueOnce(page({ next: '1734509100000000.1' }))
            .mockResolvedValueOnce(page({ data: [line(2)], next: null }));
        renderJournal();

        expect(await screen.findByText('Змінено дані 1')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Показати ще' }));

        expect(await screen.findByText('Змінено дані 2')).toBeInTheDocument();
        expect(screen.getByText('Змінено дані 1')).toBeInTheDocument();
        expect(vi.mocked(adminApi.getPeopleJournal).mock.calls[1]?.[1]).toBe('1734509100000000.1');
        expect(screen.queryByRole('button', { name: 'Показати ще' })).not.toBeInTheDocument();
    });

    it('sends the doer’s name once the typing stops', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.getPeopleJournal).mockResolvedValue(page());
        renderJournal();
        expect(await screen.findByText('Змінено дані 1')).toBeInTheDocument();

        await user.type(screen.getByLabelText('Хто зробив'), 'Ольга');

        await waitFor(() =>
            expect(adminApi.getPeopleJournal).toHaveBeenLastCalledWith(
                expect.objectContaining({ actor: 'Ольга', kind: null }),
                null,
            ),
        );
    });

    it('opens the card of the person a line is about', async () => {
        const user = userEvent.setup();
        vi.mocked(adminApi.getPeopleJournal).mockResolvedValue(page());
        const onOpenPerson = renderJournal();

        await user.click(await screen.findByRole('button', { name: 'Людина 1' }));

        expect(onOpenPerson).toHaveBeenCalledWith(1);
    });

    it('says the server’s refusal in its own words', async () => {
        vi.mocked(adminApi.getPeopleJournal).mockRejectedValue(
            new ApiError(422, {
                detail: 'Журнал показує не більше ніж 366 днів за раз - оберіть коротший період.',
            }),
        );
        renderJournal();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Журнал показує не більше ніж 366 днів за раз - оберіть коротший період.',
        );
    });

    it('says an empty period with its dates', async () => {
        vi.mocked(adminApi.getPeopleJournal).mockResolvedValue(page({ data: [] }));
        renderJournal();

        expect(await screen.findByText('За цей період дій з людьми не було')).toBeInTheDocument();
        expect(screen.getByText('Період: 19.11.2026 - 18.12.2026.')).toBeInTheDocument();
    });
});
