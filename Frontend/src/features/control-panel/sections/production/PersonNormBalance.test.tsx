import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionChartsApi, type PersonNormBalance as Balance } from '@/api/productionCharts.api';

import PersonNormBalance from './PersonNormBalance';
import type { ChartSpec } from './chartSeries';

vi.mock('@/api/productionCharts.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/productionCharts.api')>();
    return {
        ...actual,
        productionChartsApi: { ...actual.productionChartsApi, personNormBalance: vi.fn() },
    };
});
vi.mock('./ProductionChart', () => ({
    default: ({ spec }: { spec: ChartSpec }) => (
        <div data-testid="chart">{`${spec.label} · ${spec.rows.length} · ${spec.reference ?? ''}`}</div>
    ),
}));

const read = vi.mocked(productionChartsApi.personNormBalance);

const day = (date: string, percent: number, paid: boolean): Balance['days'][number] => ({
    date,
    paid,
    source: 'scans',
    percent,
    delta_percent: percent - 100,
    tasks: [
        {
            task: 'welding',
            percent,
            articles: [
                {
                    battery_name: 'PRO-6S3P',
                    count: Math.round(percent / 5),
                    norm: 20,
                    delta_units: Math.round(percent / 5) - 20,
                },
            ],
        },
    ],
});

const balance = (over: Partial<Balance> = {}): Balance => ({
    worker_id: 4,
    start: '2026-10-01',
    end: '2026-10-25',
    balance_percent: -40,
    balance_days: -0.4,
    balance_units: -8,
    unit_article: 'PRO-6S3P',
    unit_task: 'welding',
    since: '2026-10-22',
    unpaid_days: 2,
    paid_days: 1,
    text: '−0,4 дня ≈ −8 шт PRO-6S3P',
    days: [day('2026-10-21', 50, true), day('2026-10-22', 80, false), day('2026-10-23', 80, false)],
    ...over,
});

function renderBlock() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<PersonNormBalance workerId={4} start="2026-10-01" end="2026-10-25" />, {
        wrapper,
    });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('PersonNormBalance («КЯ-5», «КЯ-6»)', () => {
    it('says the balance, the first unpaid day and every day it is made of', async () => {
        read.mockResolvedValue(balance());
        renderBlock();

        expect((await screen.findAllByText('−0,4 дня ≈ −8 шт PRO-6S3P')).length).toBe(2);
        expect(screen.getByRole('heading', { name: 'Баланс норми' })).toBeInTheDocument();
        expect(screen.getAllByText(/з 22\.10\.2026/).length).toBeGreaterThan(0);

        const paid = screen.getByRole('row', { name: /21\.10\.2026/ });
        expect(within(paid).getByText('оплачено')).toBeInTheDocument();
        expect(within(paid).getByText('Зварювання')).toBeInTheDocument();
        expect(within(paid).getByText('PRO-6S3P 10 / 20')).toBeInTheDocument();
        expect(within(paid).getByText('50 %')).toBeInTheDocument();
        expect(within(paid).getByText('−50 %')).toBeInTheDocument();

        const unpaid = screen.getByRole('row', { name: /^22\.10\.2026/ });
        expect(within(unpaid).queryByText('оплачено')).not.toBeInTheDocument();
        expect(within(unpaid).getByText('−20 %')).toHaveClass('text-danger');
    });

    it('reads the chart over the thirty days to the card’s last day, with the 100 % line', async () => {
        read.mockResolvedValue(balance());
        renderBlock();

        expect(await screen.findByTestId('chart')).toHaveTextContent(
            'Відсоток норми по днях за 30 днів · 30 · 100',
        );
        expect(read).toHaveBeenCalledWith(4, '2026-10-01', '2026-10-25');
        expect(read).toHaveBeenCalledWith(4, '2026-09-26', '2026-10-25');
    });

    it('says why there is no balance, and draws no chart without a norm day', async () => {
        read.mockResolvedValue(
            balance({
                balance_percent: null,
                balance_days: null,
                balance_units: null,
                since: null,
                unpaid_days: 0,
                paid_days: 0,
                text: null,
                days: [],
            }),
        );
        renderBlock();

        expect(await screen.findByText('За цей час днів з нормою не було.')).toBeInTheDocument();
        expect(screen.getByText('За останні 30 днів жодного дня з нормою.')).toBeInTheDocument();
        expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    });

    it('says when every norm day is already paid', async () => {
        read.mockResolvedValue(
            balance({
                balance_percent: null,
                balance_days: null,
                balance_units: null,
                since: null,
                unpaid_days: 0,
                paid_days: 1,
                text: null,
                days: [day('2026-10-21', 50, true)],
            }),
        );
        renderBlock();

        expect(
            (await screen.findAllByText('Усі дні з нормою за цей час оплачено — балансу немає.'))
                .length,
        ).toBeGreaterThan(0);
    });
});
