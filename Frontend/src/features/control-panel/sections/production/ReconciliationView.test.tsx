import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi } from '@/api/production.api';
import { ToastProvider } from '@/components/ui';
import ReconciliationView from './ReconciliationView';
import { DAY, foremanLine, reconRow, scanEvent } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getReconciliation: vi.fn(),
            getWorkerScans: vi.fn(),
            getForemanLines: vi.fn(),
            getReconcileExit: vi.fn(),
            getRefusals: vi.fn(),
        },
    };
});

const totals = { scanned: 0, foreman: 0, unattributed: 0, bind_rate: null };

function renderView() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<ReconciliationView attDate={DAY} />, { wrapper });
}

const rowNames = () =>
    screen
        .getAllByTestId('reconciliation-row')
        .map((row) => within(row).getByRole('rowheader').textContent);

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getForemanLines).mockResolvedValue([]);
    vi.mocked(productionApi.getRefusals).mockResolvedValue({
        start: DAY,
        end: DAY,
        total: 0,
        capped: false,
        rows: [],
        by_person: [],
        by_table: [],
    });
    vi.mocked(productionApi.getReconcileExit).mockResolvedValue({
        needed: 5,
        bind_percent: 95,
        delta_percent: 2,
        lookback_days: 31,
        days: [],
        streak: 0,
        passed: false,
    });
});

const noScans = (id: number, full_name: string) => ({
    worker: { id, full_name },
    events: [],
    counts: { assembled: 0, welded: 0, soldered: 0, tested_ok: 0, tested_defect: 0 },
});

describe('ReconciliationView', () => {
    it('puts the biggest gap on top, whatever order the rows came in', async () => {
        vi.mocked(productionApi.getReconciliation).mockResolvedValue({
            date: DAY,
            rows: [
                reconRow({
                    worker_id: 1,
                    full_name: 'Андрієнко Ада',
                    scanned: 11,
                    foreman: 10,
                    delta: 1,
                }),
                reconRow({
                    worker_id: 2,
                    full_name: 'Бондар Борис',
                    scanned: 3,
                    foreman: 10,
                    delta: -7,
                }),
                reconRow({
                    worker_id: 3,
                    full_name: 'Власенко Віра',
                    scanned: 13,
                    foreman: 10,
                    delta: 3,
                }),
            ],
            totals: { scanned: 27, foreman: 30, unattributed: 2, bind_rate: 0.931 },
        });
        renderView();

        await screen.findByText('Бондар Борис');
        expect(rowNames()).toEqual(['Бондар Борис', 'Власенко Віра', 'Андрієнко Ада']);

        // ±5 and past is somebody's wrong book; ±1 is worth a look.
        expect(screen.getByText('−7').className).toContain('text-danger');
        expect(screen.getByText('+3').className).toContain('text-warning');
        expect(screen.getByText('+1').className).toContain('text-warning');

        expect(
            screen.getByText(
                'Дві книги ведуться паралельно. Поки не зійдуться - платить табель бригадира.',
            ),
        ).toBeInTheDocument();
        expect(screen.getByText('93%')).toBeInTheDocument();
    });

    it('says the scans went to nobody when none of them joins a person', async () => {
        vi.mocked(productionApi.getReconciliation).mockResolvedValue({
            date: DAY,
            rows: [],
            totals: { scanned: 0, foreman: 0, unattributed: 4, bind_rate: 0 },
        });
        renderView();

        expect(await screen.findByText(/жодне не записане на людину/)).toBeInTheDocument();
        expect(screen.queryByText(/немає ні сканувань/)).not.toBeInTheDocument();
        expect(screen.queryByTestId('reconciliation-row')).not.toBeInTheDocument();
    });

    it('keeps two workers of one name as two rows and opens the one clicked', async () => {
        vi.mocked(productionApi.getReconciliation).mockResolvedValue({
            date: DAY,
            rows: [
                reconRow({
                    worker_id: 5,
                    full_name: 'Іваненко Іван',
                    scanned: 12,
                    foreman: 10,
                    delta: 2,
                }),
                reconRow({
                    worker_id: 6,
                    full_name: 'Іваненко Іван',
                    scanned: 4,
                    foreman: 2,
                    delta: 2,
                }),
                reconRow({
                    worker_id: null,
                    full_name: 'картку видалено',
                    scanned: 0,
                    foreman: 6,
                    delta: -6,
                }),
            ],
            totals,
        });
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue({
            worker: { id: 6, full_name: 'Іваненко Іван' },
            events: [scanEvent({ worker_id: 6 })],
            counts: { assembled: 0, welded: 1, soldered: 0, tested_ok: 0, tested_defect: 0 },
        });
        renderView();

        const namesakes = await screen.findAllByRole('button', { name: 'Іваненко Іван' });
        expect(namesakes).toHaveLength(2);
        // The deleted card is a row of its own, and there is nobody to open.
        expect(screen.getByText('картку видалено')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'картку видалено' })).not.toBeInTheDocument();

        await userEvent.click(namesakes[1]!);

        await waitFor(() => expect(productionApi.getWorkerScans).toHaveBeenCalledWith(6, DAY));
        const dialog = await screen.findByRole('dialog');
        expect(await within(dialog).findByText('08:12')).toBeInTheDocument();
        // The foreman's side is this person's row only, not the namesake's.
        expect(within(dialog).getByText('скан. 4 / табель 2')).toBeInTheDocument();
        expect(within(dialog).queryByText('скан. 12 / табель 10')).not.toBeInTheDocument();
    });

    it("lists the foreman's own lines under each foreman, scrap with its reason", async () => {
        vi.mocked(productionApi.getReconciliation).mockResolvedValue({
            date: DAY,
            rows: [
                reconRow({
                    worker_id: 1,
                    full_name: 'Коваль Марія',
                    scanned: 12,
                    // min(10, 8) good minus max(2, 0) scrap: the net the rule gives
                    // for the three lines below.
                    foreman: 6,
                    delta: 6,
                }),
            ],
            totals,
        });
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue(noScans(1, 'Коваль Марія'));
        vi.mocked(productionApi.getForemanLines).mockResolvedValue([
            foremanLine({ id: 1, shift_id: 40, foreman_name: 'Петренко Петро', amount: 10 }),
            foremanLine({
                id: 2,
                shift_id: 40,
                foreman_name: 'Петренко Петро',
                amount: 2,
                time_period: 'AFTERNOON',
                is_defect: true,
                defect_reason: 'Непропай',
            }),
            foremanLine({
                id: 3,
                shift_id: 41,
                foreman_name: 'Сидоренко Олег',
                amount: 8,
                time_period: 'EVENING',
            }),
        ]);
        renderView();

        await userEvent.click(await screen.findByRole('button', { name: 'Коваль Марія' }));

        await waitFor(() => expect(productionApi.getForemanLines).toHaveBeenCalledWith(1, DAY));
        const dialog = await screen.findByRole('dialog');

        // Two foremen, two books: each line stays under the foreman who wrote it.
        const first = await within(dialog).findByRole('region', { name: 'Петренко Петро' });
        const firstLines = within(first).getAllByTestId('foreman-line');
        expect(firstLines).toHaveLength(2);
        expect(firstLines[0]).toHaveTextContent(/ПА-48\s*Зварювання · Ранок/);
        expect(firstLines[0]).toHaveTextContent('10 шт.');
        expect(firstLines[1]).toHaveTextContent('День');
        expect(firstLines[1]).toHaveTextContent('Брак: Непропай');
        expect(firstLines[1]).toHaveTextContent('2 шт.');

        const second = within(dialog).getByRole('region', { name: 'Сидоренко Олег' });
        const secondLines = within(second).getAllByTestId('foreman-line');
        expect(secondLines).toHaveLength(1);
        expect(secondLines[0]).toHaveTextContent('Вечір');
        expect(secondLines[0]).toHaveTextContent('8 шт.');
        expect(secondLines[0]).not.toHaveTextContent('Брак');

        // The consolidated figure «Звірка» compares stays beside the raw lines.
        expect(within(dialog).getByText('скан. 12 / табель 6')).toBeInTheDocument();
    });

    it('says the foreman wrote nothing when the day has no lines for the person', async () => {
        vi.mocked(productionApi.getReconciliation).mockResolvedValue({
            date: DAY,
            rows: [
                reconRow({
                    worker_id: 1,
                    full_name: 'Коваль Марія',
                    scanned: 5,
                    foreman: 0,
                    delta: 5,
                }),
            ],
            totals,
        });
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue(noScans(1, 'Коваль Марія'));
        renderView();

        await userEvent.click(await screen.findByRole('button', { name: 'Коваль Марія' }));

        const dialog = await screen.findByRole('dialog');
        expect(
            await within(dialog).findByText('Бригадир за цей день нічого не записав.'),
        ).toBeInTheDocument();
        expect(within(dialog).queryByTestId('foreman-line')).not.toBeInTheDocument();
    });
});
