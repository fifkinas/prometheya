import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type BatteryCard,
    type CreateUnitsResult,
    type StationBattery,
    type StationOrders,
    type StationView,
    type UnitState,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import AssemblyStation from './AssemblyStation';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import { resetOutboxForTests } from './scanOutbox';

// «СК-20»: jsdom has no IndexedDB; the outbox keeps its rows in a map here.
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());

/** «СК-20»: every scan carries its beep's record. */
const CLOCK = {
    client_id: expect.any(String) as unknown,
    scanned_at: expect.any(String) as unknown,
    sent_at: expect.any(String) as unknown,
};

afterEach(() => resetOutboxForTests());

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
const NOTHING_PICKED = 'Оберіть виріб — нічого не вибрано';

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
        await userEvent.click(await screen.findByRole('button', { name: 'За замовленням' }));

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

        expect(screen.getByRole('checkbox', { name: 'Виріб — 13S4P Ebike' })).toBeInTheDocument();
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
        expect(screen.getByRole('checkbox', { name: 'Виріб — 16S2P Scooter' })).toBeInTheDocument();

        rerender(
            <QueryClientProvider client={client}>
                <AssemblyStation
                    code="asm_1"
                    view={assemblyView({ today: { ...assemblyView().today, assembled: 3 } })}
                />
            </QueryClientProvider>,
        );

        expect(screen.getByRole('checkbox', { name: 'Виріб — 16S2P Scooter' })).toBeInTheDocument();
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
        await user.click(screen.getByRole('checkbox', { name: 'Виріб — 13S4P Ebike' }));
        await user.click(screen.getByRole('button', { name: 'Друкувати 3 етикетки' }));

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 7,
            quantity: 3,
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
            expected_worker_id: 51,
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
            'Комірки на столі — EVE50E',
            'Холдер — 3S4P, 12 комірок',
        ]);
        expect(screen.getByText('Моделі й фото цього виробу ще немає.')).toBeInTheDocument();
        // The quantity opens on what the order still needs.
        expect(screen.getByLabelText('Кількість етикеток')).toHaveValue('7');

        const print = screen.getByRole('button', { name: 'Друкувати 7 етикеток' });
        expect(print).toBeDisabled();
        expect(screen.getByText('Підтвердіть 2 пункти вище')).toBeInTheDocument();
        await user.click(screen.getByRole('checkbox', { name: 'Комірки на столі — EVE50E' }));
        expect(screen.getByText('Підтвердіть 1 пункт вище')).toBeInTheDocument();
        await user.click(screen.getByRole('checkbox', { name: 'Холдер — 3S4P, 12 комірок' }));
        expect(print).toBeEnabled();
        await user.click(print);

        expect(createUnits).toHaveBeenCalledWith({
            workplace_code: 'asm_1',
            battery_id: 12,
            quantity: 7,
            order_id: 41,
        });
    });

    it('allows a run over the order and says what the spares are for', async () => {
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue(ordersWith(CARD, 10, 8));
        const user = userEvent.setup();
        renderStation();

        await user.click(await screen.findByRole('button', { name: /PRO-3S4P-21700-EVE50E-01/ }));
        fireEvent.change(screen.getByLabelText('Кількість етикеток'), { target: { value: '5' } });

        expect(screen.getByText('3 понад замовлення — на брак')).toBeInTheDocument();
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
            await screen.findByText('Замовлень у роботі немає — зверніться до бригадира.'),
        ).toBeInTheDocument();
        expect(screen.queryByRole('tab', { name: 'За виробом' })).not.toBeInTheDocument();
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
});
