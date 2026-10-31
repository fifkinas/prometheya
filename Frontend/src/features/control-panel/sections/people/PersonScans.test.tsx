import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi } from '@/api/production.api';
import { ToastProvider } from '@/components/ui';
import { DAY, scanEvent } from '@/features/control-panel/sections/production/productionFixtures';
import PersonScans, { LONG_PRESS_MS } from './PersonScans';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getWorkerScans: vi.fn(),
            getNorms: vi.fn(),
            getChangeBatteryOptions: vi.fn(),
        },
    };
});

function renderScans(canCorrect = false) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<PersonScans workerId={7} attDate={DAY} canCorrect={canCorrect} />, { wrapper });
}

/** Three scans of two packs: «0000000125» welded twice, «0000000126» once. */
function threeScans() {
    vi.mocked(productionApi.getWorkerScans).mockResolvedValue({
        worker: { id: 7, full_name: 'Коваль Марія' },
        events: [
            scanEvent({ id: 3, serial: '0000000126', scanned_at: '2026-09-11T06:40:00Z' }),
            scanEvent({ id: 2, pass_no: 2, scanned_at: '2026-09-11T06:30:00Z' }),
            scanEvent({ id: 1 }),
        ],
        counts: { assembled: 0, welded: 3, soldered: 0, tested_ok: 0, tested_defect: 0 },
    });
    vi.mocked(productionApi.getNorms).mockResolvedValue({
        date: DAY,
        worker_id: 7,
        source: 'scans',
        tasks: [],
        bonus_enabled: false,
        threshold: 100,
    });
    vi.mocked(productionApi.getChangeBatteryOptions).mockResolvedValue({
        batteries: [{ id: 2, name: 'ПА-52', display_name: null, color: null }],
        current_battery_id: 2,
        reasons: ['Працівник обрав не той виріб', 'Інше…'],
        printers: [],
        fallback_label: null,
    });
}

const rowOf = (time: string) => screen.getByText(time).closest('li') as HTMLElement;

afterEach(() => {
    vi.useRealTimers();
});

beforeEach(() => {
    vi.clearAllMocks();
});

describe('PersonScans', () => {
    it('lists the day’s scans with their times, and the norm per task', async () => {
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue({
            worker: { id: 7, full_name: 'Коваль Марія' },
            events: [
                scanEvent({
                    id: 2,
                    stage: 'welded',
                    pass_no: 2,
                    scanned_at: '2026-09-11T06:30:00Z',
                }),
                scanEvent({
                    id: 1,
                    stage: 'tested_defect',
                    source: 'manual',
                    workplace_code: null,
                }),
            ],
            counts: { assembled: 0, welded: 1, soldered: 0, tested_ok: 0, tested_defect: 0 },
        });
        vi.mocked(productionApi.getNorms).mockResolvedValue({
            date: DAY,
            worker_id: 7,
            source: 'scans',
            tasks: [
                {
                    task: 'welding',
                    percent: null,
                    without_norm: 1,
                    articles: [
                        {
                            battery_id: 3,
                            battery_name: 'ПА-48',
                            count: 1,
                            norm: null,
                            percent: null,
                        },
                    ],
                    over_norm_units: 0,
                    bonus_kopecks: 0,
                },
            ],
            bonus_enabled: false,
            threshold: 100,
        });
        renderScans();

        expect(await screen.findByText('09:30')).toBeInTheDocument();
        expect(screen.getByText('08:12')).toBeInTheDocument();
        expect(screen.getByText(/прохід 2/)).toBeInTheDocument();
        expect(screen.getByText(/вручну/)).toBeInTheDocument();
        expect(screen.getAllByText('0000000125')).toHaveLength(2);
        expect(productionApi.getWorkerScans).toHaveBeenCalledWith(7, DAY);

        // The four counts as tiles, the norm in words where no card has one.
        expect(screen.getByText('ВТК: готово')).toBeInTheDocument();
        await waitFor(() => expect(screen.getByText('норму не задано')).toBeInTheDocument());
        expect(screen.getByText('Зварювання')).toBeInTheDocument();
        // No money on this tab: the bonus belongs to «Оплати».
        expect(screen.queryByText(/грн/)).not.toBeInTheDocument();
    });

    it('times each pack and gives a break a row of its own', async () => {
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue({
            worker: { id: 7, full_name: 'Коваль Марія' },
            // Newest first, as the server sends: an hour away, then three
            // two-minute packs.
            events: [
                scanEvent({
                    id: 4,
                    scanned_at: '2026-09-11T06:40:00Z',
                    interval_seconds: 3600,
                    is_break: true,
                }),
                scanEvent({
                    id: 3,
                    scanned_at: '2026-09-11T05:40:00Z',
                    interval_seconds: 120,
                    is_break: false,
                }),
                scanEvent({
                    id: 2,
                    scanned_at: '2026-09-11T05:38:00Z',
                    interval_seconds: 120,
                    is_break: false,
                }),
                scanEvent({ id: 1, scanned_at: '2026-09-11T05:36:00Z', interval_seconds: null }),
            ],
            counts: { assembled: 0, welded: 4, soldered: 0, tested_ok: 0, tested_defect: 0 },
            tempo: {
                stage: 'welded',
                n: 3,
                median_seconds: 120,
                threshold_seconds: 600,
                active_seconds: 240,
                break_seconds: 3600,
                breaks: 1,
            },
        });
        vi.mocked(productionApi.getNorms).mockResolvedValue({
            date: DAY,
            worker_id: 7,
            source: 'scans',
            tasks: [],
            bonus_enabled: false,
            threshold: 100,
        });
        renderScans();

        expect(await screen.findByText('перерва 1 год')).toBeInTheDocument();
        expect(screen.getAllByText('+2 хв')).toHaveLength(2);
        expect(
            screen.getByText('Темп (зварювання): 2,0 хв/шт, медіана з 3 · перерв: 1, разом 1 год'),
        ).toBeInTheDocument();
        // The break row sits under the scan that ended it: the gap is below it.
        const rows = screen.getAllByRole('listitem').map((li) => li.textContent ?? '');
        const after = rows.findIndex((text) => text.startsWith('09:40'));
        expect(rows[after + 1]).toBe('перерва 1 год');
    });

    it('says a pile once, per pack, and the day’s batch sizes («КЯ-11»)', async () => {
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue({
            worker: { id: 7, full_name: 'Коваль Марія' },
            // Newest first: three packs scanned within seconds after 30 min of
            // work, so each took ten minutes; the pile's first scan says so.
            events: [
                scanEvent({ id: 4, scanned_at: '2026-09-11T06:10:20Z', interval_seconds: 600 }),
                scanEvent({ id: 3, scanned_at: '2026-09-11T06:10:10Z', interval_seconds: 600 }),
                scanEvent({
                    id: 2,
                    scanned_at: '2026-09-11T06:10:00Z',
                    interval_seconds: 600,
                    is_break: false,
                    batch_size: 3,
                }),
                scanEvent({ id: 1, scanned_at: '2026-09-11T05:40:00Z', interval_seconds: null }),
            ],
            counts: { assembled: 0, welded: 4, soldered: 0, tested_ok: 0, tested_defect: 0 },
            tempo: {
                stage: 'welded',
                n: 3,
                median_seconds: 600,
                threshold_seconds: 1800,
                active_seconds: 1800,
                break_seconds: 0,
                breaks: 0,
            },
            batch_sizes: [3],
        });
        vi.mocked(productionApi.getNorms).mockResolvedValue({
            date: DAY,
            worker_id: 7,
            source: 'scans',
            tasks: [],
            bonus_enabled: false,
            threshold: 100,
        });
        renderScans();

        expect(await screen.findByText(/3 шт за 30 хв · 10,0 хв\/шт/)).toBeInTheDocument();
        expect(screen.getAllByText(/шт за/)).toHaveLength(1);
        expect(
            screen.getByText('Темп (зварювання): 10,0 хв/шт, медіана з 3 · пачками по 3'),
        ).toBeInTheDocument();
    });

    it('says the day had no scans instead of drawing five zeros', async () => {
        vi.mocked(productionApi.getWorkerScans).mockResolvedValue({
            worker: { id: 7, full_name: 'Коваль Марія' },
            events: [],
            counts: { assembled: 0, welded: 0, soldered: 0, tested_ok: 0, tested_defect: 0 },
        });
        vi.mocked(productionApi.getNorms).mockResolvedValue({
            date: DAY,
            worker_id: 7,
            source: 'foreman',
            tasks: [],
            bonus_enabled: false,
            threshold: 100,
        });
        renderScans();

        expect(await screen.findByText(/За 11\.09\.2026 сканувань немає/)).toBeInTheDocument();
        expect(screen.queryByText('ВТК: готово')).not.toBeInTheDocument();
        expect(screen.queryByText('0')).not.toBeInTheDocument();
    });

    it('draws no choosing without correct_production', async () => {
        threeScans();
        renderScans(false);

        await screen.findByText('09:40');
        expect(rowOf('09:40')).not.toHaveAttribute('role', 'button');
        expect(screen.queryByRole('button', { name: 'Вибрати кілька' })).not.toBeInTheDocument();
    });

    it('a tap chooses one pack, a second tap elsewhere moves the choice', async () => {
        threeScans();
        renderScans(true);

        await userEvent.click(await screen.findByText('09:40'));
        expect(screen.getByText('Обрано 1')).toBeInTheDocument();
        expect(rowOf('09:40')).toHaveAttribute('aria-pressed', 'true');

        await userEvent.click(screen.getByText('09:30'));
        expect(screen.getByText('Обрано 1')).toBeInTheDocument();
        expect(rowOf('09:40')).toHaveAttribute('aria-pressed', 'false');
        // The same pack's other scan is the same choice.
        expect(rowOf('08:12')).toHaveAttribute('aria-pressed', 'true');
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    });

    it('a press held for half a second turns on the boxes and chooses several', async () => {
        threeScans();
        renderScans(true);
        await screen.findByText('09:40');

        vi.useFakeTimers();
        fireEvent.pointerDown(rowOf('09:40'));
        act(() => {
            vi.advanceTimersByTime(LONG_PRESS_MS);
        });
        fireEvent.pointerUp(rowOf('09:40'));
        // The click that ends the press does not undo it.
        fireEvent.click(rowOf('09:40'));
        vi.useRealTimers();

        expect(screen.getAllByRole('checkbox')).toHaveLength(3);
        expect(screen.getByText('Обрано 1')).toBeInTheDocument();

        fireEvent.click(rowOf('09:30'));
        expect(screen.getByText('Обрано 2')).toBeInTheDocument();
        expect(screen.getByRole('checkbox', { name: 'Обрати 0000000126' })).toBeChecked();
    });

    it('a short press is only a tap', async () => {
        threeScans();
        renderScans(true);
        await screen.findByText('09:40');

        vi.useFakeTimers();
        fireEvent.pointerDown(rowOf('09:40'));
        act(() => {
            vi.advanceTimersByTime(LONG_PRESS_MS - 100);
        });
        fireEvent.pointerUp(rowOf('09:40'));
        fireEvent.click(rowOf('09:40'));
        act(() => {
            vi.advanceTimersByTime(LONG_PRESS_MS);
        });
        vi.useRealTimers();

        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        expect(screen.getByText('Обрано 1')).toBeInTheDocument();
    });

    it('«Вибрати кілька» chooses by boxes, and the bar opens «Змінити виріб» for each pack once', async () => {
        threeScans();
        renderScans(true);
        await screen.findByText('09:40');

        await userEvent.click(screen.getByRole('button', { name: 'Вибрати кілька' }));
        expect(screen.getAllByRole('checkbox')).toHaveLength(3);
        await userEvent.click(rowOf('09:40'));
        await userEvent.click(rowOf('09:30'));
        await userEvent.click(rowOf('08:12'));
        // «0000000125» was chosen and then un-chosen by its second row.
        expect(screen.getByText('Обрано 1')).toBeInTheDocument();
        await userEvent.click(rowOf('08:12'));
        expect(screen.getByText('Обрано 2')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Змінити виріб…' }));

        expect(await screen.findByRole('dialog')).toHaveTextContent('Змінити виріб: 2 шт');
        expect(screen.getByRole('list', { name: 'Обрані вироби' }).children).toHaveLength(2);
    });

    it('«Зняти вибір» empties the choice and puts the boxes away', async () => {
        threeScans();
        renderScans(true);
        await screen.findByText('09:40');
        await userEvent.click(screen.getByRole('button', { name: 'Вибрати кілька' }));
        await userEvent.click(rowOf('09:40'));

        await userEvent.click(screen.getByRole('button', { name: 'Зняти вибір' }));

        expect(screen.queryByText(/Обрано/)).not.toBeInTheDocument();
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    });
});
