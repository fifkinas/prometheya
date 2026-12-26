import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyTable } from '@/api/authService';
import { ApiError } from '@/api/client';
import type { StationView } from '@/api/production.api';

import { StationCabinet, TABLET_IDLE_SECONDS } from './StationCabinet';
import { makeQueryClient, makeStationView } from './stationFixtures';

vi.mock('@/api/authService', () => ({ authApi: { getMyTable: vi.fn() } }));
// The phone's own tab has its own tests; here it only has to be mounted or not.
vi.mock('@/MobileAuth/components/TableTab', () => ({
    TableTab: ({
        table,
        seatId,
        onReleased,
    }: {
        table: MyTable;
        seatId?: number;
        onReleased: () => void;
    }) => (
        <div data-testid="table-tab" data-seat={seatId}>
            {table.binding?.workplace.code}
            <button type="button" onClick={onReleased}>
                Звільнити (заглушка)
            </button>
        </div>
    ),
}));

const getMyTable = vi.mocked(authApi.getMyTable);

const SEATED: StationView = makeStationView(
    {},
    {
        binding: {
            seat_id: 1051,
            worker_id: 51,
            full_name: 'Коваленко Олег',
            post_label: 'Зварник',
            photo_version: null,
            bound_at: '2026-10-02T05:12:00Z',
        },
    },
);

function myTableAt(code: string): MyTable {
    return {
        binding: {
            workplace: {
                id: 3,
                code,
                station_kind: 'welding',
                label_uk: 'Зварювання 1',
                is_active: true,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
            },
            allowed_posts_labels: [],
            bound_at: '2026-10-02T05:12:00Z',
            moved_from: null,
        },
        printer: null,
        current_battery: null,
        orders_only: false,
    };
}

function renderCabinet(onClose = vi.fn(), onAskPin = vi.fn()) {
    render(
        <QueryClientProvider client={makeQueryClient()}>
            <StationCabinet code="weld_1" view={SEATED} onClose={onClose} onAskPin={onAskPin} />
        </QueryClientProvider>,
    );
    return { onClose, onAskPin };
}

// Braced: a hook that returns a function has it run as the test's teardown,
// and `mockReset` returns the mock itself.
beforeEach(() => {
    getMyTable.mockReset();
});

describe('StationCabinet — the seat opens the reads, the PIN opens the writes', () => {
    it('shows the read half and asks for the PIN when this screen holds no session', async () => {
        const user = userEvent.setup();
        getMyTable.mockImplementation(() =>
            Promise.reject(new ApiError(401, { detail: 'Не авторизовано' })),
        );
        const { onAskPin } = renderCabinet();

        expect(await screen.findByRole('button', { name: 'Ввести PIN' })).toBeInTheDocument();
        expect(screen.getByText('Коваленко Олег')).toBeInTheDocument();
        expect(screen.getByText('Зварено на цьому столі сьогодні: 13')).toBeInTheDocument();
        expect(screen.queryByTestId('table-tab')).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Ввести PIN' }));
        expect(onAskPin).toHaveBeenCalledOnce();
    });

    it('mounts the table controls when this screen holds the seated session for this table', async () => {
        getMyTable.mockResolvedValue(myTableAt('weld_1'));
        renderCabinet();

        const tab = await screen.findByTestId('table-tab');
        expect(tab).toHaveTextContent('weld_1');
        // Today's scans are cached under this sitting: no logout runs between
        // two people at one table.
        expect(tab).toHaveAttribute('data-seat', '1051');
        expect(screen.queryByRole('button', { name: 'Ввести PIN' })).not.toBeInTheDocument();
    });

    it('never shows one masked person’s cabinet to the next («Ж-15c»)', async () => {
        getMyTable.mockResolvedValueOnce(myTableAt('weld_1'));
        const client = makeQueryClient();
        const cabinet = (seatId: number) => (
            <QueryClientProvider client={client}>
                <StationCabinet
                    code="weld_1"
                    view={{
                        ...SEATED,
                        binding: {
                            seat_id: seatId,
                            worker_id: null,
                            full_name: 'приховано',
                            post_label: null,
                            photo_version: null,
                            bound_at: '2026-10-02T05:12:00Z',
                        },
                    }}
                    onClose={vi.fn()}
                    onAskPin={vi.fn()}
                />
            </QueryClientProvider>
        );
        const { rerender } = render(cabinet(1052));
        expect(await screen.findByTestId('table-tab')).toHaveAttribute('data-seat', '1052');

        // The next one's read has not come yet: nothing of the first is drawn.
        getMyTable.mockImplementation(() => new Promise<MyTable>(() => {}));
        rerender(cabinet(1053));
        expect(screen.queryByTestId('table-tab')).not.toBeInTheDocument();
        expect(screen.getByText('Перевіряємо вхід на цьому столі…')).toBeInTheDocument();
    });

    it('keeps the read half when the session on this screen holds another table', async () => {
        getMyTable.mockResolvedValue(myTableAt('weld_2'));
        renderCabinet();

        expect(await screen.findByRole('button', { name: 'Ввести PIN' })).toBeInTheDocument();
        expect(screen.queryByTestId('table-tab')).not.toBeInTheDocument();
    });

    it('closes the panel when the table is released from it', async () => {
        const user = userEvent.setup();
        getMyTable.mockResolvedValue(myTableAt('weld_1'));
        const { onClose } = renderCabinet();

        await user.click(await screen.findByRole('button', { name: 'Звільнити (заглушка)' }));
        expect(onClose).toHaveBeenCalledOnce();
    });

    it('names a failed check instead of asking for a PIN that would not help', async () => {
        getMyTable.mockImplementation(() => Promise.reject(new ApiError(502, null)));
        renderCabinet();

        expect(
            await screen.findByText(
                'Не вдалося перевірити вхід: Сервер тимчасово не відповідає. Спробуйте ще раз.',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Перевірити ще раз' })).toBeInTheDocument();
    });
});

describe('StationCabinet — the idle close', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('closes after three minutes without a touch, and a touch starts the count again', () => {
        getMyTable.mockImplementation(() => new Promise<MyTable>(() => {}));
        const { onClose } = renderCabinet();
        const idleMs = TABLET_IDLE_SECONDS * 1000;

        act(() => {
            vi.advanceTimersByTime(idleMs - 10_000);
        });
        fireEvent.pointerDown(document.body);
        act(() => {
            vi.advanceTimersByTime(idleMs - 10_000);
        });
        expect(onClose).not.toHaveBeenCalled();

        act(() => {
            vi.advanceTimersByTime(10_001);
        });
        expect(onClose).toHaveBeenCalledOnce();
    });

    it('is not kept open by a scanner burst, which is keys and not a touch', () => {
        getMyTable.mockImplementation(() => new Promise<MyTable>(() => {}));
        const { onClose } = renderCabinet();

        act(() => {
            vi.advanceTimersByTime(TABLET_IDLE_SECONDS * 1000 - 1_000);
        });
        for (const key of '0000000018') fireEvent.keyDown(document, { key });
        fireEvent.keyDown(document, { key: 'Enter' });
        act(() => {
            vi.advanceTimersByTime(1_001);
        });
        expect(onClose).toHaveBeenCalledOnce();
    });
});
