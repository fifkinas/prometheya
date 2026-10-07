import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi } from '@/api/director.api';
import { ScanWriteOffCard } from './ScanWriteOffCard';

vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: {
            ...actual.directorApi,
            getWarehouseSettings: vi.fn(),
            putWarehouseSettings: vi.fn(),
            getScanWriteOffs: vi.fn(),
        },
    };
});

function renderCard(canWrite: boolean) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<ScanWriteOffCard canWrite={canWrite} />, { wrapper });
}

describe('ScanWriteOffCard — the write-off by scan («У-7»)', () => {
    beforeEach(() => {
        vi.mocked(directorApi.getWarehouseSettings).mockResolvedValue({
            auto_spend_by_scan: false,
        });
        vi.mocked(directorApi.getScanWriteOffs).mockResolvedValue([]);
    });

    it('says the shelf is counted first, and turns on for the warehouse', async () => {
        vi.mocked(directorApi.putWarehouseSettings).mockResolvedValue({
            auto_spend_by_scan: true,
        });
        renderCard(true);

        const toggle = await screen.findByRole('switch', {
            name: /Списання за скануванням на збиранні/,
        });
        await waitFor(() => expect(toggle).toBeEnabled());
        expect(screen.getByText(/Увімкнути після інвентаризації/)).toBeInTheDocument();

        await userEvent.click(toggle);

        await waitFor(() => expect(directorApi.putWarehouseSettings).toHaveBeenCalledWith(true));
        expect(
            await screen.findByText(
                'Кожен пак на збиранні списує свої комплектуючі в момент сканування. Якщо вимкнути посеред дня, паки, зібрані після цього, не спише ніхто: книга бригадира зараз склад не списує.',
            ),
        ).toBeInTheDocument();
        expect(toggle).toBeChecked();
    });

    it('says to turn it on before the first scan of the day, and stops saying it once on', async () => {
        vi.mocked(directorApi.putWarehouseSettings).mockResolvedValue({
            auto_spend_by_scan: true,
        });
        renderCard(true);

        const toggle = await screen.findByRole('switch');
        await waitFor(() => expect(toggle).toBeEnabled());
        expect(
            screen.getByText(
                'Вмикайте до першого скану дня: паки, зібрані до перемикання, скан уже не спише.',
            ),
        ).toBeInTheDocument();

        await userEvent.click(toggle);

        await waitFor(() => expect(toggle).toBeChecked());
        expect(screen.queryByText(/Вмикайте до першого скану дня/)).toBeNull();
    });

    it('draws no timing line while the settings are unread', async () => {
        vi.mocked(directorApi.getWarehouseSettings).mockRejectedValue(new Error('down'));
        renderCard(true);

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Не вдалося прочитати налаштування складу',
        );
        expect(screen.queryByText(/Вмикайте до першого скану дня/)).toBeNull();
    });

    it('shows the switch to a reader without letting them flip it', async () => {
        renderCard(false);

        const toggle = await screen.findByRole('switch');
        expect(toggle).toBeDisabled();
        expect(
            screen.getByText(
                'Перемикає той, хто керує складом (керівник зміни, директор або програміст).',
            ),
        ).toBeInTheDocument();
    });

    it('lists the days the scans wrote off, and nothing on an empty ledger', async () => {
        vi.mocked(directorApi.getScanWriteOffs).mockResolvedValue([
            {
                day: '2026-10-03',
                packs: 148,
                materials: [
                    { name: 'Стрічка', unit: 'м', amount: '44,4' },
                    { name: 'Провід', unit: 'шт', amount: '296' },
                ],
            },
        ]);
        renderCard(true);

        expect(await screen.findByText('Списано за сканами')).toBeInTheDocument();
        expect(screen.getByText('03.10: 148 шт')).toBeInTheDocument();
        expect(screen.getByText(/Стрічка 44,4 м, Провід 296 шт/)).toBeInTheDocument();
    });

    it('draws no ledger heading when nothing was written off', async () => {
        renderCard(true);

        await screen.findByRole('switch');
        await waitFor(() => expect(directorApi.getScanWriteOffs).toHaveBeenCalled());
        expect(screen.queryByText('Списано за сканами')).toBeNull();
    });

    it('names a refused save in place', async () => {
        vi.mocked(directorApi.putWarehouseSettings).mockRejectedValue(
            new Error('Недостатньо прав для цієї дії'),
        );
        renderCard(true);

        const toggle = await screen.findByRole('switch');
        await waitFor(() => expect(toggle).toBeEnabled());
        await userEvent.click(toggle);

        expect(await screen.findByRole('alert')).toHaveTextContent('Недостатньо прав для цієї дії');
    });
});
