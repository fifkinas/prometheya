import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type ExitDay, type ReconcileExit } from '@/api/production.api';
import ReconciliationExit from './ReconciliationExit';
import { reconRow } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: { ...actual.productionApi, getReconcileExit: vi.fn() },
    };
});

function renderCard() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<ReconciliationExit />, { wrapper });
}

const day = (over: Partial<ExitDay> = {}): ExitDay => ({
    date: '2031-03-14',
    scans: 20,
    bound: 20,
    bind_rate: 1,
    bind_ok: true,
    rows: 1,
    rows_over: 0,
    worst: null,
    delta_ok: true,
    passed: true,
    ...over,
});

const exit = (over: Partial<ReconcileExit> = {}): ReconcileExit => ({
    needed: 5,
    bind_percent: 95,
    delta_percent: 2,
    lookback_days: 31,
    days: [],
    streak: 0,
    passed: false,
    ...over,
});

const dayRows = () => screen.getAllByTestId('exit-day');

beforeEach(() => {
    vi.clearAllMocks();
});

describe('ReconciliationExit', () => {
    it('says the count has not started when neither book holds a day', async () => {
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(exit());
        renderCard();

        expect(
            await screen.findByText(/За останні 31 день немає ні сканувань, ні записів бригадира/),
        ).toBeInTheDocument();
        expect(screen.queryByTestId('exit-day')).not.toBeInTheDocument();
    });

    it('names the rule with the thresholds the server sent', async () => {
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(exit());
        renderCard();

        expect(
            await screen.findByText(/5 робочих днів поспіль закріплено за людьми щонайменше 95%/),
        ).toBeInTheDocument();
        expect(screen.getByText(/більше ніж на 2%/)).toBeInTheDocument();
    });

    it('shows the condition met after five passing days', async () => {
        const days = ['2031-03-15', '2031-03-14', '2031-03-13', '2031-03-12', '2031-03-11'].map(
            (date) => day({ date }),
        );
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(
            exit({ days, streak: 5, passed: true }),
        );
        renderCard();

        expect(await screen.findByText('Умову виконано: 5 з 5 днів поспіль')).toBeInTheDocument();
        expect(dayRows()).toHaveLength(5);
        const [newest] = dayRows();
        if (!newest) throw new Error('no day row');
        expect(within(newest).getByText('15.03')).toBeInTheDocument();
        expect(within(newest).getByText('виконано')).toBeInTheDocument();
    });

    it('counts the streak and says how many days are still missing', async () => {
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(
            exit({ days: [day(), day({ date: '2031-03-13' })], streak: 2 }),
        );
        renderCard();

        expect(await screen.findByText('Поспіль виконано: 2 з 5')).toBeInTheDocument();
        expect(screen.getByText(/Робочих днів із записами поки 2, потрібно 5/)).toBeInTheDocument();
    });

    it('never rounds a failing bind rate up to the threshold', async () => {
        // 1899 of 2000 is 94,95 % — shown as 94,9 %, not 95 %, beside «не виконано».
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(
            exit({
                days: [
                    day({
                        scans: 2000,
                        bound: 1899,
                        bind_rate: 0.9495,
                        bind_ok: false,
                        passed: false,
                    }),
                ],
            }),
        );
        renderCard();

        const row = await screen.findByTestId('exit-day');
        expect(
            within(row).getByText('закріплено 94,9% - потрібно щонайменше 95%'),
        ).toBeInTheDocument();
        expect(within(row).getByText('не виконано')).toBeInTheDocument();
    });

    it('names the row furthest off and never rounds its share down', async () => {
        // 52 against 50 is 4 %; 101 against 99 is 2,02 % and must read 2,1 %, never 2 %.
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(
            exit({
                days: [
                    day({
                        delta_ok: false,
                        passed: false,
                        rows_over: 3,
                        worst: {
                            ...reconRow({
                                full_name: 'Шпак Жанна',
                                battery_name: 'PRO-6S3P',
                                scanned: 101,
                                foreman: 99,
                                delta: 2,
                            }),
                            share: 0.0202,
                        },
                    }),
                ],
            }),
        );
        renderCard();

        const row = await screen.findByTestId('exit-day');
        expect(
            within(row).getByText(
                'найбільша розбіжність: Шпак Жанна, PRO-6S3P (Зварювання) - 101 проти 99 у бригадира, 2,1%; ще 2 рядки понад 2%',
            ),
        ).toBeInTheDocument();
    });

    it('says the foreman wrote no row instead of a percent of zero', async () => {
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(
            exit({
                days: [
                    day({
                        delta_ok: false,
                        passed: false,
                        rows_over: 1,
                        worst: {
                            ...reconRow({ scanned: 3, foreman: 0, delta: 3 }),
                            share: null,
                        },
                    }),
                ],
            }),
        );
        renderCard();

        const row = await screen.findByTestId('exit-day');
        expect(
            within(row).getByText(/3 скани, у табелі бригадира рядка немає$/),
        ).toBeInTheDocument();
    });

    it('marks a day without scans by what it lacks', async () => {
        vi.mocked(productionApi.getReconcileExit).mockResolvedValue(
            exit({
                days: [day({ scans: 0, bound: 0, bind_rate: null, bind_ok: false, passed: false })],
            }),
        );
        renderCard();

        const row = await screen.findByTestId('exit-day');
        expect(within(row).getByText('сканувань не було')).toBeInTheDocument();
        expect(within(row).getByText('розбіжностей з бригадиром немає')).toBeInTheDocument();
    });

    it('offers a retry when the read fails', async () => {
        vi.mocked(productionApi.getReconcileExit).mockRejectedValue(new Error('boom'));
        renderCard();

        expect(await screen.findByRole('alert')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Перерахувати вихід ще раз' }),
        ).toBeInTheDocument();
    });
});
