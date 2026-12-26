import { onlineManager, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import {
    productionApi,
    type BatteryCard,
    type CreateUnitsResult,
    type StationBattery,
    type StationOrders,
    type StationView,
    type TableLabelRow,
    type TableLabels,
    type UnitState,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { sentence } from '@/test/text';
import AssemblyStation from './AssemblyStation';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import { QUEUED_TEXT } from './outboxWords';
import { outboxState, resetOutboxForTests } from './scanOutbox';

// «СК-20»: jsdom has no IndexedDB; the outbox keeps its rows in a map here.
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

/** «СК-20»: every scan carries its beep's record. */
const CLOCK = {
    client_id: expect.any(String) as unknown,
    scanned_at: expect.any(String) as unknown,
    sent_at: expect.any(String) as unknown,
};

afterEach(() => {
    onlineManager.setOnline(true);
    return resetOutboxForTests();
});

// three.js has no WebGL in jsdom; the viewer's own tests are its business.
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({ url, stage }: { url: string; stage?: string | null }) => (
        <div data-testid="model-viewer" data-stage={stage ?? ''}>
            {url}
        </div>
    ),
}));

const BATTERIES: StationBattery[] = [
    {
        id: '7',
        name: '13S4P Ebike',
        norm: 12,
        weight: null,
        manufacturer: null,
        cell_code: null,
        display_name: null,
        norm_weld: null,
    },
    {
        id: '9',
        name: '16S2P Scooter',
        norm: 10,
        weight: null,
        manufacturer: null,
        cell_code: null,
        display_name: null,
        norm_weld: null,
    },
];

const NO_ORDERS: StationOrders = { mode: 'both', orders: [] };

/** The plant-wide «Поточний виріб» as the picker offers it («СК-19»). */
const CURRENT_OFFER = 'Поточний на заводі: 16S2P Scooter';
const NOTHING_PICKED = 'Оберіть виріб - нічого не вибрано';

/** A constructor article: a cell code and a scheme the bench can count. */
const CARD: BatteryCard = {
    id: 12,
    name: 'PRO-3S4P-21700-EVE50E-01',
    display_name: 'Велобатарея 3S4P',
    cell_code: 'EVE50E',
    cells_series: 3,
    cells_parallel: 4,
    media: { photo: null, model3d: null, model3d_thumb: null },
};

function ordersWith(card: BatteryCard, quantity: number, made: number): StationOrders {
    return {
        mode: 'both',
        orders: [
            {
                id: 41,
                customer: 'ТОВ «Дніпро»',
                external_number: 'DN-7',
                due_date: '2026-10-08',
                stock: { status: 'short', sentence: 'Не вистачає: стрічка 4 м.' },
                items: [
                    {
                        battery_id: card.id,
                        article: card.name,
                        quantity,
                        made,
                        remaining: Math.max(0, quantity - made),
                        battery: card,
                    },
                ],
            },
        ],
    };
}

function run(serials: string[], battery = { id: 9, name: '16S2P Scooter' }): CreateUnitsResult {
    return {
        units: serials.map((serial) => ({ serial })),
        battery: {
            id: battery.id,
            name: battery.name,
            display_name: null,
            norm: 10,
            norm_weld: null,
        },
        printer_label: 'Godex цех',
        run_id: 501,
        printed: null,
        unprinted: [],
        detail: null,
    };
}

/** Tick every row the confirmation card asks about. */
async function tickAll(user: ReturnType<typeof userEvent.setup>) {
    for (const box of await screen.findAllByRole('checkbox')) {
        if (box.getAttribute('aria-checked') !== 'true') await user.click(box);
    }
}

/** A scanner's burst at whatever holds the focus, the way a wedge scanner types. */
function scanBurst(serial: string, target: Element = document.body) {
    for (const key of serial) fireEvent.keyDown(target, { key });
    fireEvent.keyDown(target, { key: 'Enter' });
}

/** A run nobody has scanned yet: numbers on paper, every one of them. */
const unscanned = (serials: string[]): UnitState[] =>
    serials.map((serial) => ({ serial, current_stage: 'printed', assembled_at: null }));

function assemblyView(over: Partial<StationView> = {}): StationView {
    return makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збірка 1' },
        {
            current_battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            ...over,
        },
    );
}

function renderStation(over: Partial<StationView> = {}) {
    return render(
        <QueryClientProvider client={makeQueryClient()}>
            <AssemblyStation code="asm_1" view={assemblyView(over)} />
        </QueryClientProvider>,
    );
}

/** Yesterday at 14:50 on the station's clock, as the server would send it. */
function yesterdayAt1450(): string {
    const d = new Date();
    d.setDate(d.getDate() - 1);
    d.setHours(14, 50, 0, 0);
    return d.toISOString();
}

describe('AssemblyStation', () => {
    beforeEach(() => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        // The rows of a run ask the server what became of each serial. Left
        // unanswered the query reaches axios in jsdom the moment a batch
        // exists, and a case would pass on a failed request instead of on
        // an answer.
        vi.spyOn(productionApi, 'getUnitStates').mockImplementation((serials) =>
            Promise.resolve(unscanned(serials)),
        );
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(NO_ORDERS);
        // «ДР-2»: the table's unfinished run, asked on opening — none here.
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
        // «ДР-6»: a server from before the pane read — F7 keeps these cases
        // on the page's own last-run list, which is what they pin.
        vi.spyOn(productionApi, 'getTableLabels').mockRejectedValue(new ApiError(404, null));
        window.localStorage.clear();
    });

    // ── A failed read takes nothing from under the assembler ────────────────

    it('keeps the orders through a failed poll, says so without red, and the list still picks', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 2));
        const client = makeQueryClient();
        render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        const row = await screen.findByRole('button', { name: /залишилось 8 з 10/ });

        vi.spyOn(productionApi, 'getStationOrders').mockRejectedValue(new ApiError(502, null));
        await client.refetchQueries({ queryKey: productionKeys.stationOrders('asm_1') });

        const line = await screen.findByText(/Список замовлень не оновився, показано останній/);
        expect(line).toHaveAttribute('role', 'status');
        expect(line).not.toHaveClass('text-danger');
        expect(screen.getByRole('button', { name: /залишилось 8 з 10/ })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();

        await userEvent.click(row);
        expect(await screen.findAllByRole('checkbox')).not.toHaveLength(0);
    });

    it('says orders that could not be read at all, with the way to try again', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockRejectedValue(new ApiError(502, null));
        const client = makeQueryClient();
        render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        await userEvent.click(await screen.findByRole('button', { name: 'Замовлення' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Сервер тимчасово не відповідає',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('keeps the article list through a failed refetch, says so without red, and it still picks', async () => {
        const client = makeQueryClient();
        render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        expect(await screen.findByRole('button', { name: CURRENT_OFFER })).toBeInTheDocument();
        expect(await screen.findByText('Батарея')).toBeInTheDocument();

        vi.spyOn(productionApi, 'getStationBatteries').mockRejectedValue(new ApiError(502, null));
        await client.refetchQueries({ queryKey: productionKeys.batteries() });

        const line = await screen.findByText(/Список батарей не оновився, показано останній/);
        expect(line).toHaveAttribute('role', 'status');
        expect(screen.getByText('Батарея')).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: CURRENT_OFFER }));
        expect(await screen.findAllByRole('checkbox')).not.toHaveLength(0);
    });

    // ── «АУ-1»: the device's own link is down ───────────────────────────────

    it('keeps a scan made while the device itself is offline («АУ-1»)', async () => {
        vi.spyOn(productionApi, 'scan').mockRejectedValue(
            new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
        );
        renderStation();
        await screen.findByRole('button', { name: CURRENT_OFFER });
        onlineManager.setOnline(false);

        scanBurst('0000000041');

        expect(await screen.findByText(QUEUED_TEXT)).toBeInTheDocument();
        expect(outboxState().rows).toEqual([
            expect.objectContaining({
                serial: '0000000041',
                workplace_code: 'asm_1',
                kind: 'scan',
                client_id: expect.any(String) as unknown,
                scanned_at: expect.any(String) as unknown,
            }),
        ]);
    });

    it('a print pressed offline is refused now, and no label comes out on reconnect', async () => {
        const createUnits = vi
            .spyOn(productionApi, 'createUnits')
            .mockRejectedValue(new NetworkError(NOT_SENT_OFFLINE));
        const user = userEvent.setup();
        renderStation();
        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        await tickAll(user);
        onlineManager.setOnline(false);

        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));

        expect(await screen.findByText(NOT_SENT_OFFLINE)).toBeInTheDocument();
        expect(createUnits).toHaveBeenCalledTimes(1);
        await act(async () => {
            onlineManager.setOnline(true);
            await Promise.resolve();
        });
        expect(createUnits).toHaveBeenCalledTimes(1);
        // The pick stands: the same button prints once the link is back.
        expect(screen.getByRole('button', { name: 'Друкувати 1 етикетку' })).toBeEnabled();
    });

    // ── «СК-19»: nothing is picked after a load ─────────────────────────────

    it('opens with no article picked and a disabled print that says why', async () => {
        renderStation();

        expect(await screen.findByRole('button', { name: CURRENT_OFFER })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        const print = screen.getByRole('button', { name: 'Друкувати етикетки' });
        expect(print).toBeDisabled();
        expect(print).toHaveAccessibleDescription(NOTHING_PICKED);
        expect(screen.getByText(NOTHING_PICKED)).toBeInTheDocument();
    });

    it('offers the table’s last article and the plant’s current one, and a tap picks', async () => {
        const user = userEvent.setup();
        renderStation({
            table_last_battery: {
                id: 7,
                name: '13S4P Ebike',
                display_name: null,
                at: yesterdayAt1450(),
            },
        });

        const last = await screen.findByRole('button', {
            name: 'Останній на цьому столі: 13S4P Ebike (вчора 14:50)',
        });
        expect(screen.getByRole('button', { name: CURRENT_OFFER })).toBeInTheDocument();
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();

        await user.click(last);

        expect(screen.getByRole('checkbox', { name: 'Виріб - 13S4P Ebike' })).toBeInTheDocument();
        expect(last).toHaveAttribute('aria-pressed', 'true');
        expect(screen.queryByText(NOTHING_PICKED)).not.toBeInTheDocument();
    });

    it('keeps the pick when the view is fetched again', async () => {
        const user = userEvent.setup();
        const client = makeQueryClient();
        const { rerender } = render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        expect(screen.getByRole('checkbox', { name: 'Виріб - 16S2P Scooter' })).toBeInTheDocument();

        rerender(
            <QueryClientProvider client={client}>
                <AssemblyStation
                    code="asm_1"
                    view={assemblyView({ today: { ...assemblyView().today, assembled: 3 } })}
                />
            </QueryClientProvider>,
        );

        expect(screen.getByRole('checkbox', { name: 'Виріб - 16S2P Scooter' })).toBeInTheDocument();
        expect(screen.queryByText(NOTHING_PICKED)).not.toBeInTheDocument();
    });

    it('remembers the printed article as the first offer and never as the pick', async () => {
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue(
            run(['0000000017'], { id: 7, name: '13S4P Ebike' }),
        );
        const user = userEvent.setup();
        const first = renderStation();

        await user.click(await screen.findByRole('button', { name: '13S4P Ebike' }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));
        await screen.findByText('№ 17');
        const kept: unknown = JSON.parse(
            window.localStorage.getItem('station.lastArticle.asm_1') ?? 'null',
        );
        expect(kept).toMatchObject({ id: 7, name: '13S4P Ebike' });
        first.unmount();

        // The reload: the memory names the first offer, and nothing is picked.
        renderStation();
        expect(
            await screen.findByRole('button', {
                name: /^Останній на цьому столі: 13S4P Ebike \(сьогодні /,
            }),
        ).toHaveAttribute('aria-pressed', 'false');
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Друкувати етикетки' })).toBeDisabled();
    });

    it('prints the chosen number of labels for the picked article', async () => {
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }, { serial: '0000000025' }, { serial: '0000000033' }],
            battery: { id: 7, name: '13S4P Ebike', display_name: null, norm: 12, norm_weld: null },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: '13S4P Ebike' }));
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '3' } });
        await user.click(screen.getByRole('checkbox', { name: 'Виріб - 13S4P Ebike' }));
        await user.click(screen.getByRole('button', { name: 'Друкувати 3 етикетки' }));

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 7,
            quantity: 3,
            follow: true,
        });
        expect(await screen.findByText('№ 33')).toBeInTheDocument();
    });

    it('reprints a label under the serial it already has', async () => {
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }],
            battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const reprint = vi.spyOn(productionApi, 'reprint').mockResolvedValue({
            serial: '0000000017',
            printer_label: 'Godex цех',
            run_id: 502,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const user = userEvent.setup();
        renderStation();

        // Since «СК-19» the current battery is an offer: one tap picks it.
        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));
        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 9,
            quantity: 1,
            follow: true,
        });

        await user.click(await screen.findByRole('button', { name: 'Передрукувати №\u00a017' }));

        expect(reprint).toHaveBeenCalledWith('0000000017', 'asm_1');
        expect(await screen.findByText('Надіслано ще раз: Godex цех')).toBeInTheDocument();
        expect(screen.getByText('№ 17')).toBeInTheDocument();
        expect(createUnits).toHaveBeenCalledTimes(1);
    });

    it('names the person it drew, so a table that changed hands is answered', async () => {
        // The wall has no session of its own: it says whom it showed, and the
        // server refuses rather than crediting the newcomer («О-9»).
        const createUnits = vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }],
            battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        const user = userEvent.setup();
        renderStation({
            binding: {
                seat_id: 1051,
                worker_id: 51,
                full_name: 'Коваленко Олег',
                post_label: 'Збирач',
                photo_version: null,
                bound_at: '2026-09-19T06:12:00+00:00',
            },
        });

        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 9,
            quantity: 1,
            expected_seat_id: 1051,
            follow: true,
        });
    });

    it('records a scanned holder and names who it was credited to', async () => {
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000017', 'assembled'));
        renderStation();

        scanBurst('0000000017');

        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(scan).toHaveBeenCalledWith({
            serial: '0000000017',
            workplace_code: 'asm_1',
            source: 'station',
            ...CLOCK,
        });
        expect(screen.getByText('Зібрано')).toBeInTheDocument();
    });

    it('leaves a table sticker alone instead of posting it as a serial', async () => {
        // The same burst is what homes this PC onto a table («О-4»); sent on
        // as a scan it would come back as the server's malformed-serial
        // refusal over a bench that is working.
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000025', 'assembled'));
        renderStation();

        scanBurst('https://svarog.net.ua/w/asm_1');
        scanBurst('0000000025');

        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(scan).toHaveBeenCalledTimes(1);
        expect(scan).toHaveBeenCalledWith({
            serial: '0000000025',
            workplace_code: 'asm_1',
            source: 'station',
            ...CLOCK,
        });
    });

    it('shows a refusal in the server’s own words', async () => {
        const sentence = 'Цей пакет зібрали 19.09 о 12:12, Коваленко Олег.';
        vi.spyOn(productionApi, 'scan').mockRejectedValue(new ApiError(409, { detail: sentence }));
        renderStation();

        scanBurst('0000000033');

        expect(await screen.findByText(sentence)).toBeInTheDocument();
        expect(screen.getByText('№ 33')).toBeInTheDocument();
    });

    it('offers no manual serial field, like every table since 29.10.2026', async () => {
        // Two hundred fresh numbers sit on this screen and a label that will
        // not read seconds after printing is repaired by «Передрукувати».
        renderStation();

        await screen.findByRole('button', { name: '16S2P Scooter' });

        expect(screen.queryByLabelText('Ввести серійний номер вручну')).not.toBeInTheDocument();
    });

    it('says what became of every label of the run it just printed', async () => {
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue({
            units: [{ serial: '0000000017' }, { serial: '0000000025' }, { serial: '0000000033' }],
            battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            printer_label: 'Godex цех',
            run_id: 501,
            printed: null,
            unprinted: [],
            detail: null,
        });
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([
            { serial: '0000000017', current_stage: 'printed', assembled_at: null },
            {
                serial: '0000000025',
                current_stage: 'assembled',
                assembled_at: '2026-09-20T09:12:00+00:00',
            },
            { serial: '0000000033', current_stage: 'discarded', assembled_at: null },
        ]);
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '3' } });
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 3 етикетки' }));

        expect(await screen.findByText('Не відскановано')).toBeInTheDocument();
        expect(screen.getByText('Зібрано о 12:12')).toBeInTheDocument();
        expect(screen.getByText('Викинуто')).toBeInTheDocument();
        // A label in the bin has no pack to reprint for: its number is
        // closed, and the holder it was meant for takes a fresh one.
        expect(screen.getByRole('button', { name: 'Передрукувати №\u00a017' })).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Передрукувати №\u00a033' }),
        ).not.toBeInTheDocument();
    });

    // ── «У-4»: the pick by order and the confirmation card ──────────────────

    it('opens on the orders when one is in work and prints the run by it', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 3));
        const createUnits = vi
            .spyOn(productionApi, 'createUnits')
            .mockResolvedValue(run(['0000000017'], CARD));
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));

        expect(screen.getByText('Замовлення № 41 · залишилось 7')).toBeInTheDocument();
        expect(screen.getByText('Не вистачає: стрічка 4 м.')).toBeInTheDocument();
        // What the bench can check by hand; no look row without a picture.
        expect(screen.getAllByRole('checkbox').map((box) => box.textContent)).toEqual([
            'Комірки на столі - EVE50E',
            'Холдер - 3S4P, 12 комірок',
        ]);
        expect(screen.getByText('Моделі й фото цього виробу ще немає.')).toBeInTheDocument();
        // The quantity opens on what the order still needs.
        expect(screen.getByLabelText('Кількість етикеток')).toHaveValue('7');

        const print = screen.getByRole('button', { name: 'Друкувати 7 етикеток' });
        expect(print).toBeDisabled();
        expect(screen.getByText('Підтвердіть 2 пункти вище')).toBeInTheDocument();
        await user.click(screen.getByRole('checkbox', { name: 'Комірки на столі - EVE50E' }));
        expect(screen.getByText('Підтвердіть 1 пункт вище')).toBeInTheDocument();
        await user.click(screen.getByRole('checkbox', { name: 'Холдер - 3S4P, 12 комірок' }));
        expect(print).toBeEnabled();
        await user.click(print);

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 12,
            quantity: 7,
            order_id: 41,
            follow: true,
        });
    });

    // ── «У-8»: the print by an order stops at its quantity ──────────────────

    it("closes the order's card when nothing is left and says whom to ask", async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 3));
        vi.spyOn(productionApi, 'createUnits').mockImplementation(() => {
            // What the refetch after the run reads: the order printed in full.
            vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 10));
            return Promise.resolve({ ...run(['0000000017'], CARD), order_id: 41, order_left: 0 });
        });
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 7 етикеток' }));

        // The batch panel is on screen as today, and its head says the order is done.
        expect(
            await screen.findByText(
                'Останні етикетки замовлення № 41: «PRO-3S4P-21700-EVE50E-01» надруковано повністю - 10 з 10.',
            ),
        ).toBeInTheDocument();

        // Back at the pick: the notice in place of the card, no ticks, no button for the order.
        await user.click(screen.getByRole('button', { name: 'Замовлення' }));
        const notice = await screen.findByRole('status', { name: 'Друк за замовленням закрито' });
        expect(notice).toHaveTextContent('Замовлення № 41 закрито для друку');
        expect(notice).toHaveTextContent(
            '«PRO-3S4P-21700-EVE50E-01»: надруковано всі 10 шт. Більше за цим замовленням не друкуємо. Потрібно ще - зверніться до керівника зміни або старшого.',
        );
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        await waitFor(() =>
            expect(
                screen.queryByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }),
            ).not.toBeInTheDocument(),
        );
        expect(
            screen.getByText(sentence('Надруковано повністю, чекають наступних етапів: № 41')),
        ).toBeInTheDocument();
    });

    it("leads to the plant's current product by one button that names it", async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 9));
        vi.spyOn(productionApi, 'createUnits').mockImplementation(() => {
            vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 10));
            return Promise.resolve({ ...run(['0000000017'], CARD), order_id: 41, order_left: 0 });
        });
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));
        await screen.findByText(/Останні етикетки замовлення № 41/);
        await user.click(screen.getByRole('button', { name: 'Замовлення' }));

        // «СК-19»: nothing is picked until the tap — the button names the product.
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        await user.click(
            await screen.findByRole('button', {
                name: 'Далі - поточний виріб заводу: «16S2P Scooter»',
            }),
        );

        expect(screen.getByRole('button', { name: 'Назад до замовлень' })).toBeInTheDocument();
        expect(screen.getByTestId('run-article-band')).toHaveTextContent('16S2P Scooter');
        const boxes = screen.getAllByRole('checkbox');
        expect(boxes).not.toHaveLength(0);
        for (const box of boxes) expect(box).toHaveAttribute('aria-checked', 'false');
        expect(
            screen.queryByRole('status', { name: 'Друк за замовленням закрито' }),
        ).not.toBeInTheDocument();
    });

    it('says the article is complete while the order has others', async () => {
        const other: BatteryCard = { ...CARD, id: 13, name: 'PRO-4S2P-21700-EVE50E-01' };
        const twoArticles = (madeOfCard: number): StationOrders => {
            const base = ordersWith(CARD, 10, madeOfCard);
            const order = base.orders[0]!;
            return {
                ...base,
                orders: [
                    {
                        ...order,
                        items: [
                            ...order.items,
                            {
                                battery_id: other.id,
                                article: other.name,
                                quantity: 5,
                                made: 0,
                                remaining: 5,
                                battery: other,
                            },
                        ],
                    },
                ],
            };
        };
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(twoArticles(8));
        const client = makeQueryClient();
        const user = userEvent.setup();
        render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        expect(screen.getAllByRole('checkbox')).not.toHaveLength(0);

        // The poll: another table printed the rest of this article.
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(twoArticles(10));
        await client.refetchQueries({ queryKey: productionKeys.stationOrders('asm_1') });

        const notice = await screen.findByRole('status', { name: 'Друк за замовленням закрито' });
        expect(notice).toHaveTextContent(
            'Замовлення № 41: «PRO-3S4P-21700-EVE50E-01» надруковано повністю',
        );
        expect(notice).toHaveTextContent(
            '10 з 10. У цьому замовленні ще є що друкувати - виберіть виріб зі списку.',
        );
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /Далі - поточний виріб/ }),
        ).not.toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /PRO-4S2P-21700-EVE50E-01/ }),
        ).toBeInTheDocument();
    });

    it("takes the server's refusal of a full order as the same event", async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 9));
        vi.spyOn(productionApi, 'createUnits').mockImplementation(() => {
            // Another table printed the last one; the refetch after the refusal reads it.
            vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 10));
            return Promise.reject(
                new ApiError(409, {
                    detail: 'Замовлення № 41 закрито для друку: «PRO-3S4P-21700-EVE50E-01» надруковано повністю - 10 з 10. Потрібно більше - зверніться до керівника зміни або старшого.',
                    code: 'order_item_full',
                }),
            );
        });
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));

        const notice = await screen.findByRole('status', { name: 'Друк за замовленням закрито' });
        expect(notice).toHaveTextContent('Замовлення № 41 закрито для друку');
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        // Refused, so nothing is reported as printed.
        expect(screen.queryByText(/Останні етикетки замовлення/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Передрукувати' })).not.toBeInTheDocument();
    });

    it('a poll that reopens the article clears the notice', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 9));
        vi.spyOn(productionApi, 'createUnits').mockImplementation(() => {
            vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 10));
            return Promise.resolve({ ...run(['0000000017'], CARD), order_id: 41, order_left: 0 });
        });
        const client = makeQueryClient();
        const user = userEvent.setup();
        render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));
        await screen.findByText(/Останні етикетки замовлення № 41/);
        await user.click(screen.getByRole('button', { name: 'Замовлення' }));
        await screen.findByRole('status', { name: 'Друк за замовленням закрито' });

        // A pack went to «Брак»: the next poll reads one left again.
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 9));
        await new Promise((resolve) => setTimeout(resolve, 5));
        await client.refetchQueries({ queryKey: productionKeys.stationOrders('asm_1') });

        await waitFor(() =>
            expect(
                screen.queryByRole('status', { name: 'Друк за замовленням закрито' }),
            ).not.toBeInTheDocument(),
        );
        expect(screen.queryByText(/Більше за цим замовленням не друкуємо/)).not.toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }),
        ).toBeInTheDocument();
    });

    it('a poll that finds the whole order printed raises the same notice', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 8));
        const client = makeQueryClient();
        const user = userEvent.setup();
        render(
            <QueryClientProvider client={client}>
                <AssemblyStation code="asm_1" view={assemblyView()} />
            </QueryClientProvider>,
        );
        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        expect(screen.getAllByRole('checkbox')).not.toHaveLength(0);

        // The poll: another table printed the order's last labels.
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 10));
        await client.refetchQueries({ queryKey: productionKeys.stationOrders('asm_1') });

        const notice = await screen.findByRole('status', { name: 'Друк за замовленням закрито' });
        expect(notice).toHaveTextContent('Замовлення № 41 закрито для друку');
        expect(notice).toHaveTextContent(
            '«PRO-3S4P-21700-EVE50E-01»: надруковано всі 10 шт. Більше за цим замовленням не друкуємо. Потрібно ще - зверніться до керівника зміни або старшого.',
        );
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Далі - поточний виріб заводу: «16S2P Scooter»' }),
        ).toBeInTheDocument();
    });

    it('opens on the articles when every order is printed', async () => {
        const read = vi
            .spyOn(productionApi, 'getStationOrders')
            .mockResolvedValue(ordersWith(CARD, 10, 10));
        renderStation();

        await waitFor(() => expect(read).toHaveBeenCalled());
        expect(await screen.findByRole('button', { name: CURRENT_OFFER })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Назад до замовлень' })).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }),
        ).not.toBeInTheDocument();
    });

    it('asks for the ticks again every time the card opens', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 0));
        const user = userEvent.setup();
        renderStation();

        const item = await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ });
        await user.click(item);
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Ні, інший виріб' }));
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();

        await user.click(item);
        for (const box of screen.getAllByRole('checkbox')) {
            expect(box).toHaveAttribute('aria-checked', 'false');
        }
    });

    it('draws the model and asks about the look when the article has one', async () => {
        const withModel: BatteryCard = {
            ...CARD,
            media: { photo: null, model3d: 'abc123', model3d_thumb: null },
        };
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(withModel, 10, 0));
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));

        const viewer = await screen.findByTestId('model-viewer');
        expect(viewer).toHaveTextContent('/api/v1/catalog/battery/12/model3d?v=abc123');
        // «Р-25g-c»: the confirmation opens the model in the assembly view.
        expect(viewer).toHaveAttribute('data-stage', 'assembly');
        expect(
            screen.getByRole('checkbox', { name: 'Виріб на вигляд як модель' }),
        ).toBeInTheDocument();
    });

    it('offers only the orders when the plant picks by order alone', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue({
            mode: 'order',
            orders: [],
        });
        renderStation();

        expect(
            await screen.findByText('Замовлень у роботі немає - зверніться до бригадира.'),
        ).toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Друк без замовлення' }),
        ).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: '16S2P Scooter' })).not.toBeInTheDocument();
    });

    it('holds a line over the first pack of the run it just printed', async () => {
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue(run(['0000000017', '0000000025']));
        vi.spyOn(productionApi, 'scan').mockImplementation(({ serial }) =>
            Promise.resolve(makeScanResult(serial, 'assembled')),
        );
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '2' } });
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 2 етикетки' }));
        await screen.findByText('№ 25');

        scanBurst('0000000017');
        expect(
            await screen.findByText('Перший виріб партії: звірте з моделлю'),
        ).toBeInTheDocument();

        scanBurst('0000000025');
        await waitFor(() =>
            expect(
                screen.queryByText('Перший виріб партії: звірте з моделлю'),
            ).not.toBeInTheDocument(),
        );
    });

    it('names the article change between two scans and still records the second', async () => {
        const first = makeScanResult('0000000017', 'assembled');
        const second = makeScanResult('0000000025', 'assembled');
        second.unit = { ...second.unit, battery_id: 9, battery_name: '16S2P Scooter' };
        vi.spyOn(productionApi, 'scan').mockResolvedValueOnce(first).mockResolvedValueOnce(second);
        renderStation();

        scanBurst('0000000017');
        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
        expect(screen.queryByText(/Інший виріб, ніж попередній/)).not.toBeInTheDocument();

        scanBurst('0000000025');
        expect(
            await screen.findByText(
                'Інший виріб, ніж попередній: було 13S4P Ebike, зараз 16S2P Scooter',
            ),
        ).toBeInTheDocument();
    });

    // ── «ПГ-1»: the printer that will not print, said whole ─────────────────

    describe('a table printer that is not ready', () => {
        const LONGEST =
            'Принтер столу «Місце Збирання 1_1» не друкує: ПК столу «Збирання 1_1 біля вікна» прибрано з системи 21.11. Покличте адміністратора: Панель → Пристрої → ПК «Збирання 1_1 біля вікна» → «Зареєструвати знову».';
        const notReady: StationView['printer'] = {
            label_uk: 'Принтер столу «Місце Збирання 1_1»',
            own: true,
            state: 'agent_offline',
            detail: LONGEST,
            short: 'Принтер: ПК прибрано з системи',
            last_seen_at: null,
        };

        it('draws the whole sentence in the body, never clamped', async () => {
            renderStation({ printer: notReady });

            const notice = await screen.findByTestId('printer-not-ready');
            expect(notice).toHaveTextContent(LONGEST);
            for (const element of [notice, ...notice.querySelectorAll('*')]) {
                expect(element.className).not.toMatch(
                    /truncate|line-clamp|text-ellipsis|(^|\s)h-\[|max-h-/,
                );
            }
        });

        it('folds to one line on a short screen, and keeps the sentence without one («Р-27t»)', async () => {
            const folded = 'ПК столу прибрано з системи 21.11 - покличте адміністратора';
            renderStation({ printer: { ...notReady, folded } });

            const notice = await screen.findByTestId('printer-not-ready');
            expect(within(notice).getByText(LONGEST)).toHaveClass('st-short:hidden');
            expect(within(notice).getByText(folded)).toHaveClass('hidden', 'st-short:block');
            cleanup();

            renderStation({ printer: notReady });
            const old = await screen.findByTestId('printer-not-ready');
            expect(within(old).getByText(LONGEST)).not.toHaveClass('st-short:hidden');
            expect(old).not.toHaveClass('st-short:group-has-data-[printer-folded]/station:hidden');
        });

        it('keeps the print button pressable, so the first press after the repair prints', async () => {
            const createUnits = vi
                .spyOn(productionApi, 'createUnits')
                .mockResolvedValue(run(['0000000017']));
            const user = userEvent.setup();
            renderStation({ printer: notReady });

            await user.click(await screen.findByRole('button', { name: '13S4P Ebike' }));
            fireEvent.change(screen.getByLabelText('Кількість етикеток'), {
                target: { value: '1' },
            });
            await tickAll(user);
            const print = screen.getByRole('button', { name: 'Друкувати 1 етикетку' });
            expect(print).toBeEnabled();
            await user.click(print);

            expect(createUnits).toHaveBeenCalled();
        });

        it('says the refusal once when it is the sentence the body already draws', async () => {
            vi.spyOn(productionApi, 'createUnits').mockRejectedValue(
                new ApiError(503, { detail: LONGEST }),
            );
            const user = userEvent.setup();
            renderStation({ printer: notReady });

            await user.click(await screen.findByRole('button', { name: '13S4P Ebike' }));
            fireEvent.change(screen.getByLabelText('Кількість етикеток'), {
                target: { value: '1' },
            });
            await tickAll(user);
            await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));

            await waitFor(() => expect(productionApi.createUnits).toHaveBeenCalled());
            expect(screen.getAllByText(LONGEST)).toHaveLength(1);
        });

        it('draws nothing for a printer that is ready', async () => {
            renderStation({
                printer: { ...notReady, state: 'ok', detail: null, short: null },
            });

            await screen.findByRole('button', { name: '13S4P Ebike' });
            expect(screen.queryByTestId('printer-not-ready')).toBeNull();
        });
    });
});

// ── «ДР-6» (P-169): «Передрукувати» reads the server ─────────────────────────

/** 09:41 in Kyiv on 28.11 (UTC+2 in November). */
const MORNING = '2026-11-28T07:41:00Z';

function labelsAnswer(over: Partial<TableLabels> = {}): TableLabels {
    return {
        open: {
            runs: [
                {
                    run_id: 70,
                    printed_at: MORNING,
                    product: 'PRO-TEST-7',
                    order_id: 12,
                    paper: 3,
                    open: 2,
                    serials: ['0000000421', '0000000422'],
                },
                {
                    run_id: 69,
                    printed_at: '2026-11-27T13:05:00Z',
                    product: 'PRO-TEST-9',
                    order_id: null,
                    paper: 1,
                    open: 1,
                    serials: ['0000000399'],
                },
            ],
            shown: 3,
            total: 3,
            limit: 200,
        },
        scanned: 1,
        history: null,
        ...over,
    };
}

function scannedRow(serial: string, over: Partial<TableLabelRow> = {}): TableLabelRow {
    return {
        serial,
        current_stage: 'assembled',
        assembled_at: '2026-11-28T08:02:00Z',
        product: 'PRO-TEST-7',
        printed_at: MORNING,
        printed_table: 'Збірка 1',
        here: true,
        steps: [{ stage: 'assembled', at: '2026-11-28T08:02:00Z', table: 'Збірка 2' }],
        ...over,
    };
}

const NBSP = ' ';

describe('AssemblyStation «Передрукувати» from the server («ДР-6»)', () => {
    beforeEach(() => {
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue(BATTERIES);
        vi.spyOn(productionApi, 'getUnitStates').mockImplementation((serials) =>
            Promise.resolve(unscanned(serials)),
        );
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(NO_ORDERS);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
        window.localStorage.clear();
    });

    async function openPane(user: ReturnType<typeof userEvent.setup>) {
        await user.click(await screen.findByRole('button', { name: 'Передрукувати' }));
    }

    it('draws the table’s paper after a reload, run by run, with nothing printed on this page', async () => {
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue(labelsAnswer());
        const user = userEvent.setup();
        renderStation();

        await openPane(user);

        expect(
            await screen.findByRole('heading', {
                name: '28.11 о 09:41 · PRO-TEST-7 · Замовлення № 12 · не відскановано 2 із 3',
            }),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('heading', {
                name: '27.11 о 15:05 · PRO-TEST-9 · без замовлення · не відскановано 1 із 1',
            }),
        ).toBeInTheDocument();
        for (const n of ['421', '422', '399']) {
            expect(
                screen.getByRole('button', { name: `Передрукувати №${NBSP}${n}` }),
            ).toBeInTheDocument();
        }
        expect(productionApi.getTableLabels).toHaveBeenCalledWith('asm_1', 0);
    });

    it('takes a scanned label off the paper when the read after the scan comes back', async () => {
        const labels = vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue(labelsAnswer());
        vi.spyOn(productionApi, 'scan').mockResolvedValue(
            makeScanResult('0000000421', 'assembled'),
        );
        const user = userEvent.setup();
        renderStation();
        await openPane(user);
        await screen.findByRole('button', { name: `Передрукувати №${NBSP}421` });

        const first = labelsAnswer().open!.runs;
        labels.mockResolvedValue(
            labelsAnswer({
                open: {
                    runs: [{ ...first[0]!, open: 1, serials: ['0000000422'] }, first[1]!],
                    shown: 2,
                    total: 2,
                    limit: 200,
                },
                scanned: 2,
            }),
        );
        const calls = labels.mock.calls.length;
        scanBurst('0000000421');
        await waitFor(() => expect(labels.mock.calls.length).toBeGreaterThan(calls));

        await openPane(user);
        expect(
            await screen.findByRole('heading', { name: /не відскановано 1 із 3/ }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: `Передрукувати №${NBSP}421` })).toBeNull();
        expect(
            screen.getByRole('button', { name: 'Відскановані наклейки · 2' }),
        ).toBeInTheDocument();
    });

    it('says every label is scanned when no paper is left, and keeps the toggle', async () => {
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue(
            labelsAnswer({ open: { runs: [], shown: 0, total: 0, limit: 200 }, scanned: 4 }),
        );
        const user = userEvent.setup();
        renderStation();

        await openPane(user);

        expect(
            await screen.findByText('Усі надруковані наклейки відскановано.'),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Відскановані наклейки · 4' }),
        ).toBeInTheDocument();
    });

    it('stands no toggle for a table that printed nothing', async () => {
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue(
            labelsAnswer({ open: { runs: [], shown: 0, total: 0, limit: 200 }, scanned: 0 }),
        );
        renderStation();

        await waitFor(() => expect(productionApi.getTableLabels).toHaveBeenCalled());
        await screen.findByRole('button', { name: 'Замовлення' });
        expect(screen.queryByRole('button', { name: 'Передрукувати' })).toBeNull();
    });

    it('says the cap when more than two hundred labels are open', async () => {
        const answer = labelsAnswer();
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue({
            ...answer,
            open: { ...answer.open!, shown: 200, total: 340 },
        });
        const user = userEvent.setup();
        renderStation();

        await openPane(user);

        expect(await screen.findByText('Показано 200 з 340 - найновіші')).toBeInTheDocument();
    });

    it('reads the scanned fold on opening; a row opens on its steps and one reprint', async () => {
        const labels = vi
            .spyOn(productionApi, 'getTableLabels')
            .mockImplementation((_code, history) =>
                Promise.resolve(
                    history === 0
                        ? labelsAnswer()
                        : labelsAnswer({
                              history: { rows: [scannedRow('0000000400')], more: false },
                          }),
                ),
            );
        const refusal = 'Етикетку № 400 списано - друкувати її не можна.';
        vi.spyOn(productionApi, 'reprint').mockRejectedValue(
            new ApiError(409, { detail: refusal }),
        );
        const user = userEvent.setup();
        renderStation();
        await openPane(user);

        await user.click(await screen.findByRole('button', { name: 'Відскановані наклейки · 1' }));
        expect(labels).toHaveBeenLastCalledWith('asm_1', 50);
        const row = await screen.findByRole('button', { name: new RegExp(`№${NBSP}400`) });
        // A scanned label carries no button of its own until it is opened.
        const again = `Надрукувати цю наклейку ще раз №${NBSP}400`;
        expect(screen.queryByRole('button', { name: again })).toBeNull();

        await user.click(row);
        expect(screen.getByText('Надруковано · 28.11 о 09:41 · Збірка 1')).toBeInTheDocument();
        expect(screen.getByText('Зібрано · 28.11 о 10:02 · Збірка 2')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: again }));

        expect(productionApi.reprint).toHaveBeenCalledWith('0000000400', 'asm_1');
        expect(await screen.findByRole('alert')).toHaveTextContent(refusal);
    });

    it('searches the plant from three digits and names where a label was printed', async () => {
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue(labelsAnswer());
        const search = vi.spyOn(productionApi, 'searchTableLabels').mockResolvedValue({
            digits: '318',
            rows: [
                scannedRow('0000063181', { current_stage: 'printed', assembled_at: null }),
                scannedRow('0000013180', { printed_table: 'Збірка 4', here: false }),
            ],
        });
        const user = userEvent.setup();
        renderStation();
        await openPane(user);

        const field = await screen.findByLabelText('Номер наклейки');
        await user.type(field, '31');
        expect(search).not.toHaveBeenCalled();
        await user.type(field, '8');

        expect(search).toHaveBeenCalledWith('asm_1', '318');
        expect(await screen.findByText('надруковано на «Збірка 4» 28.11')).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: `Передрукувати №${NBSP}63181` }),
        ).toBeInTheDocument();
    });

    it('keeps a scan a scan while the search field holds the focus', async () => {
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue(labelsAnswer());
        const scan = vi
            .spyOn(productionApi, 'scan')
            .mockResolvedValue(makeScanResult('0000000421', 'assembled'));
        const search = vi.spyOn(productionApi, 'searchTableLabels');
        const user = userEvent.setup();
        renderStation();
        await openPane(user);
        const field = await screen.findByLabelText('Номер наклейки');
        field.focus();

        scanBurst('0000000421', field);

        await waitFor(() => expect(scan).toHaveBeenCalled());
        expect(search).not.toHaveBeenCalled();
    });

    it('falls back to the page’s last run when the answer has none of the new parts', async () => {
        // F7: an older server answers 200 without `open`.
        vi.spyOn(productionApi, 'getTableLabels').mockResolvedValue({});
        vi.spyOn(productionApi, 'createUnits').mockResolvedValue(run(['0000000017']));
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: CURRENT_OFFER }));
        await tickAll(user);
        await user.click(screen.getByRole('button', { name: 'Друкувати 1 етикетку' }));

        expect(
            await screen.findByRole('button', { name: `Передрукувати №${NBSP}17` }),
        ).toBeInTheDocument();
        expect(screen.getByText('Не відскановано')).toBeInTheDocument();
    });
});
