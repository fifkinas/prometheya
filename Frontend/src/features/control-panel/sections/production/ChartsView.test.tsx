import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionChartsApi, type ProductionCharts } from '@/api/productionCharts.api';

import ChartsView from './ChartsView';
import type { ChartSpec } from './chartSeries';

vi.mock('@/api/productionCharts.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/productionCharts.api')>();
    return {
        ...actual,
        productionChartsApi: { ...actual.productionChartsApi, charts: vi.fn() },
    };
});
// recharts draws nothing in jsdom; the drawing is replaced by what it was asked to draw.
vi.mock('./ProductionChart', () => ({
    default: ({ spec }: { spec: ChartSpec }) => (
        <div data-testid="chart">{`${spec.label}: ${spec.series.map((s) => s.label).join(', ')}`}</div>
    ),
}));

const read = vi.mocked(productionChartsApi.charts);

const empty = (over: Partial<ProductionCharts> = {}): ProductionCharts => ({
    start: '2026-10-19',
    end: '2026-10-25',
    output_by_day: [
        { date: '2026-10-24', assembled: 0, welded: 0, soldered: 0, tested_ok: 0 },
        { date: '2026-10-25', assembled: 0, welded: 0, soldered: 0, tested_ok: 0 },
    ],
    norm_by_person_by_day: [],
    defects_by_reason: [],
    defects_by_producer: { people: [], unattributed: 0 },
    refusals_by_day: {
        available: true,
        start: '2026-10-19',
        end: '2026-10-25',
        days: [{ date: '2026-10-25', total: 0, by_reason: {} }],
    },
    tempo_by_article_by_week: [],
    reworks_by_week: [{ week: '2026-10-19', count: 0 }],
    ...over,
});

const person = (id: number, name: string, top: boolean, percent: number) => ({
    worker_id: id,
    full_name: name,
    post_label: 'Зварник',
    output: 10,
    top,
    days: [
        { date: '2026-10-24', percent: percent - 10 },
        { date: '2026-10-25', percent },
    ],
});

const seeded = (): ProductionCharts =>
    empty({
        output_by_day: [
            { date: '2026-10-24', assembled: 3, welded: 4, soldered: 2, tested_ok: 1 },
            { date: '2026-10-25', assembled: 0, welded: 6, soldered: 0, tested_ok: 0 },
        ],
        norm_by_person_by_day: [
            person(1, 'Бондар Іван', true, 120),
            person(2, 'Коваль Олена', true, 72),
            person(3, 'Ткач Петро', false, 55),
        ],
        defects_by_reason: [
            { reason: 'Непровар', count: 3 },
            { reason: null, count: 1 },
        ],
        defects_by_producer: {
            people: [{ worker_id: 2, full_name: 'Коваль Олена', count: 3 }],
            unattributed: 1,
        },
        refusals_by_day: {
            available: true,
            start: '2026-10-19',
            end: '2026-10-25',
            days: [{ date: '2026-10-25', total: 5, by_reason: { duplicate: 3, stage: 2 } }],
        },
        tempo_by_article_by_week: [
            {
                battery_id: 7,
                battery_name: 'PRO-6S3P',
                stage: 'welded',
                n: 12,
                points: [{ week: '2026-10-19', median_seconds: 252, n: 12 }],
            },
        ],
        reworks_by_week: [{ week: '2026-10-19', count: 2 }],
    });

function renderView() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<ChartsView />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('ChartsView («КЯ-6»)', () => {
    it('says its own sentence for every chart of an empty answer, and draws no axis', async () => {
        read.mockResolvedValue(empty());
        renderView();

        expect(
            await screen.findByText(
                'За цей період сканів зварювання й паяння не було — цех ще не сканував.',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                'За цей період днів з нормою не було — сканів на столах з нормою немає.',
            ),
        ).toBeInTheDocument();
        expect(screen.getAllByText('Браку не знайдено.')).toHaveLength(2);
        expect(screen.getByText('Відмов не було.')).toBeInTheDocument();
        expect(
            screen.getByText(
                'Темп ще не порахувати: за період немає трьох сканів поспіль за одним столом.',
            ),
        ).toBeInTheDocument();
        expect(screen.getByText('Повторних проходів не було.')).toBeInTheDocument();
        expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    });

    it('says the refusal counter is unreadable instead of a zero', async () => {
        read.mockResolvedValue(
            empty({
                refusals_by_day: {
                    available: false,
                    start: '2026-10-19',
                    end: '2026-10-25',
                    days: [],
                },
            }),
        );
        renderView();

        expect(
            await screen.findByText('Відмови не прочитано: лічильник (Redis) не відповідає.'),
        ).toBeInTheDocument();
        expect(screen.queryByText('Відмов не було.')).not.toBeInTheDocument();
    });

    it('draws every series of a seeded answer, in the order of the brief', async () => {
        read.mockResolvedValue(seeded());
        renderView();

        const charts = (await screen.findAllByTestId('chart')).map((chart) => chart.textContent);
        expect(charts).toEqual([
            'Виготовлено по днях за етапами: Зібрано, Зварено, Спаяно, ВТК: готово',
            'Відсоток норми по днях, вісім людей з найбільшою кількістю сканів: Бондар Іван, Коваль Олена',
            'Відсоток норми за 25.10: Норма',
            'Брак за причинами: Брак',
            'Брак за тими, хто робив виріб: Брак',
            'Відмови сканера по днях за причинами: дублікат, не той етап',
            'Темп — медіана хвилин на виріб по тижнях: PRO-6S3P · Зварювання',
            'Повторні проходи по тижнях: Повторні проходи',
        ]);
        // The refusal card names its own span, whatever period is picked.
        expect(screen.getByText('Відмови сканера за 7 днів')).toBeInTheDocument();
    });

    it('puts the numbers in a table, and the people beyond the eight under the day', async () => {
        read.mockResolvedValue(seeded());
        renderView();

        await screen.findAllByTestId('chart');
        const rest = screen.getByRole('table', { name: 'Решта за 25.10' });
        expect(within(rest).getByText('Ткач Петро')).toBeInTheDocument();
        expect(within(rest).getByText('55 %')).toBeInTheDocument();

        const output = screen.getByRole('table', { name: 'Виготовлено по днях за етапами' });
        expect(within(output).getByRole('row', { name: '24.10 3 4 2 1' })).toBeInTheDocument();
        const producers = screen.getByRole('table', { name: 'Брак за тими, хто робив виріб' });
        expect(within(producers).getByText('Нікого не названо')).toBeInTheDocument();
        const reasons = screen.getByRole('table', { name: 'Брак за причинами' });
        expect(within(reasons).getByText('Без причини')).toBeInTheDocument();
        const tempo = screen.getByRole('table', {
            name: 'Темп — медіана хвилин на виріб по тижнях',
        });
        expect(within(tempo).getByText('4,2 хв')).toBeInTheDocument();
    });

    it('moves the day of the bars when another day is picked', async () => {
        read.mockResolvedValue(seeded());
        renderView();

        await screen.findAllByTestId('chart');
        fireEvent.change(screen.getByLabelText('День'), { target: { value: '2026-10-24' } });
        expect(screen.getByText('Відсоток норми за 24.10: Норма')).toBeInTheDocument();
        const rest = screen.getByRole('table', { name: 'Решта за 24.10' });
        expect(within(rest).getByText('45 %')).toBeInTheDocument();
    });

    it('asks for the period it is given, and reads again for another span', async () => {
        read.mockResolvedValue(empty());
        renderView();

        await screen.findByText('Відмов не було.');
        const [start, end] = read.mock.calls[0] ?? [];
        expect(start && end && start <= end).toBe(true);
        fireEvent.click(screen.getByRole('button', { name: '7 днів' }));
        await screen.findByText('Відмов не було.');
        expect(read).toHaveBeenCalledTimes(2);
    });
});
