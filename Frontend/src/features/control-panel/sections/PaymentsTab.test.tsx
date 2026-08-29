import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { directorApi } from '@/api/director.api';
import PaymentsTab from './PaymentsTab';

vi.mock('@/api/director.api', () => ({ directorApi: { getPaymentsMonth: vi.fn() } }));

const MONTH = {
    month: '2026-08-01',
    days_in_month: 31,
    totals: { debt_amount: 0, debt_days: 0, month_amount: 0 },
    rates: { rate_high: 90, rate_low: 70, source: 'розрахунок 01.08.2026–15.08.2026' },
    people: [],
};

function renderTab(setRateHigh = vi.fn()) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    render(
        <PaymentsTab
            canPay
            canOverride
            rateHigh={120}
            setRateHigh={setRateHigh}
            rateLow={95}
            setRateLow={vi.fn()}
        />,
        { wrapper },
    );
    return { setRateHigh };
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getPaymentsMonth).mockResolvedValue(MONTH);
});

/**
 * The rate editor moved here from «Огляд» on 28.08.2026, onto the screen whose
 * numbers it decides.
 */
describe('the rate editor on «Оплати»', () => {
    it('edits the rates that the next payroll run will use', async () => {
        const user = userEvent.setup();
        const { setRateHigh } = renderTab();

        await user.click(await screen.findByRole('button', { name: 'Змінити' }));
        const high = screen.getByLabelText('Висока ставка, грн/год');
        await user.clear(high);
        await user.type(high, '130');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(setRateHigh).toHaveBeenCalledWith(130);
    });

    it('does not read as the same figure the month above was priced at', async () => {
        // Two rate numbers on one screen, and they disagree whenever somebody
        // changed a rate since the last run — 90/70 there, 120/95 here. Each
        // card has to say which run it is talking about or the reader picks
        // whichever they saw first.
        renderTab();

        expect(await screen.findByText('90 / 70 ₴')).toBeInTheDocument();
        expect(screen.getByText('Ставки останнього розрахунку')).toBeInTheDocument();
        expect(screen.getByText('розрахунок 01.08.2026–15.08.2026')).toBeInTheDocument();

        expect(screen.getByText('Ставки зарплати')).toBeInTheDocument();
        expect(
            screen.getByText('Застосуються під час наступного розрахунку ЗП'),
        ).toBeInTheDocument();
        expect(screen.getByText('120')).toBeInTheDocument();
    });
});
