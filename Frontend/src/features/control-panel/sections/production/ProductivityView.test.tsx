import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productivityApi, type ProductivityPerson } from '@/api/productivity.api';
import { ToastProvider } from '@/components/ui';

import ProductivityView from './ProductivityView';

/**
 * «Люди → За період» («У-3», «У-3b»).
 *
 * Pinned: a person who changed trades reads as two rows under one name; the
 * surname search narrows the table and says when it finds nobody; the range
 * opens on this month so far and a refusal is the server's own sentence; a
 * name opens the person's card — the stages, the days without zero rows, the
 * defects traced back — and both reads come as a workbook.
 */

vi.mock('@/api/productivity.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/productivity.api')>();
    return {
        ...actual,
        productivityApi: {
            people: vi.fn(),
            person: vi.fn(),
            downloadPeople: vi.fn(),
            downloadPerson: vi.fn(),
        },
    };
});

function person(overrides: Partial<ProductivityPerson> = {}): ProductivityPerson {
    return {
        worker_id: 7,
        full_name: 'Шевченко Олена',
        post_label: 'Паяльщиця',
        stages: [
            {
                stage: 'welded',
                packs: 5,
                days: 1,
                packs_a_day: 5,
                tempo: null,
                norm_days: 0.4,
            },
            {
                stage: 'soldered',
                packs: 8,
                days: 2,
                packs_a_day: 4,
                tempo: { median_seconds: 240, n: 6 },
                norm_days: 1.25,
            },
        ],
        ...overrides,
    };
}

function renderView() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<ProductivityView />, { wrapper });
}

describe('ProductivityView', () => {
    beforeEach(() => {
        vi.mocked(productivityApi.people).mockReset();
        vi.mocked(productivityApi.person).mockReset();
        vi.mocked(productivityApi.downloadPeople).mockReset();
        vi.mocked(productivityApi.downloadPerson).mockReset();
    });

    it('reads one person who changed trades as two rows, the range opening on the month', async () => {
        vi.mocked(productivityApi.people).mockResolvedValue([person()]);
        renderView();

        const name = await screen.findByRole('button', { name: 'Шевченко Олена' });
        expect(name.closest('th')).toHaveAttribute('rowspan', '2');
        const [start, end] = vi.mocked(productivityApi.people).mock.calls[0] ?? [];
        expect(start).toMatch(/^\d{4}-\d{2}-01$/);
        expect(end?.slice(0, 7)).toBe(start?.slice(0, 7));

        const soldered = screen.getByText('Паяння').closest('tr');
        expect(soldered).toHaveTextContent('Паяння824');
        expect(soldered).toHaveTextContent('1,25');
        expect(soldered).toHaveTextContent('15');
        expect(soldered).toHaveTextContent('4,0 хв на штуку');
        const welded = screen.getByText('Зварювання').closest('tr');
        // One scan a day is no tempo: said in words, never 0 and never a dash.
        expect(within(welded as HTMLElement).getByText('мало даних')).toBeInTheDocument();
        expect(within(welded as HTMLElement).queryByText('-')).not.toBeInTheDocument();
    });

    // «M2-21a», F12: the output stays and the person is not named or opened.
    it('reads two masked people as two rows, with nothing to open', async () => {
        const error = vi.spyOn(console, 'error').mockImplementation(() => undefined);
        vi.mocked(productivityApi.people).mockResolvedValue([
            person({ worker_id: null, full_name: 'приховано', post_label: null }),
            person({ worker_id: null, full_name: 'приховано', post_label: null }),
        ]);
        renderView();

        const masked = await screen.findAllByText('приховано');
        expect(masked).toHaveLength(2);
        expect(screen.queryByRole('button', { name: 'приховано' })).toBeNull();
        // A repeated key is React's console error, and it drops rows on an update.
        expect(error).not.toHaveBeenCalled();
        error.mockRestore();
    });

    it('narrows by surname and says when nobody matches', async () => {
        const user = userEvent.setup();
        vi.mocked(productivityApi.people).mockResolvedValue([
            person(),
            person({ worker_id: 9, full_name: 'Коваль Іван', post_label: null }),
        ]);
        renderView();
        await screen.findByRole('button', { name: 'Коваль Іван' });

        await user.type(screen.getByLabelText('Прізвище'), 'шевч');
        expect(screen.queryByRole('button', { name: 'Коваль Іван' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Шевченко Олена' })).toBeInTheDocument();

        await user.clear(screen.getByLabelText('Прізвище'));
        await user.type(screen.getByLabelText('Прізвище'), 'Бондар');
        expect(
            screen.getByText('Нікого з прізвищем «Бондар» серед тих, хто сканував.'),
        ).toBeInTheDocument();
    });

    it('says the server refusal for a range too long in its own words', async () => {
        vi.mocked(productivityApi.people).mockRejectedValue(
            new ApiError(422, { detail: 'Період — не більше 92 днів' }),
        );
        renderView();
        expect(await screen.findByRole('alert')).toHaveTextContent('92 днів');
    });

    it('says an empty range in words', async () => {
        vi.mocked(productivityApi.people).mockResolvedValue([]);
        renderView();
        expect(
            await screen.findByText('За ці дні на столах ніхто не сканував.'),
        ).toBeInTheDocument();
    });

    it("opens a person's card: the days without zero rows, the defects, the workbook", async () => {
        const user = userEvent.setup();
        vi.mocked(productivityApi.people).mockResolvedValue([person()]);
        vi.mocked(productivityApi.person).mockResolvedValue({
            ...person(),
            start: '2026-10-01',
            end: '2026-10-03',
            days: [
                { date: '2026-10-01', packs: { welded: 5 } },
                { date: '2026-10-03', packs: { soldered: 8 } },
            ],
            defects_made: 2,
        });
        vi.mocked(productivityApi.downloadPerson).mockResolvedValue(undefined);
        renderView();

        await user.click(await screen.findByRole('button', { name: 'Шевченко Олена' }));
        const dialog = await screen.findByRole('dialog');
        expect(await within(dialog).findByText('01.10.2026')).toBeInTheDocument();
        expect(within(dialog).queryByText('02.10.2026')).not.toBeInTheDocument();
        expect(
            within(dialog).getByText('Брак, який ВТК повернуло на роботу цієї людини: 2'),
        ).toBeInTheDocument();

        await user.click(within(dialog).getByRole('button', { name: 'Завантажити xlsx' }));
        expect(productivityApi.downloadPerson).toHaveBeenCalledWith(
            7,
            'Шевченко Олена',
            expect.stringMatching(/-01$/),
            expect.any(String),
        );
    });

    it('downloads the whole table for the range', async () => {
        const user = userEvent.setup();
        vi.mocked(productivityApi.people).mockResolvedValue([person()]);
        vi.mocked(productivityApi.downloadPeople).mockResolvedValue(undefined);
        renderView();
        await screen.findByRole('button', { name: 'Шевченко Олена' });
        await user.click(screen.getByRole('button', { name: 'Завантажити xlsx' }));
        expect(productivityApi.downloadPeople).toHaveBeenCalledTimes(1);
    });
});
