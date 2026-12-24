import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError, NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import { productionApi, type StationView } from '@/api/production.api';
import type { ChannelListener } from '@/hooks/useStationChannel';
import StationApp from './StationApp';
import { makeQueryClient, makeStationView } from './stationFixtures';
import { STATION_CODE_KEY, STATION_MOVED_OFF_KEY } from './stationHoming';

// The socket is useStationChannel's own test's business; here it never opens.
// The passenger it is handed — the login code («СК-9a») — is kept, so a case
// can play the server's side of it.
const channel = vi.hoisted(() => ({
    listener: undefined as ChannelListener | undefined,
    sent: [] as Record<string, unknown>[],
}));
vi.mock('@/hooks/useStationChannel', () => ({
    useStationChannel: (
        _topic: string,
        _keys: unknown,
        _on: boolean,
        listener?: ChannelListener,
    ) => {
        channel.listener = listener;
        return false;
    },
}));

/** The socket opens and the server answers with a code. */
function serverDrawsCode(sessionId: string) {
    act(() => channel.listener?.onOpen?.((payload) => channel.sent.push(payload)));
    act(() =>
        channel.listener?.onMessage?.({
            type: 'new_table_qr',
            session_id: sessionId,
            workplace_code: 'weld_1',
            ttl: 60,
            refresh_ms: 30_000,
        }),
    );
}

/** The table's one code («СК-23»), wherever it is drawn. */
const LOGIN_CARD = { name: 'Код столу' } as const;
const CODE_TITLE = 'QR-код столу для входу з телефону';
const GET_TABLE_QR = (code: string) => ({ action: 'get_table_qr', workplace_code: code });

const LOCKED = 'Стіл заблоковано. Введіть пароль планшета.';
const ROTATED = 'Пароль планшета змінено. Попросіть бригадира ввести новий.';

/** The other table of the homing cases: the one a sticker moves this PC to. */
const SOLDER = makeStationView({
    id: 4,
    code: 'sold_1',
    station_kind: 'soldering',
    label_uk: 'Паяння 1',
});

/** One wedge-scanner burst: the sticker's characters, then the Enter that ends it. */
async function scan(text: string): Promise<void> {
    for (const character of text) fireEvent.keyDown(document, { key: character });
    // What the hook does with the Enter is a fetch, so the burst is awaited
    // here and the screen has settled by the time the case reads it.
    await act(async () => {
        fireEvent.keyDown(document, { key: 'Enter' });
        await Promise.resolve();
    });
}

/**
 * A clock the case moves by hand.
 *
 * The scanner drops an identical code read again inside 1.5 s, and the scan
 * that confirms a move is exactly that — the same sticker a second time. Two
 * bursts in one test land in the same millisecond, so without this the second
 * would be dropped as a trigger held too long.
 */
function freezeClock() {
    let now = 1_789_000_000_000;
    vi.spyOn(Date, 'now').mockImplementation(() => now);
    return {
        advance(ms: number) {
            now += ms;
        },
    };
}

/** Two tables, answered by code the way the server answers them. */
function stationByCode(weld: Partial<StationView> = {}) {
    return (code: string) =>
        Promise.resolve(code === 'sold_1' ? SOLDER : makeStationView({}, weld));
}

function renderAt(path = '/station/weld_1') {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <MemoryRouter initialEntries={[path]}>
                <Routes>
                    {/* Both roots, because a PC that has not been told
                        which bench it stands at opens the bare one. */}
                    <Route path="/station" element={<StationApp />} />
                    <Route path="/station/:code" element={<StationApp />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

/**
 * «СК-38»: the start address of every tablet is the bare `/station`, and the
 * table is the server's word. An old `/station/<code>` keeps working.
 */
describe('StationApp on a tablet', () => {
    const TABLET_UA =
        'Mozilla/5.0 (Linux; Android 14; SM-X230 Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0.6668.100 Safari/537.36';
    const UNBOUND = {
        tablet_id: 7,
        name: 'Планшет № 4',
        commands: [],
        bound: null,
        kiosk_id: 'abc123xyz',
    };
    const SENTENCE =
        'Планшет «Планшет № 4» ще не закріплений за столом - закріпіть його на «Пристрої → Планшети»';

    beforeEach(() => {
        window.localStorage.clear();
        Object.defineProperty(navigator, 'userAgent', { value: TABLET_UA, configurable: true });
        vi.spyOn(productionApi, 'tabletBeat').mockResolvedValue({ tablet_id: 7, commands: [] });
        vi.spyOn(productionApi, 'ackTabletCommand').mockResolvedValue(undefined);
    });

    afterEach(() => {
        Reflect.deleteProperty(navigator, 'userAgent');
        vi.restoreAllMocks();
    });

    it('opens the table its cookie is bound to, whatever the storage remembers', async () => {
        window.localStorage.setItem(STATION_CODE_KEY, 'weld_1');
        vi.spyOn(productionApi, 'tabletHomeBeat').mockResolvedValue({
            ...UNBOUND,
            bound: 'sold_1',
        });
        const getStation = vi
            .spyOn(productionApi, 'getStation')
            .mockImplementation(stationByCode());
        renderAt('/station');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(getStation).toHaveBeenCalledWith('sold_1');
        expect(getStation).not.toHaveBeenCalledWith('weld_1');
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });

    it('says its name and the sentence when unbound, with the identity to compare', async () => {
        window.localStorage.setItem(STATION_CODE_KEY, 'weld_1');
        vi.spyOn(productionApi, 'tabletHomeBeat').mockResolvedValue(UNBOUND);
        const getStation = vi.spyOn(productionApi, 'getStation');
        renderAt('/station');

        expect(await screen.findByText(SENTENCE)).toBeInTheDocument();
        expect(screen.getByText('Пристрій abc123')).toBeInTheDocument();
        expect(getStation).not.toHaveBeenCalled();
    });

    it('is never silent about a scan on the unbound screen', async () => {
        vi.spyOn(productionApi, 'tabletHomeBeat').mockResolvedValue(UNBOUND);
        renderAt('/station');
        await screen.findByText(SENTENCE);

        await scan('PACK-1');

        expect(screen.getByRole('status')).toHaveTextContent('це не наклейка столу');
    });

    it('asks for the password with no cookie, and asks the server again after it', async () => {
        const beat = vi
            .spyOn(productionApi, 'tabletHomeBeat')
            .mockRejectedValueOnce(new ApiError(401, { detail: LOCKED }))
            .mockResolvedValue(UNBOUND);
        const unlock = vi.spyOn(authApi, 'unlockKiosk').mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        renderAt('/station');

        expect(await screen.findByText(LOCKED)).toBeInTheDocument();
        await user.type(screen.getByLabelText('Пароль планшета'), 'correct-horse');
        await user.click(screen.getByRole('button', { name: 'Розблокувати' }));

        // No table here, so the cookie is minted unbound.
        expect(unlock).toHaveBeenCalledWith('correct-horse', undefined);
        expect(await screen.findByText(SENTENCE)).toBeInTheDocument();
        expect(beat).toHaveBeenCalledTimes(2);
    });

    it('goes where a move from «Пристрої» sends it, once the page has answered', async () => {
        vi.spyOn(productionApi, 'tabletHomeBeat').mockResolvedValue({
            ...UNBOUND,
            commands: [{ id: 'c1', kind: 'move_table', to_code: 'sold_1' }],
        });
        vi.spyOn(productionApi, 'getStation').mockImplementation(stationByCode());
        renderAt('/station');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(productionApi.ackTabletCommand).toHaveBeenCalledWith(
            null,
            'c1',
            expect.objectContaining({ status: 'done' }),
        );
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });

    it('reaches the remembered table when nobody answers', async () => {
        window.localStorage.setItem(STATION_CODE_KEY, 'sold_1');
        vi.spyOn(productionApi, 'tabletHomeBeat').mockRejectedValue(new TypeError('offline'));
        vi.spyOn(productionApi, 'getStation').mockImplementation(stationByCode());
        renderAt('/station');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
    });

    it('says so when nobody answers and it remembers nothing', async () => {
        vi.spyOn(productionApi, 'tabletHomeBeat').mockRejectedValue(new TypeError('offline'));
        renderAt('/station');

        expect(await screen.findByRole('alert')).toBeInTheDocument();
        expect(screen.getByText('Планшет сам спробує ще раз за хвилину.')).toBeInTheDocument();
    });

    it('asks nobody to repeat what the tablet repeats by itself («АУ-1»)', async () => {
        vi.spyOn(productionApi, 'tabletHomeBeat').mockRejectedValue(
            new NetworkError(NOT_SENT_OFFLINE),
        );
        renderAt('/station');

        const said = await screen.findByRole('alert');
        expect(said).toHaveTextContent("Немає зв'язку із сервером");
        expect(said).not.toHaveTextContent('Спробуйте ще раз');
        expect(screen.getByText('Планшет сам спробує ще раз за хвилину.')).toBeInTheDocument();
    });

    it('keeps an old start URL working as it did, without asking the server', async () => {
        const home = vi.spyOn(productionApi, 'tabletHomeBeat');
        vi.spyOn(productionApi, 'getStation').mockImplementation(stationByCode());
        renderAt('/station/weld_1');

        expect(await screen.findByRole('heading', { name: 'Зварювання 1' })).toBeInTheDocument();
        expect(productionApi.tabletBeat).toHaveBeenCalledWith('weld_1', expect.anything());
        expect(home).not.toHaveBeenCalled();
    });

    it('asks the server at an old URL naming the table a move took it off', async () => {
        window.localStorage.setItem(STATION_MOVED_OFF_KEY, 'weld_1');
        vi.spyOn(productionApi, 'tabletHomeBeat').mockResolvedValue({
            ...UNBOUND,
            bound: 'sold_1',
        });
        const getStation = vi
            .spyOn(productionApi, 'getStation')
            .mockImplementation(stationByCode());
        renderAt('/station/weld_1');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(getStation).not.toHaveBeenCalledWith('weld_1');
    });
});

describe('StationApp', () => {
    beforeEach(() => {
        // Real jsdom storage: a table remembered by one case would home the
        // next one before it had scanned anything.
        window.localStorage.clear();
        channel.listener = undefined;
        channel.sent = [];
        // «О-4b»: the PC page's beat is useStationBeat's own test's business;
        // here it answers that nothing waits.
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
    });

    it('shows the unlock screen with the gate sentence on a 401', async () => {
        vi.spyOn(productionApi, 'getStation').mockRejectedValue(
            new ApiError(401, { detail: ROTATED }),
        );
        renderAt();

        expect(await screen.findByText(ROTATED)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Розблокувати' })).toBeInTheDocument();
    });

    it('moves to the station once the password is taken', async () => {
        const getStation = vi
            .spyOn(productionApi, 'getStation')
            .mockRejectedValueOnce(new ApiError(401, { detail: LOCKED }))
            .mockResolvedValue(makeStationView());
        const unlock = vi.spyOn(authApi, 'unlockKiosk').mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        // Typed in capitals: the server reads it lower-cased, and so must the
        // query and the socket topic, which accepts lower case only.
        renderAt('/station/Weld_1');

        await user.type(await screen.findByLabelText('Пароль планшета'), 'correct-horse');
        await user.click(screen.getByRole('button', { name: 'Розблокувати' }));

        // «СК-28»: the lock card at a table binds the cookie to it.
        expect(unlock).toHaveBeenCalledWith('correct-horse', 'weld_1');
        expect(await screen.findByRole('heading', { name: 'Зварювання 1' })).toBeInTheDocument();
        // «СК-17»: a free table's whole work area is its login code.
        expect(screen.getByText('Стіл «Зварювання 1» вільний')).toBeInTheDocument();
        expect(getStation).toHaveBeenCalledWith('weld_1');
    });

    it('gives a bench with no stage of its own the screen of whoever is at it', async () => {
        // «О-4»: the server already answered `welding` for this table, because
        // a welder is standing at it and `record_scan` would take his next
        // scan. Keying the screen on the row instead would send him away from
        // a table that is working.
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView(
                { station_kind: null, label_uk: 'Стіл 4' },
                {
                    effective_kind: 'welding',
                    binding: {
                        seat_id: 1007,
                        worker_id: 7,
                        full_name: 'Коваленко Олег',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-09-19T07:02:00+03:00',
                    },
                },
            ),
        );
        renderAt('/station/w1_4');

        expect(await screen.findByRole('button', { name: 'Брак' })).toBeInTheDocument();
        expect(screen.queryByTitle(/QR-код столу/)).toBeNull();
    });

    it('gives a free bench with no stage the table code, and no second symbol', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView(
                { station_kind: null, code: 'w1_4', label_uk: 'Стіл 4' },
                { effective_kind: null, qr_base_url: 'https://svarog.net.ua/' },
            ),
        );
        renderAt('/station/w1_4');
        await screen.findByRole('heading', { name: 'Стіл 4' });

        serverDrawsCode('code-free');

        // «СК-23»: the static `/w/<code>` symbol is gone; the one code is the
        // table's own, asked for by this table's code.
        expect(channel.sent).toEqual([GET_TABLE_QR('w1_4')]);
        const tile = screen.getByRole('region', LOGIN_CARD);
        expect(tile).toHaveTextContent('Стіл «Стіл 4» вільний');
        expect(tile).toHaveTextContent('Сісти за стіл з телефону');
        expect(screen.getAllByTitle(CODE_TITLE)).toHaveLength(1);
        expect(screen.queryByText('Код столу: w1_4')).toBeNull();
        expect(screen.queryByRole('button', { name: 'QR входу' })).toBeNull();
    });

    it('shows the phone-login code at an occupied table too', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView(
                {},
                {
                    binding: {
                        seat_id: 1007,
                        worker_id: 7,
                        full_name: 'Коваленко Олег',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-09-19T07:02:00+03:00',
                    },
                },
            ),
        );
        const user = userEvent.setup();
        renderAt();
        await screen.findByText('Коваленко Олег');

        serverDrawsCode('code-busy');

        // «СК-17»: collapsed to the header's button while somebody works here.
        expect(screen.queryByRole('region', LOGIN_CARD)).toBeNull();
        await user.click(screen.getByRole('button', { name: 'QR входу' }));
        const card = within(screen.getByRole('dialog')).getByRole('region', LOGIN_CARD);
        expect(card).toHaveTextContent('Сісти за цей стіл з телефону');
        expect(card).toHaveTextContent('Якщо стіл зайнятий, телефон запитає, чи пересісти.');
        expect(card).toHaveTextContent('Код оновлюється сам');
        expect(screen.getByTitle(CODE_TITLE)).toBeInTheDocument();
        // The password is the other way in, beside it.
        expect(screen.getByRole('button', { name: 'Увійти паролем' })).toBeInTheDocument();
    });

    it('gives a free table that has done nothing its whole work area for the login code', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView());
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        serverDrawsCode('code-tile');

        const tile = screen.getByRole('region', LOGIN_CARD);
        expect(tile).toHaveTextContent('Стіл «Зварювання 1» вільний');
        expect(tile).toHaveTextContent(
            'Наведіть камеру телефона на цей код - ви увійдете і сядете за цей стіл.',
        );
        // The code is on screen, so the header does not offer it a second time.
        expect(screen.queryByRole('button', { name: 'QR входу' })).toBeNull();
        expect(screen.getByRole('button', { name: 'Увійти паролем' })).toBeInTheDocument();
    });

    it('gives a packing table the packing screen: the login code and no «Брак» («ЗВ-3»)', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView({ code: 'pack_1', station_kind: 'packing', label_uk: 'Пакування 1' }),
        );
        renderAt('/station/pack_1');
        await screen.findByRole('heading', { name: 'Пакування 1' });
        serverDrawsCode('code-tile');

        expect(screen.getByRole('region', LOGIN_CARD)).toHaveTextContent(
            'Стіл «Пакування 1» вільний',
        );
        // The free table's work area is the login code; the count is behind it.
        expect(screen.queryByRole('button', { name: 'Брак' })).not.toBeInTheDocument();
    });

    it('collapses the code to «QR входу» on the first scan at a free table', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView());
        vi.spyOn(productionApi, 'scan').mockRejectedValue(
            new ApiError(409, { detail: 'Цей пакет ще не зварено.' }),
        );
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        serverDrawsCode('code-tile');
        expect(screen.getByRole('region', LOGIN_CARD)).toBeInTheDocument();

        await scan('0000000017');

        // The answer in the work area and the refusal on the glass, which
        // since «Р-27» stays until the next scan or «Брак».
        expect(await screen.findAllByText('Цей пакет ще не зварено.')).toHaveLength(2);
        expect(screen.queryByRole('region', LOGIN_CARD)).toBeNull();
        expect(screen.getByRole('button', { name: 'QR входу' })).toBeInTheDocument();
    });

    it('says who sat down for six seconds and draws the next code at once', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView());
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        serverDrawsCode('code-1');

        act(() =>
            channel.listener?.onMessage?.({
                type: 'auth_success',
                worker_full_name: 'Коваленко Олег',
                seated: true,
                workplace_code: 'weld_1',
            }),
        );

        expect(
            within(screen.getByRole('region', LOGIN_CARD)).getByRole('status'),
        ).toHaveTextContent(/^Вхід виконано - Коваленко Олег за столом$/);
        // The spent code is replaced at once.
        expect(channel.sent).toEqual([GET_TABLE_QR('weld_1'), GET_TABLE_QR('weld_1')]);
    });

    it('says who sat down in the header once the table is taken and the tile is gone', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView(
                {},
                {
                    binding: {
                        seat_id: 1007,
                        worker_id: 7,
                        full_name: 'Коваленко Олег',
                        post_label: 'Зварник',
                        photo_version: null,
                        bound_at: '2026-11-01T07:02:00+02:00',
                    },
                },
            ),
        );
        renderAt();
        await screen.findByText('Коваленко Олег');
        serverDrawsCode('code-busy');

        act(() =>
            channel.listener?.onMessage?.({
                type: 'auth_success',
                worker_full_name: 'Коваленко Олег',
                seated: true,
                workplace_code: 'weld_1',
            }),
        );

        expect(screen.queryByRole('region', LOGIN_CARD)).toBeNull();
        expect(
            screen
                .getAllByRole('status')
                .some((node) => node.textContent === 'Вхід виконано - Коваленко Олег за столом'),
        ).toBe(true);
    });

    it('says a hidden worker sat down without a name', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView());
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        serverDrawsCode('code-1');

        act(() =>
            channel.listener?.onMessage?.({
                type: 'auth_success',
                worker_full_name: '',
                seated: true,
                workplace_code: 'weld_1',
            }),
        );

        expect(
            within(screen.getByRole('region', LOGIN_CARD)).getByRole('status'),
        ).toHaveTextContent(/^Вхід виконано - ви за столом$/);
    });

    it("puts the server's sentence where the code would be when it draws none", async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView());
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        act(() => channel.listener?.onOpen?.((payload) => channel.sent.push(payload)));
        const sentence =
            "Пристрій не знає свого столу - оновіть сторінку або прив'яжіть його в «Пристроях»";

        act(() => channel.listener?.onMessage?.({ type: 'table_qr_error', message: sentence }));

        expect(within(screen.getByRole('region', LOGIN_CARD)).getByRole('alert')).toHaveTextContent(
            sentence,
        );
    });

    it('hands the screen to the lock card when the server refuses the kiosk', async () => {
        vi.spyOn(productionApi, 'getStation')
            .mockResolvedValueOnce(makeStationView())
            .mockRejectedValue(new ApiError(401, { detail: ROTATED }));
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        serverDrawsCode('code-2');
        expect(screen.getByRole('region', LOGIN_CARD)).toBeInTheDocument();

        act(() => channel.listener?.onMessage?.({ type: 'kiosk_locked' }));

        expect(screen.queryByRole('region', LOGIN_CARD)).toBeNull();
        expect(await screen.findByText(ROTATED)).toBeInTheDocument();
        expect(screen.queryByTitle(CODE_TITLE)).toBeNull();
    });

    it('names the post and both repairs when the person at the bench has no stage', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView(
                { station_kind: null, label_uk: 'Стіл 4' },
                {
                    effective_kind: null,
                    binding: {
                        seat_id: 1009,
                        worker_id: 9,
                        full_name: 'Пакувальник Петро',
                        post_label: 'Пакувальник',
                        photo_version: null,
                        bound_at: '2026-09-19T07:05:00+03:00',
                    },
                },
            ),
        );
        renderAt('/station/w1_4');

        expect(
            await screen.findByText('Посада «Пакувальник» не має етапу сканування.'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                'Оберіть стіл, де етап задано, або попросіть бригадира задати етап столу «Стіл 4».',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByTitle(/QR-код столу/)).toBeNull();
    });

    it('asks a PC that has never been told for the table sticker', async () => {
        const getStation = vi.spyOn(productionApi, 'getStation');
        renderAt('/station');

        expect(
            await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                'Відскануйте наклейку столу сканером цього ПК - і екран відкриє цей стіл.',
            ),
        ).toBeInTheDocument();
        // Nothing is asked of the server: there is no table to ask about.
        expect(getStation).not.toHaveBeenCalled();
    });

    it('opens the table it was left at, without a scan', async () => {
        window.localStorage.setItem(STATION_CODE_KEY, 'sold_1');
        const getStation = vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(getStation).toHaveBeenCalledWith('sold_1');
    });

    it('homes a PC that has never been told on the first sticker it reads', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('https://svarog.net.ua/w/sold_1');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });

    it('asks for a second scan before it moves a PC that already stands somewhere', async () => {
        const clock = freezeClock();
        vi.spyOn(productionApi, 'getStation').mockImplementation(stationByCode());
        renderAt('/station/weld_1');
        await screen.findByRole('heading', { name: 'Зварювання 1' });

        await scan('https://svarog.net.ua/w/sold_1');

        expect(
            await screen.findByText(
                'Відскануйте наклейку ще раз за 10 с, щоб перенести цей ПК на стіл «Паяння 1».',
            ),
        ).toBeInTheDocument();
        // Nothing has moved yet: one sticker brushed by a scanner aimed at a
        // pack must not walk the screen off the bench.
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();

        // Past the scanner's own repeat filter, so this is a second,
        // deliberate scan rather than a trigger held too long.
        clock.advance(2000);
        await scan('https://svarog.net.ua/w/sold_1');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });

    it('says so when the sticker is this table’s own', async () => {
        vi.spyOn(productionApi, 'getStation').mockImplementation(stationByCode());
        renderAt('/station/weld_1');
        await screen.findByRole('heading', { name: 'Зварювання 1' });

        await scan('https://svarog.net.ua/w/weld_1');

        expect(await screen.findByText('Це наклейка цього столу.')).toBeInTheDocument();
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();
    });

    it('refuses to move a PC away from a table somebody is standing at', async () => {
        vi.spyOn(productionApi, 'getStation').mockImplementation(
            stationByCode({
                binding: {
                    seat_id: 1007,
                    worker_id: 7,
                    full_name: 'Коваленко Олег',
                    post_label: 'Зварник',
                    photo_version: null,
                    bound_at: '2026-09-19T07:02:00+03:00',
                },
            }),
        );
        renderAt('/station/weld_1');
        await screen.findByRole('heading', { name: 'Зварювання 1' });

        await scan('https://svarog.net.ua/w/sold_1');

        // The strip and the red flash («СК-14») say it both.
        expect(
            await screen.findAllByText(
                'Спершу звільніть стіл «Зварювання 1», потім переносьте ПК.',
            ),
        ).toHaveLength(2);
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();
    });

    it('names the code on the sticker when no such table exists', async () => {
        vi.spyOn(productionApi, 'getStation').mockImplementation((code: string) =>
            code === 'weld_1'
                ? Promise.resolve(makeStationView())
                : Promise.reject(new ApiError(404, { detail: 'Стіл не знайдено' })),
        );
        renderAt('/station/weld_1');
        await screen.findByRole('heading', { name: 'Зварювання 1' });

        await scan('https://svarog.net.ua/w/sold_9');

        // Twice: the strip above the table, and the red flash over the whole
        // screen («СК-14»), which a refused sticker raises on a work screen too.
        expect(
            await screen.findAllByText('Стіл «sold_9» не знайдено - перевірте наклейку.'),
        ).toHaveLength(2);
        expect(screen.getByTestId('scan-flash')).toHaveAttribute('data-tone', 'refused');
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();
    });
});

describe('StationApp: the PC that knows no table yet («О-4c», «О-4d»)', () => {
    beforeEach(() => {
        window.localStorage.clear();
        channel.listener = undefined;
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
    });

    /** Keys with no Enter after them, then the pause that ends the burst. */
    async function scanWithoutEnter(text: string): Promise<void> {
        for (const character of text) fireEvent.keyDown(document, { key: character });
        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 450));
        });
    }

    it('beats with no code, names the panel as the other way, and asks nothing about a table', async () => {
        const getStation = vi.spyOn(productionApi, 'getStation');
        renderAt('/station');

        expect(
            await screen.findByText(
                'Або попросіть керівника: «Пристрої» → цей ПК → «Перенести на стіл…»',
            ),
        ).toBeInTheDocument();
        expect(productionApi.pcBeatUnseated).toHaveBeenCalledWith(
            expect.objectContaining({ device_id: expect.stringMatching(/^[A-Za-z0-9._-]{8,64}$/) }),
        );
        expect(productionApi.pcBeat).not.toHaveBeenCalled();
        expect(getStation).not.toHaveBeenCalled();
    });

    it('goes to the table a move from «Пристрої» names, exactly as a sticker would', async () => {
        vi.mocked(productionApi.pcBeatUnseated).mockResolvedValue({
            command: { move_to: 'sold_1' },
        });
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });

    it('says the scanner sent no Enter when a burst never ends', async () => {
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scanWithoutEnter('https://svarog.net.ua/w/sold_1');

        expect(screen.getByRole('status')).toHaveTextContent(
            'Сканер надрукував «https://svarog.net.ua/w/…», але не надіслав Enter. Увімкніть у сканері суфікс CR (Enter) - стандарт сканерів, розділ «Суфікс».',
        );
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();
    });

    it('names a badge with no Enter on the bare /station without its digits', async () => {
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scanWithoutEnter('1234567890123456789012345');

        expect(screen.getByRole('status')).toHaveTextContent(
            'Сканер надрукував бейдж, але не надіслав Enter.',
        );
        expect(document.body.textContent).not.toContain('12345678');
    });

    it('says a whole scan that is not a sticker is not one, until the next scan', async () => {
        const clock = freezeClock();
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('0000000018');

        expect(screen.getByRole('status')).toHaveTextContent(
            'Прочитано «0000000018» - це не наклейка столу. Потрібен QR наклейки з адресою …/w/<код столу>',
        );

        clock.advance(2000);
        await scan('https://svarog.net.ua/w/sold_1');
        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
    });

    it('says the server’s own sentence when the sticker’s table refuses', async () => {
        const offLan =
            'Цей стіл приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi пристрою.';
        vi.spyOn(productionApi, 'getStation').mockRejectedValue(
            new ApiError(403, { detail: offLan }),
        );
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('https://svarog.net.ua/w/sold_1');

        // The strip and the red flash («СК-14») say it both.
        expect(await screen.findAllByText(offLan)).toHaveLength(2);
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();
    });

    it('homes on a switched-off table, whose own screen then says so', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView({ id: 4, code: 'sold_1', label_uk: 'Паяння 1', is_active: false }),
        );
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('https://svarog.net.ua/w/sold_1');

        expect(
            await screen.findByText(
                'Стіл «Паяння 1» вимкнено. Попросіть керівника зміни увімкнути його.',
            ),
        ).toBeInTheDocument();
    });
});

describe('StationApp: a table the server no longer has («СК-13»)', () => {
    const GONE = 'Стіл «weld_old» не знайдено. Перевірте QR на столі.';

    beforeEach(() => {
        window.localStorage.clear();
        channel.listener = undefined;
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'getStation').mockImplementation((code: string) =>
            code === 'sold_1'
                ? Promise.resolve(SOLDER)
                : Promise.reject(new ApiError(404, { detail: GONE })),
        );
    });

    it('shows the unhomed screen under the server’s sentence and beats as a PC with no table', async () => {
        renderAt('/station/weld_old');

        expect(await screen.findByRole('alert')).toHaveTextContent(GONE);
        expect(screen.getByText('Цей ПК ще не знає, за яким столом стоїть.')).toBeInTheDocument();
        expect(
            screen.getByText('Або попросіть керівника: «Пристрої» → цей ПК → «Перенести на стіл…»'),
        ).toBeInTheDocument();
        // The unseated beat is what lets «Пристрої» move the page; the
        // table's own beat would be refused for a code nobody has.
        expect(productionApi.pcBeatUnseated).toHaveBeenCalled();
        expect(productionApi.pcBeat).not.toHaveBeenCalled();
    });

    it('homes on the first sticker it reads, with no second scan', async () => {
        renderAt('/station/weld_old');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('https://svarog.net.ua/w/sold_1');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
        expect(screen.queryByText(/Відскануйте наклейку ще раз/)).toBeNull();
    });

    it('goes where a move from «Пристрої» sends it', async () => {
        vi.mocked(productionApi.pcBeatUnseated).mockResolvedValue({
            command: { move_to: 'sold_1' },
        });
        renderAt('/station/weld_old');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });

    it('forgets the remembered table when it is the missing one', async () => {
        window.localStorage.setItem(STATION_CODE_KEY, 'weld_old');
        renderAt('/station/weld_old');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBeNull();
    });

    it('keeps a remembered table that is another one', async () => {
        window.localStorage.setItem(STATION_CODE_KEY, 'sold_1');
        renderAt('/station/weld_old');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        expect(window.localStorage.getItem(STATION_CODE_KEY)).toBe('sold_1');
    });
});

describe('StationApp: the whole screen flashes on every scan («СК-14»)', () => {
    beforeEach(() => {
        window.localStorage.clear();
        channel.listener = undefined;
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
    });

    it('flashes red with the sentence for a refused pack at a work table', async () => {
        const sentence = 'Цей виріб ще не зварений. Спершу зварювання.';
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView());
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderAt('/station/weld_1');
        await screen.findByRole('heading', { name: 'Зварювання 1' });

        await scan('0000000017');

        const overlay = await screen.findByTestId('scan-flash');
        expect(overlay).toHaveAttribute('data-tone', 'refused');
        expect(within(overlay).getByText(sentence)).toBeInTheDocument();
    });

    it('flashes green when a sticker homes the bare /station', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('https://svarog.net.ua/w/sold_1');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        expect(screen.getByTestId('scan-flash')).toHaveAttribute('data-tone', 'accepted');
    });

    it('flashes red with the sentence for a scan on the bare /station that is not a sticker', async () => {
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('0000000018');

        const overlay = screen.getByTestId('scan-flash');
        expect(overlay).toHaveAttribute('data-tone', 'refused');
        expect(overlay).toHaveTextContent('Прочитано «0000000018» - це не наклейка столу.');
    });

    it('answers a badge on the bare /station with its own sentence, never its digits', async () => {
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('1234567890123456789012345');

        const sentence = 'Спершу відскануйте наклейку столу, потім бейдж';
        expect(screen.getByRole('status')).toHaveTextContent(sentence);
        expect(screen.getByTestId('scan-flash')).toHaveTextContent(sentence);
        expect(document.body.textContent).not.toContain('12345678');
    });

    it('flashes red when the bare /station’s sticker names no table', async () => {
        vi.spyOn(productionApi, 'getStation').mockRejectedValue(
            new ApiError(404, { detail: 'Стіл не знайдено' }),
        );
        renderAt('/station');
        await screen.findByText('Цей ПК ще не знає, за яким столом стоїть.');

        await scan('https://svarog.net.ua/w/sold_9');

        const overlay = await screen.findByTestId('scan-flash');
        expect(overlay).toHaveAttribute('data-tone', 'refused');
        expect(overlay).toHaveTextContent('Стіл «sold_9» не знайдено - перевірте наклейку.');
    });
});

describe('StationApp: the kiosk identity in the corner («СК-29»)', () => {
    beforeEach(() => {
        window.localStorage.clear();
        channel.listener = undefined;
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
    });

    it('prints the first six characters of the identity beside the table code', async () => {
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({
            command: null,
            kiosk_id: 'k7Qx2mZpLw9',
        });
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station/sold_1');

        expect(await screen.findByText('sold_1 · Пристрій k7Qx2m')).toBeInTheDocument();
    });

    it('prints nothing for a page with no kiosk cookie', async () => {
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null, kiosk_id: null });
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(SOLDER);
        renderAt('/station/sold_1');

        expect(await screen.findByRole('heading', { name: 'Паяння 1' })).toBeInTheDocument();
        await act(async () => {
            await Promise.resolve();
        });
        expect(productionApi.pcBeat).toHaveBeenCalled();
        expect(screen.queryByText(/Пристрій/)).toBeNull();
    });
});

describe('StationApp: the free table shows who is planned, large («Р-27n»)', () => {
    // Made-up people, as every fixture here.
    const PLANNED = {
        worker_id: 41,
        full_name: 'Тестенко Петро',
        post_label: 'Зварник',
        photo_version: 6,
    };
    const SECOND = {
        worker_id: 42,
        full_name: 'Пробний Олег',
        post_label: 'Паяльщик',
        photo_version: null,
    };
    const plan = (people: (typeof PLANNED | typeof SECOND)[], extra = {}) => ({
        people,
        posts: [],
        note: null,
        frame_label: null,
        reserved: true,
        ...extra,
    });

    beforeEach(() => {
        window.localStorage.clear();
        channel.listener = undefined;
        channel.sent = [];
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
    });

    async function freeTable(over: Partial<StationView>) {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(makeStationView({}, over));
        renderAt();
        await screen.findByRole('heading', { name: 'Зварювання 1' });
        serverDrawsCode('code-plan');
        return screen.getByRole('region', LOGIN_CARD);
    }

    it('with nobody planned: the code, the table, the how-to and who may sit, and no «Брак»', async () => {
        const tile = await freeTable({ allowed_posts_labels: ['Зварник', 'Стажер'] });

        expect(tile).toHaveAttribute('data-testid', 'free-table-open');
        expect(tile).toHaveTextContent('Стіл «Зварювання 1» вільний');
        expect(tile).toHaveTextContent('Сідає будь-хто з постом: Зварник, Стажер.');
        expect(within(tile).getAllByTitle(CODE_TITLE)).toHaveLength(1);
        expect(screen.queryByRole('button', { name: 'Брак' })).toBeNull();
    });

    it('with one planned person who has a photo: the face through the kiosk route, the name and the post', async () => {
        const tile = await freeTable({
            plan: plan([PLANNED], { note: 'До обіду', seated_by: 'Зразковий Майстер' }),
        });

        expect(tile).toHaveAttribute('data-testid', 'free-table-planned');
        expect(tile).toHaveTextContent('Стіл «Зварювання 1» вільний');
        expect(tile).toHaveTextContent('Сьогодні за цим столом');
        expect(tile).toHaveTextContent('Сісти за стіл з телефону');
        expect(within(tile).getByText('Тестенко Петро')).toBeInTheDocument();
        expect(within(tile).getByText('Зварник')).toBeInTheDocument();
        expect(tile).toHaveTextContent('До обіду · Розсадив: Зразковий Майстер');
        expect(within(tile).getByTestId('planned-photo')).toHaveAttribute(
            'src',
            '/api/v1/production/station/weld_1/people/41/photo?size=full&v=6',
        );
        // The code is drawn once, and the header's plan line leaves the screen.
        expect(screen.getAllByTitle(CODE_TITLE)).toHaveLength(1);
        expect(screen.queryByText(/Сьогодні за цим столом:/)).toBeNull();
        expect(screen.queryByRole('button', { name: 'Брак' })).toBeNull();
    });

    it('falls back to the initials in the same box when the photo route refuses', async () => {
        const tile = await freeTable({ plan: plan([PLANNED]) });

        fireEvent.error(within(tile).getByTestId('planned-photo'));

        expect(within(tile).queryByTestId('planned-photo')).toBeNull();
        expect(within(tile).getByTestId('planned-initials')).toHaveTextContent('ТП');
    });

    it('with one planned person without a photo: the initials, no image request', async () => {
        const tile = await freeTable({ plan: plan([SECOND]) });

        expect(within(tile).queryByTestId('planned-photo')).toBeNull();
        expect(within(tile).getByTestId('planned-initials')).toHaveTextContent('ПО');
        expect(within(tile).getByText('Пробний Олег')).toBeInTheDocument();
        expect(within(tile).getByText('Паяльщик')).toBeInTheDocument();
    });

    it('with two planned people: two equal rows, and the code keeps its size', async () => {
        const one = await freeTable({ plan: plan([PLANNED]) });
        const sideAlone = within(one).getByTestId('login-symbol').style.width;
        cleanup();

        const tile = await freeTable({ plan: plan([PLANNED, SECOND]) });

        const rows = within(tile).getAllByTestId('planned-row');
        expect(rows).toHaveLength(2);
        expect(rows[0]!.style.height).toBe(rows[1]!.style.height);
        expect(within(tile).getByTestId('login-symbol').style.width).toBe(sideAlone);
        expect(tile).toHaveTextContent('Тестенко Петро');
        expect(tile).toHaveTextContent('Пробний Олег');
    });

    it('brings «Брак» back the moment somebody sits down', async () => {
        vi.spyOn(productionApi, 'getStation').mockResolvedValue(
            makeStationView(
                {},
                {
                    plan: plan([PLANNED]),
                    binding: {
                        seat_id: 1041,
                        worker_id: 41,
                        full_name: 'Тестенко Петро',
                        post_label: 'Зварник',
                        photo_version: 6,
                        bound_at: '2026-11-27T07:02:00+02:00',
                    },
                },
            ),
        );
        renderAt();

        expect(await screen.findByRole('button', { name: 'Брак' })).toBeInTheDocument();
        expect(screen.queryByTestId('free-table-planned')).toBeNull();
    });
});
