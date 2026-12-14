import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { orderInsightApi, type Trend, type TrendCounts } from '@/api/orderInsight.api';
import { trend, trendCounts } from '@/test/orderTrend';

import { PlantDay } from './PlantDay';
import { TrendCell } from './TrendCell';

vi.mock('@/api/orderInsight.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orderInsight.api')>();
    return { ...actual, orderInsightApi: { trend: vi.fn(), battery: vi.fn() } };
});

/** «ЗВ-13»: the plant's day over the board, and the three periods under it. */

const open = (day: Trend) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(['orders', 'trend', 'day'], day);
    return render(
        <QueryClientProvider client={client}>
            <PlantDay day={day} />
        </QueryClientProvider>,
    );
};

describe('«Завод сьогодні»', () => {
    beforeEach(() => {
        vi.mocked(orderInsightApi.trend).mockImplementation((period) =>
            Promise.resolve(
                trend({ period, plant: trendCounts({ now: 300, prev: 400, prev_whole: 900 }) }),
            ),
        );
    });

    it('says the count, the change in a word, and the hour both stop at', () => {
        open(trend());
        expect(screen.getByText('+775')).toBeVisible();
        expect(screen.getByText('▲ 6 % до суботи, 12.12')).toBeVisible();
        expect(screen.getByText(/на 6 % більше/)).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Порівняння на ту саму годину, 14:05' }),
        ).toHaveAttribute('aria-expanded', 'false');
    });

    it('opens the day, the week and the month, each against the one before', async () => {
        open(trend());
        await userEvent.click(screen.getByRole('button', { name: /Порівняння/ }));
        const table = screen.getByRole('table', { name: 'Скільки зробив завод' });
        expect(await within(table).findByText('Цей місяць')).toBeVisible();
        const rows = within(table).getAllByRole('row').slice(1);
        expect(rows).toHaveLength(3);
        expect(rows[1]).toHaveTextContent('Цей тиждень');
        expect(rows[1]).toHaveTextContent('на 25 % менше');
        expect(orderInsightApi.trend).toHaveBeenCalledWith('week');
        expect(orderInsightApi.trend).toHaveBeenCalledWith('month');
        await userEvent.click(screen.getByRole('button', { name: 'Закрити порівняння' }));
        expect(screen.queryByRole('table')).toBeNull();
    });

    it('a period that did not load says so and keeps the others', async () => {
        vi.mocked(orderInsightApi.trend).mockImplementation((period) =>
            period === 'month'
                ? Promise.reject(new ApiError(502, null))
                : Promise.resolve(trend({ period })),
        );
        open(trend());
        await userEvent.click(screen.getByRole('button', { name: /Порівняння/ }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Порівняння не завантажилось');
        expect(screen.getByText('Цей тиждень')).toBeVisible();
    });
});

describe('«Сьогодні» of a row', () => {
    const cell = (counts: Partial<TrendCounts>) =>
        render(<TrendCell counts={trendCounts(counts)} day="2026-12-14" />);

    it('never shows a percent over nothing, nor a zero for a day not begun', () => {
        cell({ now: 45, prev: 0, last_worked: null });
        expect(screen.getByText('+45')).toBeVisible();
        expect(document.body.textContent).not.toMatch(/%|∞/);
    });

    it('a row nobody has touched is plain words', () => {
        cell({ now: 0, prev: 0, prev_whole: 0, last_worked: null });
        expect(screen.getAllByText('ще не робили').length).toBeGreaterThan(0);
        expect(document.body.textContent).not.toMatch(/[▲▼%]/);
    });
});
