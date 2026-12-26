import { onlineManager, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError, NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import {
    productionApi,
    TablePrinterSchema,
    type BoundWorker,
    type StationView,
} from '@/api/production.api';

import * as idb from 'idb-keyval';

import {
    askPersistentStorage,
    deliver,
    loadOutbox,
    OUTBOX_KEY,
    OUTBOX_WARN_AT,
    resetOutboxForTests,
} from './scanOutbox';
import { breakText, lastPrintText, minutesText } from './stationDayText';
import StationHeader from './StationHeader';
import { playScanSound } from './scanSound';
import { makeQueryClient, makeStationView } from './stationFixtures';

// The tone itself is scanSound's own test's business; here it is counted.
vi.mock('./scanSound', () => ({ playScanSound: vi.fn() }));

// «СК-20»: jsdom has no IndexedDB; the outbox keeps its rows in a map here.
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

// The beat is useStationBeat's own test's business; here it never leaves.
vi.mock('./useStationBeat', () => ({ useStationBeat: () => {}, stationBeatKind: () => 'pc' }));
vi.mock('@/api/authService', () => ({
    authApi: { stationLogin: vi.fn(), stationBadge: vi.fn(), getMyTable: vi.fn() },
}));

function renderHeader(view: StationView) {
    const client = makeQueryClient();
    const utils = render(
        <QueryClientProvider client={client}>
            <StationHeader
                code="weld_1"
                view={view}
                isLive={false}
                isError={false}
                updatedAt={undefined}
            />
        </QueryClientProvider>,
    );
    const rerenderWith = (next: StationView) =>
        utils.rerender(
            <QueryClientProvider client={client}>
                <StationHeader
                    code="weld_1"
                    view={next}
                    isLive={false}
                    isError={false}
                    updatedAt={undefined}
                />
            </QueryClientProvider>,
        );
    return { ...utils, rerenderWith };
}

function seatedView(worker_id: number, full_name: string): StationView {
    return makeStationView(
        {},
        {
            binding: {
                seat_id: 1000 + worker_id,
                worker_id,
                full_name,
                post_label: 'Зварник',
                photo_version: null,
                bound_at: '2026-10-02T05:12:00Z',
            },
        },
    );
}

const BADGE = '4821930475610293847561029';
const OTHER_BADGE = '7305518264093177420586391';

async function scan(text: string): Promise<void> {
    for (const character of text) fireEvent.keyDown(document, { key: character });
    await act(async () => {
        fireEvent.keyDown(document, { key: 'Enter' });
        await Promise.resolve();
    });
}

function boundAnswer(worker_id: number, full_name: string) {
    const seated = seatedView(worker_id, full_name);
    return {
        result: 'bound' as const,
        binding: seated.binding,
        workplace: seated.workplace,
        occupant: null,
        moved_from: null,
    };
}

/** «З-5b»: the way in for a person whose phone is in a locker. */
describe('StationHeader «Увійти паролем»', () => {
    it('opens the PIN login for a free table', async () => {
        const user = userEvent.setup();
        renderHeader(makeStationView());

        expect(screen.queryByLabelText('Пароль для столу')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Увійти паролем' }));

        expect(await screen.findByLabelText('Табельний номер')).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для столу')).toBeInTheDocument();
        expect(screen.getByText('Стіл «Зварювання 1»')).toBeInTheDocument();
    });

    it('is offered while somebody holds the table too, beside the login code', async () => {
        const user = userEvent.setup();
        renderHeader(
            makeStationView(
                {},
                {
                    binding: {
                        seat_id: 1051,
                        worker_id: 51,
                        full_name: 'Коваленко Олег',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-09-11T05:12:00Z',
                    },
                },
            ),
        );

        // «Р-27»: the person is the right column's; the header names the
        // cells on the table, and says so when the card has no maker.
        expect(screen.queryByText('Коваленко Олег')).toBeNull();
        expect(screen.getByText('Виробник не вказано')).toBeInTheDocument();
        // «СК-17»: at an occupied table the header line has no room for it,
        // so it waits in the «QR входу» window, the other way in.
        expect(screen.queryByRole('button', { name: 'Увійти паролем' })).toBeNull();
        await user.click(screen.getByRole('button', { name: 'QR входу' }));
        await user.click(
            within(screen.getByRole('dialog')).getByRole('button', { name: 'Увійти паролем' }),
        );

        expect(await screen.findByLabelText('Табельний номер')).toBeInTheDocument();
    });

    it('says in the «QR входу» window where the table password is set («СК-55», E10)', async () => {
        const user = userEvent.setup();
        renderHeader(
            makeStationView(
                {},
                {
                    binding: {
                        seat_id: 1051,
                        worker_id: 51,
                        full_name: 'Коваленко Олег',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-09-11T05:12:00Z',
                    },
                },
            ),
        );

        await user.click(screen.getByRole('button', { name: 'QR входу' }));

        expect(
            within(screen.getByRole('dialog')).getByText(
                'Пароль для столу задають у «Мій профіль» на телефоні або у відділі кадрів.',
            ),
        ).toBeInTheDocument();
    });

    it('offers no «QR входу» while the work area is the code itself', () => {
        const client = makeQueryClient();
        render(
            <QueryClientProvider client={client}>
                <StationHeader
                    code="weld_1"
                    view={makeStationView()}
                    isLive={false}
                    isError={false}
                    updatedAt={undefined}
                    qrTileShown
                />
            </QueryClientProvider>,
        );

        expect(screen.queryByRole('button', { name: 'QR входу' })).toBeNull();
        expect(screen.getByRole('button', { name: 'Увійти паролем' })).toBeInTheDocument();
    });
});

/** «Т-2a»: the seated person's cabinet on the table's own screen. */
describe('StationHeader «Мій кабінет»', () => {
    it('is not offered at a free table', () => {
        renderHeader(makeStationView());

        expect(screen.queryByRole('button', { name: 'Мій кабінет' })).not.toBeInTheDocument();
    });

    it('opens the panel for the seated person and closes it on a seat change', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockImplementation(() =>
            Promise.reject(new ApiError(401, null)),
        );
        const { rerenderWith } = renderHeader(seatedView(51, 'Коваленко Олег'));

        await user.click(screen.getByRole('button', { name: 'Мій кабінет' }));
        const panel = screen.getByRole('complementary', { name: 'Мій кабінет' });
        expect(panel).toHaveTextContent('Коваленко Олег');
        expect(await screen.findByRole('button', { name: 'Ввести PIN' })).toBeInTheDocument();

        // Somebody else sat down: the previous person's cabinet must not stay open.
        rerenderWith(seatedView(52, 'Шевченко Ірина'));
        expect(
            screen.queryByRole('complementary', { name: 'Мій кабінет' }),
        ).not.toBeInTheDocument();
    });

    it('asks for the table PIN from the read half', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockImplementation(() =>
            Promise.reject(new ApiError(401, null)),
        );
        renderHeader(seatedView(51, 'Коваленко Олег'));

        await user.click(screen.getByRole('button', { name: 'Мій кабінет' }));
        await user.click(await screen.findByRole('button', { name: 'Ввести PIN' }));

        expect(await screen.findByLabelText('Пароль для столу')).toBeInTheDocument();
    });
});

describe('StationHeader strip («Р-27»)', () => {
    const BATCH = {
        printed: 20,
        scanned: 17,
        refused: 1,
        waiting: 2,
        printed_at: '11:52',
        labels: [
            { serial: '0000002901', state: 'scanned' as const },
            { serial: '0000002893', state: 'refused' as const },
            { serial: '0000002912', state: 'waiting' as const },
        ],
    };

    it('says the break in its three states', () => {
        expect(
            breakText({
                name: 'Обід',
                starts: '12:00',
                ends: '12:30',
                minutes_left: 42,
                now: false,
            }),
        ).toBe('До перерви 42 хв');
        expect(
            breakText({
                name: 'Перерва',
                starts: '10:15',
                ends: '10:25',
                minutes_left: 0,
                now: true,
            }),
        ).toBe('Перерва до 10:25 · сканування працює');
        expect(breakText(null)).toBe('Перерв сьогодні більше немає');
        expect(minutesText(60)).toBe('1 год');
        expect(minutesText(65)).toBe('1 год 5 хв');
    });

    it('names the last print by its first and last numbers', () => {
        expect(lastPrintText(BATCH)).toBe('Останній друк 11:52 - № 2893-2912, 20 етикеток');
    });

    it('draws the last print and the break, and no time estimate, at a seated table', () => {
        const seated = seatedView(5, 'Коваль Марія');
        const { rerenderWith } = renderHeader({
            ...seated,
            cells_from: 'EVE',
            batch: BATCH,
            next_break: {
                name: 'Обід',
                starts: '12:00',
                ends: '12:30',
                minutes_left: 42,
                now: false,
            },
        });

        expect(
            screen.getByText('Останній друк 11:52 - № 2893-2912, 20 етикеток'),
        ).toBeInTheDocument();
        expect(screen.getByTestId('station-break')).toHaveTextContent('До перерви 42 хв');
        expect(screen.getByText('EVE')).toBeInTheDocument();
        // The time estimate «До норми ≈ …» left the strip: the remainder is
        // the person column's, in pieces.
        expect(screen.queryByText(/До норми/)).toBeNull();

        rerenderWith(makeStationView());
        expect(screen.queryByText(/Останній друк/)).toBeNull();
        expect(screen.getByTestId('station-break')).toHaveTextContent(
            'Перерв сьогодні більше немає',
        );
    });
});

/** «Т-1»: a badge on the table's own scanner. */
describe('StationHeader badge', () => {
    it('says a free table is free', () => {
        // What to scan is the work area's own sentence since «СК-17»; the
        // header line says the fact, in one line.
        renderHeader(makeStationView());

        expect(within(screen.getByRole('banner')).getByText('Стіл вільний')).toBeInTheDocument();
    });

    it('seats the person and opens their cabinet', async () => {
        vi.mocked(authApi.getMyTable).mockImplementation(() =>
            Promise.reject(new ApiError(401, null)),
        );
        vi.mocked(authApi.stationBadge).mockResolvedValue(boundAnswer(51, 'Коваленко Олег'));
        vi.mocked(playScanSound).mockClear();
        const { rerenderWith } = renderHeader(makeStationView());

        await scan(BADGE);

        expect(authApi.stationBadge).toHaveBeenCalledWith({
            code: BADGE,
            workplace_code: 'weld_1',
        });
        // «СК-1»: the seat is heard, as an accepted scan is.
        expect(vi.mocked(playScanSound).mock.calls).toEqual([['accepted']]);
        // The station query is what draws the seat; the cabinet is keyed by it.
        rerenderWith(seatedView(51, 'Коваленко Олег'));
        expect(await screen.findByRole('complementary', { name: 'Мій кабінет' })).toHaveTextContent(
            'Коваленко Олег',
        );
    });

    it('names whoever holds the table before taking it, then sends their sitting', async () => {
        const user = userEvent.setup();
        const holder = seatedView(52, 'Шевченко Ірина').binding;
        vi.mocked(authApi.stationBadge)
            .mockResolvedValueOnce({
                ...boundAnswer(52, 'Шевченко Ірина'),
                result: 'occupied',
                binding: null,
                occupant: holder,
            })
            .mockResolvedValueOnce(boundAnswer(51, 'Коваленко Олег'));
        vi.mocked(playScanSound).mockClear();
        renderHeader(seatedView(52, 'Шевченко Ірина'));

        await scan(BADGE);

        expect(await screen.findByText('Стіл «Зварювання 1» зайнятий')).toBeInTheDocument();
        // The occupied answer is a question, not a verdict: no tone yet.
        expect(playScanSound).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Пересісти сюди' }));

        expect(authApi.stationBadge).toHaveBeenLastCalledWith({
            code: BADGE,
            workplace_code: 'weld_1',
            displace: true,
            expected_seat_id: 1052,
        });
    });

    it('takes a table over from a masked person, and opens a masked person’s cabinet («Ж-15c»)', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyTable).mockImplementation(() =>
            Promise.reject(new ApiError(401, null)),
        );
        const masked = (seatId: number): BoundWorker => ({
            seat_id: seatId,
            worker_id: null,
            full_name: 'приховано',
            post_label: null,
            photo_version: null,
            bound_at: '2026-10-02T05:12:00Z',
        });
        vi.mocked(authApi.stationBadge)
            .mockResolvedValueOnce({
                ...boundAnswer(52, 'приховано'),
                result: 'occupied',
                binding: null,
                occupant: masked(2001),
            })
            .mockResolvedValueOnce({ ...boundAnswer(51, 'приховано'), binding: masked(2002) });
        const { rerenderWith } = renderHeader(makeStationView({}, { binding: masked(2001) }));

        await scan(BADGE);
        await user.click(await screen.findByRole('button', { name: 'Пересісти сюди' }));

        expect(authApi.stationBadge).toHaveBeenLastCalledWith({
            code: BADGE,
            workplace_code: 'weld_1',
            displace: true,
            expected_seat_id: 2001,
        });
        rerenderWith(makeStationView({}, { binding: masked(2002) }));
        expect(await screen.findByRole('complementary', { name: 'Мій кабінет' })).toHaveTextContent(
            'приховано',
        );
    });

    it('shows the server’s sentence for a badge that does not work', async () => {
        vi.mocked(authApi.stationBadge).mockRejectedValue(
            new ApiError(403, { detail: 'Бейдж не діє. Зверніться до бригадира.' }),
        );
        vi.mocked(playScanSound).mockClear();
        renderHeader(makeStationView());

        await scan(BADGE);

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Бейдж не діє. Зверніться до бригадира.',
        );
        expect(vi.mocked(playScanSound).mock.calls).toEqual([['refused']]);
    });

    it('a badge scanned offline is refused now, and nobody is seated on reconnect', async () => {
        vi.mocked(authApi.stationBadge)
            .mockReset()
            .mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        vi.mocked(playScanSound).mockClear();
        onlineManager.setOnline(false);
        try {
            renderHeader(makeStationView());

            await scan(BADGE);

            expect(await screen.findByRole('alert')).toHaveTextContent(NOT_SENT_OFFLINE);
            expect(vi.mocked(playScanSound).mock.calls).toEqual([['refused']]);
            expect(authApi.stationBadge).toHaveBeenCalledTimes(1);

            // The link is back: the refused badge stays refused, and the next
            // person's is read (a paused seat used to swallow it).
            await act(async () => {
                onlineManager.setOnline(true);
                await Promise.resolve();
            });
            expect(authApi.stationBadge).toHaveBeenCalledTimes(1);
            await scan(OTHER_BADGE);
            expect(authApi.stationBadge).toHaveBeenLastCalledWith({
                code: OTHER_BADGE,
                workplace_code: 'weld_1',
            });
        } finally {
            onlineManager.setOnline(true);
        }
    });

    it('leaves a unit serial and a table sticker alone', async () => {
        vi.mocked(authApi.stationBadge).mockClear();
        renderHeader(makeStationView());

        await scan('0000000018');

        expect(authApi.stationBadge).not.toHaveBeenCalled();
    });
});

/** «И-6d»: today's plan on the wall, and the reserved table's refusal. */
describe('StationHeader and the day plan', () => {
    const PLAN = {
        people: [{ worker_id: 9, full_name: 'Іваненко Іван', photo_version: 3 }],
        posts: [],
        note: 'До обіду',
        frame_label: 'Пайка',
        reserved: true,
    };

    it('names whom the plan puts at a free table, with initials and the note', () => {
        const { container } = renderHeader(makeStationView({}, { plan: PLAN }));

        // «СК-17»: one line in the strip row, the note after the names; the
        // frame's name is the hall plan's business, not the table's.
        expect(
            screen.getByText('Сьогодні за цим столом: Іваненко Іван. До обіду'),
        ).toBeInTheDocument();
        expect(screen.queryByText('На плані: Пайка')).toBeNull();
        // A station holds only the kiosk cookie: no photo request.
        expect(container.querySelector('img')).toBeNull();
    });

    it('names the posts a table is for today', () => {
        renderHeader(
            makeStationView(
                {},
                {
                    plan: {
                        ...PLAN,
                        people: [],
                        note: null,
                        frame_label: null,
                        posts: ['Зварник'],
                    },
                },
            ),
        );

        expect(screen.getByText('Сьогодні цей стіл - для: Зварник')).toBeInTheDocument();
    });

    it('draws no plan line while somebody sits there', () => {
        renderHeader({ ...seatedView(51, 'Ткач Марія'), plan: PLAN });

        expect(screen.queryByText(/Сьогодні за цим столом/)).not.toBeInTheDocument();
    });

    it('shows the reserved table’s refusal and offers no «Пересісти сюди»', async () => {
        const sentence =
            'За столом «Зварювання 1» зараз працює Іваненко Іван (з 08:12). ' +
            'Пересадити може керівник зміни - з панелі або з плану на день';
        vi.mocked(authApi.stationBadge).mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'table_reserved_occupied' }),
        );
        renderHeader({ ...seatedView(9, 'Іваненко Іван'), plan: PLAN });

        await scan(BADGE);

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(screen.queryByRole('button', { name: 'Пересісти сюди' })).not.toBeInTheDocument();
    });
});

/** «КЯ-7»: the holder frees the table with their own badge, in two steps. */
describe('StationHeader «Звільнити стіл» by badge', () => {
    const HELD = 'Ви вже за цим столом. Щоб звільнити стіл - скануйте бейдж ще раз протягом 15 с.';
    const ASK = 'Відскануйте свій бейдж, щоб звільнити стіл';
    const WITHOUT = 'Без бейджа: «Звільнити стіл» на телефоні або в панелі';

    // The module mock outlives restoreAllMocks: the calls of the cases above
    // would otherwise be counted here.
    beforeEach(() => {
        vi.mocked(authApi.stationBadge).mockReset();
    });

    function heldAnswer() {
        return {
            ...boundAnswer(51, 'Коваленко Олег'),
            result: 'held' as const,
            release_hint: true,
            message: HELD,
        };
    }

    function releasedAnswer() {
        return {
            ...boundAnswer(51, 'Коваленко Олег'),
            result: 'released' as const,
            binding: null,
            message: 'Стіл «Зварювання 1» звільнено.',
        };
    }

    it('the holder’s badge opens the window and not the cabinet', async () => {
        vi.mocked(authApi.stationBadge).mockResolvedValue(heldAnswer());
        renderHeader(seatedView(51, 'Коваленко Олег'));

        await scan(BADGE);

        expect(await screen.findByText(HELD)).toBeInTheDocument();
        expect(screen.getByText(WITHOUT)).toBeInTheDocument();
        expect(screen.queryByRole('complementary', { name: 'Мій кабінет' })).toBeNull();
    });

    it('a second scan 2–15 s later frees the table; the free line shows', async () => {
        const clock = vi.spyOn(Date, 'now').mockReturnValue(1_000_000);
        vi.mocked(authApi.stationBadge)
            .mockResolvedValueOnce(heldAnswer())
            .mockResolvedValueOnce(releasedAnswer());
        const { rerenderWith } = renderHeader(seatedView(51, 'Коваленко Олег'));

        await scan(BADGE);
        await screen.findByText(HELD);
        clock.mockReturnValue(1_003_000);
        await scan(BADGE);

        expect(vi.mocked(authApi.stationBadge).mock.calls.map(([payload]) => payload)).toEqual([
            { code: BADGE, workplace_code: 'weld_1' },
            { code: BADGE, workplace_code: 'weld_1', release: true },
        ]);
        rerenderWith(makeStationView());
        expect(await screen.findByText('Стіл вільний')).toBeInTheDocument();
        expect(screen.queryByText(HELD)).toBeNull();
    });

    it('a second scan under 2 s is the same badge still there and is ignored', async () => {
        const clock = vi.spyOn(Date, 'now').mockReturnValue(2_000_000);
        vi.mocked(authApi.stationBadge).mockResolvedValue(heldAnswer());
        renderHeader(seatedView(51, 'Коваленко Олег'));

        await scan(BADGE);
        await screen.findByText(HELD);
        clock.mockReturnValue(2_001_500);
        await scan(BADGE);

        expect(authApi.stationBadge).toHaveBeenCalledTimes(1);
        expect(screen.getByText(HELD)).toBeInTheDocument();
    });

    it('after 15 s a scan is an ordinary one again', async () => {
        const clock = vi.spyOn(Date, 'now').mockReturnValue(3_000_000);
        vi.mocked(authApi.stationBadge).mockResolvedValue(heldAnswer());
        renderHeader(seatedView(51, 'Коваленко Олег'));

        await scan(BADGE);
        await screen.findByText(HELD);
        clock.mockReturnValue(3_016_000);
        await scan(BADGE);

        expect(vi.mocked(authApi.stationBadge).mock.calls[1]?.[0]).toEqual({
            code: BADGE,
            workplace_code: 'weld_1',
        });
    });

    it('the wall button asks for the badge, and the next scan frees at once', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.stationBadge).mockResolvedValue(releasedAnswer());
        renderHeader(seatedView(51, 'Коваленко Олег'));

        await user.click(screen.getByRole('button', { name: 'Звільнити стіл' }));
        expect(screen.getByText(ASK)).toBeInTheDocument();
        expect(screen.getByText(WITHOUT)).toBeInTheDocument();
        await scan(BADGE);

        expect(authApi.stationBadge).toHaveBeenCalledWith({
            code: BADGE,
            workplace_code: 'weld_1',
            release: true,
        });
    });

    it('is not offered at a free table', () => {
        renderHeader(makeStationView());

        expect(screen.queryByRole('button', { name: 'Звільнити стіл' })).toBeNull();
    });

    it('the window closes by itself after 15 s, saying nothing', () => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        try {
            renderHeader(seatedView(51, 'Коваленко Олег'));

            fireEvent.click(screen.getByRole('button', { name: 'Звільнити стіл' }));
            expect(screen.getByText(ASK)).toBeInTheDocument();
            act(() => {
                vi.advanceTimersByTime(15_000);
            });

            expect(screen.queryByText(ASK)).toBeNull();
            expect(screen.queryByRole('alert')).toBeNull();
            expect(authApi.stationBadge).not.toHaveBeenCalled();
        } finally {
            vi.useRealTimers();
        }
    });
});

describe('StationHeader — the outbox («СК-20»)', () => {
    afterEach(() => resetOutboxForTests());

    it('says how many scans wait on the device and since when the server is silent', async () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date('2026-10-31T11:02:30Z'));
        try {
            vi.spyOn(productionApi, 'scan').mockRejectedValue(
                new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
            );
            renderHeader(makeStationView());
            expect(screen.queryByText(/Черга:/)).not.toBeInTheDocument();

            await act(async () => {
                await deliver({
                    kind: 'scan',
                    serial: '0000000017',
                    workplace_code: 'weld_1',
                    source: 'station',
                });
                await deliver({
                    kind: 'scan',
                    serial: '0000000025',
                    workplace_code: 'weld_1',
                    source: 'station',
                });
            });

            expect(screen.getByText('Черга: 2')).toBeInTheDocument();
            // 11:02 UTC is 13:02 in Kyiv.
            expect(screen.getByText('Сервер недоступний з 13:02')).toBeInTheDocument();
        } finally {
            vi.useRealTimers();
        }
    });
});

describe('StationHeader and a long queue («СК-56», P-236a)', () => {
    const store = (idb as unknown as { _store: Map<string, unknown> })._store;
    const held = (n: number) =>
        Array.from({ length: n }, (_, i) => ({
            client_id: `id-${i}`,
            serial: String(i).padStart(10, '0'),
            workplace_code: 'weld_1',
            kind: 'scan',
            source: 'station',
            scanned_at: '2026-12-18T10:00:00.000Z',
            enqueued_at: '2026-12-18T10:00:01.000Z',
            attempts: 1,
            next_try_at: 0,
            last_error: null,
        }));

    afterEach(async () => {
        Reflect.deleteProperty(navigator, 'storage');
        await resetOutboxForTests();
    });

    it('says nothing on the strip below 500 held scans', async () => {
        store.set(OUTBOX_KEY, held(OUTBOX_WARN_AT - 1));
        await act(async () => {
            await loadOutbox();
        });
        renderHeader(makeStationView());

        expect(screen.getByText(`Черга: ${OUTBOX_WARN_AT - 1}`)).toBeInTheDocument();
        expect(screen.queryByTestId('outbox-warn')).not.toBeInTheDocument();
    });

    it('stands a line with words and a mark from 500, worded by the server being silent (D1)', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(
            new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
        );
        store.set(OUTBOX_KEY, held(OUTBOX_WARN_AT - 1));
        await act(async () => {
            await loadOutbox();
        });
        renderHeader(makeStationView());

        await act(async () => {
            await deliver({
                kind: 'scan',
                serial: '9999999999',
                workplace_code: 'weld_1',
                source: 'station',
            });
        });

        const line = screen.getByTestId('outbox-warn');
        expect(line).toHaveTextContent(
            'Сервер не відповідає: у черзі 500 сканів. Працюйте далі і покличте бригадира',
        );
        // The mark beside the words: never the colour alone.
        expect(line.querySelector('svg')).not.toBeNull();
    });

    it("names the browser's answer on keeping its storage on the service line (D3)", async () => {
        Object.defineProperty(navigator, 'storage', {
            value: {
                persist: () => Promise.resolve(false),
                persisted: () => Promise.resolve(false),
            },
            configurable: true,
        });
        renderHeader(makeStationView());
        expect(screen.queryByTestId('station-service')).not.toBeInTheDocument();

        await act(async () => {
            await askPersistentStorage();
        });

        expect(screen.getByTestId('station-service')).toHaveTextContent(
            'weld_1 · сховище: звичайне',
        );
    });
});

// «ПГ-1»: the longest sentence the server writes — a revoked PC with a long name.
const LONGEST =
    'Принтер столу «Місце Збирання 1_1» не друкує: ПК столу «Збирання 1_1 біля вікна» прибрано з системи 21.11. Покличте адміністратора: Панель → Пристрої → ПК «Збирання 1_1 біля вікна» → «Зареєструвати знову».';

describe('the printer strip («ПГ-1»)', () => {
    const notReady = {
        label_uk: 'Принтер столу «Місце Збирання 1_1»',
        own: true,
        state: 'agent_offline' as const,
        detail: LONGEST,
        short: 'Принтер: ПК прибрано з системи',
        last_seen_at: null,
    };
    const assembly = (printer: StationView['printer']) =>
        makeStationView(
            { code: 'asm_1', station_kind: 'assembly', label_uk: 'Місце Збирання 1_1' },
            { printer },
        );

    it('draws the short form whole, with no ellipsis over it', () => {
        renderHeader(assembly(notReady));

        const strip = screen.getByTestId('printer-strip');
        expect(strip).toHaveTextContent(/^Принтер: ПК прибрано з системи$/);
        expect(strip.className).not.toMatch(/truncate|line-clamp|text-ellipsis/);
    });

    it('carries the folded line for a short screen, and marks the strip («Р-27t»)', () => {
        const folded = 'ПК столу прибрано з системи 21.11 - покличте адміністратора';
        renderHeader(assembly({ ...notReady, folded }));

        const strip = screen.getByTestId('printer-strip');
        // The notice in the body leaves only while this mark is on the screen.
        expect(strip).toHaveAttribute('data-printer-folded');
        expect(within(strip).getByText(notReady.short)).toHaveClass('st-short:hidden');
        expect(within(strip).getByText(folded)).toHaveClass('hidden', 'st-short:inline');
        expect(strip.className).not.toMatch(/truncate|line-clamp|text-ellipsis/);
    });

    it('draws the old line for a server that sends no short form', () => {
        const stale: Record<string, unknown> = { ...notReady };
        delete stale.short;
        const parsed = TablePrinterSchema.parse(stale);

        renderHeader(assembly(parsed));

        expect(parsed.short).toBeUndefined();
        expect(screen.getByTestId('printer-strip')).toHaveTextContent(LONGEST);
    });
});
