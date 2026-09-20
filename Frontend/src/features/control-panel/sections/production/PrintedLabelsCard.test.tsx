import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type PrintedRun } from '@/api/production.api';

import PrintedLabelsCard from './PrintedLabelsCard';
import { emptyPrinted } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: { ...actual.productionApi, getPrinted: vi.fn() },
    };
});

const api = vi.mocked(productionApi.getPrinted);

/** One press of «Друк», answered by a printer that confirmed everything. */
const run = (over: Partial<PrintedRun> = {}): PrintedRun => ({
    id: 1,
    created_at: '2026-09-20T09:12:00+00:00',
    worker_id: 51,
    worker_name: 'Коваленко Олег',
    workplace_code: 'a1_1',
    printer_code: 'st_a1_1',
    source: 'station',
    requested: 5,
    printed: 5,
    unprinted: 0,
    ...over,
});

function renderCard() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(<PrintedLabelsCard />, { wrapper });
}

/** The figure block that carries this caption, hint and all. */
function figure(label: string): HTMLElement {
    return screen.getByText(label).closest('div') as HTMLElement;
}

beforeEach(() => {
    vi.clearAllMocks();
    // The card opens on «Сьогодні», so every range it asks for is arithmetic
    // on the plant's own day — pin the day and the arithmetic is readable.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-20T09:00:00Z'));
    api.mockResolvedValue(emptyPrinted());
});

afterEach(() => {
    vi.useRealTimers();
});

describe('PrintedLabelsCard', () => {
    it('opens on today and says a printed label is not yet a pack', async () => {
        renderCard();

        expect(
            await screen.findByText(
                'Скільки наклейок з QR зійшло з принтерів. Надрукована наклейка — ще не зібраний виріб: виріб порахується, коли його відсканують на столі.',
            ),
        ).toBeInTheDocument();
        expect(api).toHaveBeenCalledWith('2026-09-20', '2026-09-20');
    });

    it('asks for the seven days ending today when «Тиждень» is pressed', async () => {
        const user = userEvent.setup();
        renderCard();

        await user.click(screen.getByRole('button', { name: 'Тиждень' }));

        expect(api).toHaveBeenCalledWith('2026-09-14', '2026-09-20');
    });

    it('keeps labels and presses as two figures, because a reprint asks again for a number that exists', async () => {
        api.mockResolvedValue(
            emptyPrinted({ total: 17, unattributed: 3, runs_total: 4, requested_total: 19 }),
        );
        renderCard();

        await screen.findByText('17');

        const labels = figure('Етикеток');
        expect(within(labels).getByText('17')).toBeInTheDocument();
        expect(within(labels).getByText('нікому не зараховано: 3')).toBeInTheDocument();

        const presses = figure('Запусків друку');
        expect(within(presses).getByText('4')).toBeInTheDocument();
        expect(within(presses).getByText('замовлено наклейок: 19')).toBeInTheDocument();
    });

    it('names only the fates that happened', async () => {
        // The three are slices of one number, so «стерто назавжди 0» is a fact
        // nobody asked for and the sentence leaves it out.
        api.mockResolvedValue(emptyPrinted({ total: 9, unscanned: 4, discarded: 2, erased: 0 }));
        renderCard();

        expect(
            await screen.findByText('З них не відскановано 4 · викинуто 2.'),
        ).toBeInTheDocument();
    });

    it('says so plainly when every label of the period reached a holder', async () => {
        api.mockResolvedValue(emptyPrinted({ total: 5 }));
        renderCard();

        expect(
            await screen.findByText('Усі етикетки цього періоду відсканували на збиранні.'),
        ).toBeInTheDocument();
    });

    it('says a printer that acknowledges nothing acknowledges nothing, instead of printing a nought', async () => {
        // A run on the server's own USB never answers; a «0» in that column
        // would read as a run that failed.
        api.mockResolvedValue(
            emptyPrinted({
                total: 5,
                runs_total: 1,
                runs_shown: 1,
                runs: [run({ printed: null })],
            }),
        );
        renderCard();

        expect(await screen.findByText('не підтверджує')).toBeInTheDocument();
    });

    it('calls out a run that left labels unprinted', async () => {
        api.mockResolvedValue(
            emptyPrinted({
                total: 8,
                runs_total: 1,
                runs_shown: 1,
                runs: [run({ requested: 10, printed: 8, unprinted: 2 })],
            }),
        );
        renderCard();

        expect(await screen.findByText('не вийшло 2')).toBeInTheDocument();
        // The figure that came out stands beside the badge, not instead of it:
        // eight labels are on the roll and two have to be printed again.
        expect(within(screen.getByRole('table')).getByText('8')).toBeInTheDocument();
    });

    it('names where a run was asked for, and a source this build has not heard of as itself', async () => {
        api.mockResolvedValue(
            emptyPrinted({
                total: 10,
                runs_total: 2,
                runs_shown: 2,
                runs: [
                    run(),
                    run({ id: 2, source: 'watch', workplace_code: null, worker_name: null }),
                ],
            }),
        );
        renderCard();

        expect(await screen.findByText('a1_1 · st_a1_1 · зі столу')).toBeInTheDocument();
        expect(screen.getByText('— · st_a1_1 · watch')).toBeInTheDocument();
        expect(screen.getByText('нікому не зараховано')).toBeInTheDocument();
    });

    it('refuses a period that ends before it starts, and does not make the server say it', async () => {
        renderCard();
        await screen.findByText('За цей період етикетки виробів не друкували.');
        api.mockClear();

        fireEvent.change(screen.getByLabelText('Кінець періоду'), {
            target: { value: '2026-09-19' },
        });

        expect(screen.getByRole('alert')).toHaveTextContent(
            'Кінець періоду раніший за початок. Поміняйте дати місцями.',
        );
        expect(api).not.toHaveBeenCalled();
    });

    it('refuses a period past the server’s ceiling and says how long it is', async () => {
        renderCard();
        await screen.findByText('За цей період етикетки виробів не друкували.');
        api.mockClear();

        fireEvent.change(screen.getByLabelText('Початок періоду'), {
            target: { value: '2026-01-01' },
        });

        expect(screen.getByRole('alert').textContent).toContain(
            'Проміжок довший за 92 днів (263).',
        );
        expect(api).not.toHaveBeenCalled();
    });

    it('says the table is the newest slice while the totals count the whole range', async () => {
        api.mockResolvedValue(
            emptyPrinted({ total: 900, runs_total: 240, runs_shown: 200, runs: [run()] }),
        );
        renderCard();

        expect(
            await screen.findByText(/Показано 200 останніх запусків із 240\./),
        ).toBeInTheDocument();
    });

    it('says the period was empty instead of drawing a board of noughts', async () => {
        renderCard();

        expect(
            await screen.findByText('За цей період етикетки виробів не друкували.'),
        ).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
    });
});
