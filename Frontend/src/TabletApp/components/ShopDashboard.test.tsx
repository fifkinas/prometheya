import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { publicApi } from '@/api/public.api';
import ShopDashboard from './ShopDashboard';

vi.mock('@/api/public.api', () => ({
    publicApi: {
        getLeaderboard: vi.fn(),
        getLiveShifts: vi.fn(),
        getQualityToday: vi.fn(),
        getProductionToday: vi.fn(),
    },
}));

function renderBoard() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<ShopDashboard />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(publicApi.getLeaderboard).mockResolvedValue([
        { full_name: 'Шевченко Іван', today_total: 40, today_output: 38 },
    ]);
    vi.mocked(publicApi.getLiveShifts).mockResolvedValue([]);
    vi.mocked(publicApi.getQualityToday).mockResolvedValue({ good: 0, defect: 0, defect_rate: 0 });
    vi.mocked(publicApi.getProductionToday).mockResolvedValue({
        welded: 37,
        soldered: 29,
        ready: 22,
    });
});

describe('ShopDashboard production tiles', () => {
    it('shows the three counts of the day and no names', async () => {
        renderBoard();

        const row = screen.getByRole('region', { name: 'Виробництво сьогодні' });
        expect(await within(row).findByText('37')).toBeInTheDocument();
        expect(within(row).getByText('29')).toBeInTheDocument();
        expect(within(row).getByText('22')).toBeInTheDocument();
        for (const label of ['Зварено', 'Спаяно', 'Готово сьогодні']) {
            expect(within(row).getByText(label)).toBeInTheDocument();
        }

        // The wall counted minted labels under this word until 19.09.2026,
        // and the whole shop read thirteen printed stickers as thirteen
        // built packs. Printing is not a stage of work («П-0»).
        expect(within(row).queryByText('Зібрано')).not.toBeInTheDocument();

        // The name is on the wall, in the leaderboard — never in this row,
        // and no percent league beside the counts either.
        expect(await screen.findByText('Шевченко Іван')).toBeInTheDocument();
        expect(within(row).queryByText('Шевченко Іван')).not.toBeInTheDocument();
        expect(row.textContent).not.toMatch(/%/);
    });

    it('draws a dash, not a zero, before the first answer', () => {
        vi.mocked(publicApi.getProductionToday).mockReturnValue(new Promise(() => {}));
        renderBoard();

        const row = screen.getByRole('region', { name: 'Виробництво сьогодні' });
        expect(within(row).getAllByText('—')).toHaveLength(3);
    });
});
