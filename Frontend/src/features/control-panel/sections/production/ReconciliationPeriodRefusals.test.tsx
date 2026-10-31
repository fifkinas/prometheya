import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type DashboardPerson } from '@/api/production.api';
import type { PeriodRefusals } from '@/api/refusals.schema';
import { ToastProvider } from '@/components/ui';

import ReconciliationPeriodRefusals from './ReconciliationPeriodRefusals';
import { person } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getRefusals: vi.fn(),
            downloadRefusals: vi.fn(),
        },
    };
});

const DAY = '2026-10-20';

const PERIOD: PeriodRefusals = {
    start: '2026-10-14',
    end: DAY,
    total: 3,
    capped: false,
    rows: [
        {
            id: 3,
            at: '2026-10-20T07:00:00Z',
            workplace_code: 'w1_1',
            workplace_label: 'Зварка 1',
            worker_id: null,
            worker_name: null,
            serial: null,
            scanned_text: 'https://svarog.net.ua/w/a1_1',
            route: 'scan',
            reason: 'label',
            detail: 'Це наклейка стола, а не етикетка виробу.',
            source: 'station',
        },
        {
            id: 2,
            at: '2026-10-19T07:00:00Z',
            workplace_code: 'a1_1',
            workplace_label: 'Збірка 1',
            worker_id: 4,
            worker_name: 'Бойко Олег',
            serial: '0000012345',
            scanned_text: null,
            route: 'scan',
            reason: 'duplicate',
            detail: 'Цей виріб уже зібрано.',
            source: 'station',
        },
        {
            id: 1,
            at: '2026-10-18T07:00:00Z',
            workplace_code: 'a1_1',
            workplace_label: 'Збірка 1',
            worker_id: 4,
            worker_name: 'Бойко Олег',
            serial: '0000012344',
            scanned_text: null,
            route: 'scan',
            reason: 'duplicate',
            detail: 'Цей виріб уже зібрано.',
            source: 'station',
        },
    ],
    by_person: [
        { worker_id: 4, worker_name: 'Бойко Олег', total: 2, by_reason: { duplicate: 2 } },
        { worker_id: null, worker_name: null, total: 1, by_reason: { label: 1 } },
    ],
    by_table: [
        {
            workplace_id: 11,
            workplace_code: 'a1_1',
            label_uk: 'Збірка 1',
            total: 2,
            by_reason: { duplicate: 2 },
        },
        {
            workplace_id: 12,
            workplace_code: 'w1_1',
            label_uk: 'Зварка 1',
            total: 1,
            by_reason: { label: 1 },
        },
    ],
};

const EMPTY: PeriodRefusals = {
    ...PERIOD,
    total: 0,
    rows: [],
    by_person: [],
    by_table: [],
};

function renderBlock(people?: DashboardPerson[]) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ReconciliationPeriodRefusals attDate={DAY} people={people} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('ReconciliationPeriodRefusals', () => {
    beforeEach(() => {
        vi.mocked(productionApi.getRefusals).mockReset();
        vi.mocked(productionApi.downloadRefusals).mockReset();
    });

    it('asks for the week ending on the panel’s day and draws people first, then the rows', async () => {
        vi.mocked(productionApi.getRefusals).mockResolvedValue(PERIOD);
        renderBlock();

        expect(await screen.findByText('Відмови за людиною')).toBeInTheDocument();
        expect(productionApi.getRefusals).toHaveBeenCalledWith({ start: '2026-10-14', end: DAY });

        const people = screen.getAllByRole('listitem').map((li) => li.textContent);
        expect(people).toEqual(['Бойко Олег2дублікат 2', 'стіл вільний1хибний номер 1']);

        const rows = screen.getAllByRole('row').slice(1);
        expect(rows).toHaveLength(3);
        expect(within(rows[0]!).getByText('https://svarog.net.ua/w/a1_1')).toBeInTheDocument();
        expect(within(rows[0]!).getByText('стіл вільний')).toBeInTheDocument();
        expect(within(rows[1]!).getByText('0000012345')).toBeInTheDocument();
        expect(within(rows[1]!).getByText('Цей виріб уже зібрано.')).toBeInTheDocument();
    });

    it('narrows by person, keeping every name in the picker', async () => {
        vi.mocked(productionApi.getRefusals).mockImplementation((q) =>
            Promise.resolve(
                q.workerId === 4 ? { ...PERIOD, total: 2, rows: PERIOD.rows.slice(1) } : PERIOD,
            ),
        );
        renderBlock();
        await screen.findByText('Відмови за людиною');

        await userEvent.selectOptions(screen.getByLabelText('Людина'), '4');

        await waitFor(() => expect(screen.getAllByRole('row')).toHaveLength(3));
        expect(productionApi.getRefusals).toHaveBeenLastCalledWith({
            start: '2026-10-14',
            end: DAY,
            workerId: 4,
            workplaceId: null,
            reason: null,
        });
        const options = within(screen.getByLabelText('Людина'))
            .getAllByRole('option')
            .map((o) => o.textContent);
        expect(options).toEqual(['Усі', 'Бойко Олег']);
    });

    it('draws the person filter for a senior without view_all_logs, his board people first («КЯ-13»)', async () => {
        // A senior's board is his own trade since «КЯ-16»; the server gates the
        // filter by the same scope, so no right of its own decides whether it is drawn.
        vi.mocked(productionApi.getRefusals).mockResolvedValue(PERIOD);
        renderBlock([
            person({ worker_id: 7, full_name: 'Зварник Андрій' }),
            person({ worker_id: null, full_name: 'приховано' }),
            person({ worker_id: 4, full_name: 'Бойко Олег' }),
        ]);
        await screen.findByText('Відмови за людиною');

        const options = within(screen.getByLabelText('Людина'))
            .getAllByRole('option')
            .map((o) => o.textContent);
        expect(options).toEqual(['Усі', 'Зварник Андрій', 'Бойко Олег']);
    });

    it('says a quiet period in words', async () => {
        vi.mocked(productionApi.getRefusals).mockResolvedValue(EMPTY);
        renderBlock();

        expect(
            await screen.findByText('За цей період жоден стіл не відмовив у скануванні.'),
        ).toBeInTheDocument();
    });

    it('downloads the sheet with the same period and filters', async () => {
        vi.mocked(productionApi.getRefusals).mockResolvedValue(PERIOD);
        vi.mocked(productionApi.downloadRefusals).mockResolvedValue(undefined);
        renderBlock();
        await screen.findByText('Відмови за людиною');

        await userEvent.selectOptions(screen.getByLabelText('Клас'), 'duplicate');
        await userEvent.click(screen.getByRole('button', { name: 'Завантажити Excel' }));

        expect(productionApi.downloadRefusals).toHaveBeenCalledWith({
            start: '2026-10-14',
            end: DAY,
            workerId: null,
            workplaceId: null,
            reason: 'duplicate',
        });
    });
});
