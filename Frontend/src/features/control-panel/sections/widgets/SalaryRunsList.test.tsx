import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SalaryRunsList from './SalaryRunsList';
import { directorApi, type SalaryRun } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: { getSalaryRuns: vi.fn() },
}));

/**
 * The two rates that price the payroll workbook live in the director's own
 * browser, and the posts that get the high one are read off «Довідник посад»
 * at the moment the button is pressed. Two copies of the same month
 * could therefore differ, and the sheet itself named neither number (audit
 * 26.08.2026, H-2). The server records every run; this is that record.
 */
const run = (over: Partial<SalaryRun> = {}): SalaryRun => ({
    id: 1,
    period_start: '2026-08-01',
    period_end: '2026-08-31',
    // Already in Europe/Kyiv when it leaves the backend (+03:00 in August),
    // so «14:33» is the minute on the shop floor and the assertions below are
    // literal — they hold whatever zone the machine running them is set to.
    generated_at: '2026-08-26T14:33:00+03:00',
    generated_by: 'Керівник Костянтин',
    rate_high: 180,
    rate_low: 150,
    high_rate_codes: ['senior_solderer', 'welder'],
    pricing_note: null,
    row_count: 61,
    total_hours: 9880,
    total_salary: 1583200,
    ...over,
});

function renderList() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(<SalaryRunsList />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('SalaryRunsList', () => {
    it('names the period and both rates the plant actually paid by', async () => {
        vi.mocked(directorApi.getSalaryRuns).mockResolvedValue([run()]);
        renderList();

        expect(await screen.findByText('01.08 - 31.08 - 180 / 150 ₴/год')).toBeInTheDocument();
    });

    it('names a run made since «Щ» by its rates sentence, not by a pair', async () => {
        const note = 'Ставки: Висока 180 ₴/год (Паяльщик), Звичайна 150 ₴/год (типова).';
        vi.mocked(directorApi.getSalaryRuns).mockResolvedValue([
            run({ rate_high: null, rate_low: null, high_rate_codes: [], pricing_note: note }),
        ]);
        renderList();

        expect(await screen.findByText(note)).toBeInTheDocument();
        expect(screen.getByText('01.08 - 31.08')).toBeInTheDocument();
    });

    it('says who made the workbook and when', async () => {
        // Not decoration: «за якими ставками рахували минулого разу» has no
        // answer at all unless the run carries a name and a minute.
        vi.mocked(directorApi.getSalaryRuns).mockResolvedValue([run()]);
        renderList();

        expect(await screen.findByText(/26\.08, 14:33, Керівник Костянтин/)).toBeInTheDocument();
        expect(screen.getByText(/людей: 61/)).toBeInTheDocument();
        expect(screen.getByText(/сума: 1 583 200 ₴/)).toBeInTheDocument();
    });

    it('drops the name for a run whose author has since left', async () => {
        // `generated_by_id` is SET NULL on delete and the name is kept beside
        // it — but a run made by the scheduler has no author at all.
        vi.mocked(directorApi.getSalaryRuns).mockResolvedValue([run({ generated_by: null })]);
        renderList();

        expect(await screen.findByText(/^26\.08, 14:33 · людей: 61/)).toBeInTheDocument();
    });

    it('says the first run is still to come rather than showing an empty box', async () => {
        vi.mocked(directorApi.getSalaryRuns).mockResolvedValue([]);
        renderList();

        expect(await screen.findByText(/Це буде перший записаний розрахунок/)).toBeInTheDocument();
    });
});
