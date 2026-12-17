import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionChartsApi, type PersonNormBalance as Balance } from '@/api/productionCharts.api';
import { ToastProvider } from '@/components/ui';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';
import { typedDay } from '@/test/dateField';

import PersonNormBalance from './PersonNormBalance';
import type { ChartSpec } from './chartSeries';

vi.mock('@/api/productionCharts.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/productionCharts.api')>();
    return {
        ...actual,
        productionChartsApi: {
            ...actual.productionChartsApi,
            personNormBalance: vi.fn(),
            resetNormBalance: vi.fn(),
        },
    };
});
vi.mock('./ProductionChart', () => ({
    default: ({ spec }: { spec: ChartSpec }) => (
        <div data-testid="chart">{`${spec.label} · ${spec.rows.length} · ${spec.reference ?? ''}`}</div>
    ),
}));

const read = vi.mocked(productionChartsApi.personNormBalance);
const reset = vi.mocked(productionChartsApi.resetNormBalance);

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

function renderBlock(canReset = false, canChangePay = true) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(
        <PersonNormBalance
            workerId={4}
            start="2026-10-01"
            end="2026-10-25"
            canReset={canReset}
            canChangePay={canChangePay}
        />,
        { wrapper },
    );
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
            (await screen.findAllByText('Усі дні з нормою за цей час оплачено - балансу немає.'))
                .length,
        ).toBeGreaterThan(0);
    });

    it('lists a debit-only day with its units and no day percent («КЯ-5b»)', async () => {
        read.mockResolvedValue(
            balance({
                days: [
                    day('2026-10-22', 80, false),
                    {
                        ...day('2026-10-24', 0, false),
                        percent: null,
                        delta_percent: -2.5,
                        debit_only: true,
                        debit_units: -1,
                    },
                ],
            }),
        );
        renderBlock();

        const debit = await screen.findByRole('row', { name: /^24\.10\.2026/ });
        expect(
            within(debit).getByText('брак знайдено: −1 шт → −2,5 % (день без сканів)'),
        ).toBeInTheDocument();
        expect(within(debit).getByText('-')).toBeInTheDocument();
        expect(within(debit).getByText('−2,5 %')).toBeInTheDocument();
    });

    it('marks the days a reset took out and names the reset in the line («КЯ-12»)', async () => {
        read.mockResolvedValue(
            balance({
                since: '2026-10-23',
                reset_from: '2026-10-23',
                reset_note: 'скинуто 30.10.2026, Іваненко О.: розмова',
                days: [
                    { ...day('2026-10-22', 80, false), before_reset: true },
                    day('2026-10-23', 80, false),
                ],
            }),
        );
        renderBlock();

        const before = await screen.findByRole('row', { name: /^22\.10\.2026/ });
        expect(within(before).getByText('до скидання')).toBeInTheDocument();
        expect(within(before).getByText('−20 %')).not.toHaveClass('text-danger');
        expect(
            screen.getAllByText('(скинуто 30.10.2026, Іваненко О.: розмова)').length,
        ).toBeGreaterThan(0);
        expect(screen.queryByRole('button', { name: 'Скинути баланс з дати…' })).toBeNull();
    });

    it('resets from tomorrow by default with a reason, and closes only on the yes', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(balance());
        reset.mockRejectedValueOnce(new Error('Скинути власний баланс не можна'));
        reset.mockResolvedValueOnce(balance());
        renderBlock(true);

        await user.click(await screen.findByRole('button', { name: 'Скинути баланс з дати…' }));
        const dialog = await screen.findByRole('dialog');
        const save = within(dialog).getByRole('button', { name: 'Скинути баланс' });
        expect(within(dialog).getByLabelText('Рахувати з')).toHaveValue(
            typedDay(daysBeforeISO(todayKyivISO(), -1)),
        );
        expect(save).toBeDisabled();

        await user.type(within(dialog).getByLabelText('Причина'), 'ok');
        expect(save).toBeDisabled();
        await user.type(within(dialog).getByLabelText('Причина'), '  розмова');
        await user.click(save);

        expect(await within(dialog).findByRole('alert')).toBeInTheDocument();
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(reset).toHaveBeenLastCalledWith(4, daysBeforeISO(todayKyivISO(), -1), 'ok розмова');

        await user.click(save);
        await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    });

    it('draws the reset disabled with the reason for a corrector without the rules right («БХ-2a»)', async () => {
        const user = userEvent.setup();
        read.mockResolvedValue(balance());
        renderBlock(true, false);

        const button = await screen.findByRole('button', { name: 'Скинути баланс з дати…' });
        expect(button).toBeDisabled();
        expect(
            screen.getByText(
                'Скидання балансу змінює премію - його робить директор або керівник зміни',
            ),
        ).toBeInTheDocument();
        await user.click(button);
        expect(screen.queryByRole('dialog')).toBeNull();
        expect(reset).not.toHaveBeenCalled();
    });
});
