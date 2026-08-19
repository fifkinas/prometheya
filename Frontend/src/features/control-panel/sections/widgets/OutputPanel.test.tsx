import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OutputPanel from './OutputPanel';
import { directorApi, type WorkerOutputRow } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: { getWorkerOutput: vi.fn() },
}));

const rows: WorkerOutputRow[] = [
    {
        worker_id: 1,
        full_name: 'Шевченко Іван',
        specialization: 'Паяльник',
        good: 37,
        defect: 3,
        defect_rate: 7.5,
    },
    {
        worker_id: 2,
        full_name: 'Коваль Марія',
        specialization: 'Зварник',
        good: 20,
        defect: 0,
        defect_rate: 0,
    },
];

function renderPanel() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<OutputPanel attDate="2026-08-19" />, { wrapper });
}

describe('OutputPanel', () => {
    beforeEach(() => {
        vi.mocked(directorApi.getWorkerOutput).mockResolvedValue(rows);
    });

    it('asks the server for the day the whole screen is showing', async () => {
        renderPanel();

        await waitFor(() => expect(directorApi.getWorkerOutput).toHaveBeenCalledWith('2026-08-19'));
    });

    it('shows what each person made, scrap included', async () => {
        renderPanel();

        expect(await screen.findByText('Шевченко Іван')).toBeInTheDocument();
        // 40 recorded, 3 of them bad: the panel prints the server's net figure
        // and never recomputes it (owner decision, 18.08.2026).
        expect(screen.getByText('37')).toBeInTheDocument();
        expect(screen.getByText('7.5%')).toBeInTheDocument();
    });

    it('collapses without losing the headline figures', async () => {
        renderPanel();
        expect(await screen.findByText('Шевченко Іван')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: /Згорнути/ }));

        expect(screen.queryByText('Шевченко Іван')).not.toBeInTheDocument();
        expect(screen.getByText('57')).toBeInTheDocument();
    });

    it('says so plainly when nobody has recorded anything yet', async () => {
        vi.mocked(directorApi.getWorkerOutput).mockResolvedValue([]);
        renderPanel();

        expect(await screen.findByText('Виробітку за цей день ще немає')).toBeInTheDocument();
    });
});
