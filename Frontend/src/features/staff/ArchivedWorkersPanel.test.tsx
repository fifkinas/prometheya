import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ArchivedWorkersPanel from './ArchivedWorkersPanel';
import { adminApi, type ArchivedWorker } from '@/api/admin.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getArchivedWorkers: vi.fn(),
        restoreWorker: vi.fn(),
    },
}));

const person = (over: Partial<ArchivedWorker>): ArchivedWorker => ({
    id: 12,
    unique_code: '101',
    full_name: 'Пішов Петро',
    specialization: 'solderer',
    system_role: 'worker',
    archived_at: '2026-08-20T10:15:00+03:00',
    archived_by: 'Директор Дмитро',
    ...over,
});

const leaver = person({});
const CROWD = [
    leaver,
    person({ id: 13, unique_code: '102', full_name: 'Вийшла Оксана' }),
    person({ id: 14, unique_code: '203', full_name: 'Звільнився Богдан' }),
];

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<ArchivedWorkersPanel />, { wrapper });
}

const search = () => screen.getByLabelText('Пошук в архіві');

/**
 * The list exists because of a refusal elsewhere: reusing a reserved number is
 * answered with «закріплений за: Пішов Петро — в архіві», and the person named
 * appears on no roster. Without this panel that message names a ghost.
 */
describe('ArchivedWorkersPanel', () => {
    beforeEach(() => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver]);
        vi.mocked(adminApi.restoreWorker).mockResolvedValue({
            status: 'success',
            data: { full_name: 'Пішов Петро', unique_code: '101' },
        });
    });

    it('shows who is inside without being unfolded first', async () => {
        // It is a tab of «Люди» now, not a footnote under one: a panel opened
        // on purpose has no business hiding what it is for.
        renderPanel();

        expect(await screen.findByText('Пішов Петро')).toBeInTheDocument();
        expect(screen.getByText('В архіві: 1')).toBeInTheDocument();
    });

    it('names the person and the number still held by them', async () => {
        renderPanel();

        expect(await screen.findByText('Пішов Петро')).toBeInTheDocument();
        expect(screen.getByText(/№ 101/)).toBeInTheDocument();
        expect(screen.getByText(/Директор Дмитро/)).toBeInTheDocument();
    });

    it('puts somebody back under the number that stayed theirs', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Повернути/ }));
        expect(await screen.findByText(/під своїм табельним номером 101/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Повернути у штат' }));

        await waitFor(() => {
            expect(adminApi.restoreWorker).toHaveBeenCalledWith(12);
        });
    });

    it('says the archive is empty rather than showing an empty box', async () => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([]);
        renderPanel();

        expect(await screen.findByText('Архів порожній')).toBeInTheDocument();
    });
});

describe('searching the archive', () => {
    beforeEach(() => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue(CROWD);
    });

    it('finds a leaver by part of their surname', async () => {
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.type(search(), 'оксан');

        expect(screen.getByText('Вийшла Оксана')).toBeInTheDocument();
        expect(screen.queryByText('Пішов Петро')).not.toBeInTheDocument();
    });

    it('answers «за ким закріплений цей номер» from the number itself', async () => {
        // The refusal that sends people here quotes the number, not the name.
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.type(search(), '203');

        expect(screen.getByText('Звільнився Богдан')).toBeInTheDocument();
        expect(screen.getByText('Знайдено 1 з 3')).toBeInTheDocument();
    });

    it('tells an empty result apart from an empty archive', async () => {
        renderPanel();
        await screen.findByText('Пішов Петро');

        await userEvent.type(search(), 'шевченко');

        expect(screen.getByText('Нікого не знайдено')).toBeInTheDocument();
        expect(screen.queryByText('Архів порожній')).not.toBeInTheDocument();
    });
});
