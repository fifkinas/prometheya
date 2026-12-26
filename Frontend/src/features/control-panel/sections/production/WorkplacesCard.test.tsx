import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { devicesApi } from '@/api/devices.api';
import { foremanApi } from '@/api/foreman.api';
import { ApiError } from '@/api/client';
import {
    productionApi,
    type BindResult,
    type SeatablePerson,
    type TableWithDevices,
    type Workplace,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { CODE_UNTIL_FIRST_ON } from '@/features/hall/TableInspector';
import ProductionPanel from './ProductionPanel';
import {
    DAY,
    emptyDashboard,
    emptyDiscarded,
    emptyErasable,
    emptyErased,
    emptyPrinted,
} from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getDashboard: vi.fn(),
            getWorkplaces: vi.fn(),
            getTableDevices: vi.fn(),
            createWorkplace: vi.fn(),
            updateWorkplace: vi.fn(),
            placeWorkplace: vi.fn(),
            removeWorkplace: vi.fn(),
            switchOnForSticker: vi.fn(),
            getSettings: vi.fn(),
            setCurrentBattery: vi.fn(),
            getTablePrinters: vi.fn(),
            getPostOptions: vi.fn(),
            getPrinted: vi.fn(),
            getDiscarded: vi.fn(),
            getErased: vi.fn(),
            getErasable: vi.fn(),
            getSeatable: vi.fn(),
            seat: vi.fn(),
            releaseTable: vi.fn(),
            setIdleThreshold: vi.fn(),
            setPickMode: vi.fn(),
        },
    };
});
vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return { ...actual, devicesApi: { ...actual.devicesApi, getDevices: vi.fn() } };
});
vi.mock('@/api/foreman.api', () => ({ foremanApi: { getActiveBatteries: vi.fn() } }));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn(() => false) }));

function renderPanel(canManage: boolean, canErase = false, canManageDevices = false) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    return render(
        <ProductionPanel
            attDate={DAY}
            canManage={canManage}
            canErase={canErase}
            canManageDevices={canManageDevices}
        />,
        { wrapper },
    );
}

const WELD_ROW: WorkplaceWithBinding = {
    id: 1,
    code: 'weld_1',
    station_kind: 'welding',
    label_uk: 'Зварювання 1',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
    binding: {
        seat_id: 1004,
        worker_id: 4,
        full_name: 'Коваль Марія',
        post_label: 'Зварник',
        photo_version: null,
        bound_at: '2026-09-11T05:02:00Z',
    },
    printer_id: null,
    printer_label: null,
};

const ZONE_S = {
    id: 'zone-s',
    label: 'Пайка',
    letter: 's',
    stage: 'soldering' as const,
    suggested_code: 's1_4',
    suggested_label: 'Пайка 1_4',
};

/** What the devices read says about a table: on the scheme, in no zone, nothing on it. */
function factsOf(
    table: Pick<Workplace, 'id' | 'code' | 'label_uk' | 'station_kind' | 'is_active'>,
    over: Partial<TableWithDevices> = {},
): TableWithDevices {
    return {
        id: table.id,
        code: table.code,
        label_uk: table.label_uk,
        station_kind: table.station_kind,
        is_active: table.is_active,
        on_scheme: true,
        zone: null,
        held: false,
        devices: [],
        printer: null,
        refusals: { tablet: null, pc: null },
        here: {
            tablet: 'Планшет уже стоїть за цим столом.',
            pc: 'ПК уже стоїть за цим столом.',
        },
        ...over,
    };
}

/** The list of tables and the devices read, answered together. */
function tablesAre(rows: WorkplaceWithBinding[], facts?: TableWithDevices[]) {
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue(rows);
    vi.mocked(productionApi.getTableDevices).mockResolvedValue({
        zones: [ZONE_S],
        tables: facts ?? rows.map((row) => factsOf(row)),
    });
}

const row = (over: Partial<WorkplaceWithBinding>): WorkplaceWithBinding => ({
    ...WELD_ROW,
    binding: null,
    ...over,
});

/** «Столи», then the card of one table, opened by its code. */
async function openTable(code: string, label: string) {
    await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
    await userEvent.click(await screen.findByRole('button', { name: `Відкрити стіл ${code}` }));
    const card = await screen.findByRole('dialog', { name: `Стіл «${label}»` });
    // The card reads the table itself; it is ready once its stage field is.
    await within(card).findByLabelText('Етап');
    return card;
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard());
    vi.mocked(productionApi.getSettings).mockResolvedValue({ current_battery: null });
    vi.mocked(foremanApi.getActiveBatteries).mockResolvedValue([]);
    // The «Столи» tab also carries the printed card and the label bin; this
    // file is about neither, so they are answered with empty days rather
    // than left to reach the network.
    vi.mocked(productionApi.getPrinted).mockResolvedValue(emptyPrinted());
    vi.mocked(productionApi.getDiscarded).mockResolvedValue(emptyDiscarded());
    vi.mocked(productionApi.getErased).mockResolvedValue(emptyErased());
    vi.mocked(productionApi.getErasable).mockResolvedValue(emptyErasable());
    vi.mocked(productionApi.getTablePrinters).mockResolvedValue({
        printers: [
            { id: 4, label_uk: 'Принтер столу «Складання 1»', is_active: true },
            { id: 9, label_uk: 'Принтер столу «Складання 2»', is_active: false },
        ],
        fallback_label: 'Принтер цеху',
    });
    vi.mocked(productionApi.getPostOptions).mockResolvedValue([
        { code: 'welder', label_uk: 'Зварник', is_trainee: false, trade: 'welder' },
        { code: 'solderer', label_uk: 'Паяльщик', is_trainee: false, trade: 'solderer' },
        {
            code: 'connector_solderer',
            label_uk: 'Паяльщик конекторів',
            is_trainee: false,
            trade: 'solderer',
        },
        { code: 'packer', label_uk: 'Пакувальник', is_trainee: false, trade: null },
    ]);
    vi.mocked(devicesApi.getDevices).mockResolvedValue({
        server: { printers: [], attached_unbound: [] },
        pcs: [],
        cards_without_pc: [],
        tablets: [],
        pages: null,
    });
    tablesAre([WELD_ROW]);
    vi.mocked(productionApi.createWorkplace).mockResolvedValue({
        id: 2,
        code: 's1_4',
        station_kind: 'soldering',
        label_uk: 'Пайка 1_4',
        is_active: false,
        first_on_at: null,
        can_delete: true,
        allowed_posts: null,
        item: null,
        hall: {
            key: 'hall',
            version: 1,
            items: [],
            updated_by_name: null,
            updated_at: null,
        },
        notice: null,
    });
});

describe('WorkplacesCard, the list («Я-20» D4)', () => {
    it('is not there without manage_production', async () => {
        renderPanel(false);

        await waitFor(() => expect(productionApi.getDashboard).toHaveBeenCalled());
        expect(screen.queryByRole('tab', { name: 'Столи' })).not.toBeInTheDocument();
        expect(productionApi.getWorkplaces).not.toHaveBeenCalled();
    });

    it('lists the tables with who holds each and links the QR sheet', async () => {
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(await screen.findByText('Зварювання 1')).toBeInTheDocument();
        expect(screen.getByText('Коваль Марія')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити аркуш QR-кодів' })).toHaveAttribute(
            'href',
            expect.stringMatching(/^\/api\/v1\/production\/workplaces\/qr-sheet\.png/),
        );
    });

    it('stands the tables in the scheme’s order, a1_2 before a1_10, with zone, stage and devices', async () => {
        const rows = [
            row({ id: 10, code: 'a1_10', label_uk: 'Складання 1_10', station_kind: 'assembly' }),
            row({ id: 2, code: 'a1_2', label_uk: 'Складання 1_2', station_kind: 'assembly' }),
        ];
        const zone = { id: 'zone-a', label: 'Складання' };
        tablesAre(rows, [
            factsOf(rows[1]!, {
                zone,
                devices: [
                    {
                        kind: 'tablet',
                        id: '3',
                        name: 'Планшет 3',
                        state: 'online',
                        seen_at: null,
                        battery: 80,
                        plugged: true,
                    },
                ],
            }),
            factsOf(rows[0]!, { zone }),
        ]);
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const codes = await screen.findAllByRole('button', { name: /^Відкрити стіл / });
        expect(codes.map((button) => button.textContent)).toEqual(['a1_2', 'a1_10']);
        const first = codes[0]!.closest('tr')!;
        expect(first).toHaveTextContent('Складання');
        expect(first).toHaveTextContent('Збірка');
        expect(first).toHaveTextContent('Планшет 3');
    });

    it('finds a table by its name typed together, «пайка13», and by its code, «s13»', async () => {
        tablesAre([
            row({ id: 3, code: 's1_3', label_uk: 'Пайка 1_3', station_kind: 'soldering' }),
            row({ id: 4, code: 'w1_1', label_uk: 'Зварка 1_1' }),
        ]);
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await screen.findByText('Пайка 1_3');

        await userEvent.type(screen.getByLabelText('Пошук'), 'пайка13');
        expect(screen.getByText('Пайка 1_3')).toBeInTheDocument();
        expect(screen.queryByText('Зварка 1_1')).not.toBeInTheDocument();

        await userEvent.clear(screen.getByLabelText('Пошук'));
        await userEvent.type(screen.getByLabelText('Пошук'), 's13');
        expect(screen.getByText('Пайка 1_3')).toBeInTheDocument();
        expect(screen.queryByText('Зварка 1_1')).not.toBeInTheDocument();
    });

    it('adds a table with the quick form, the zone’s code and name already in it', async () => {
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await screen.findByText('Зварювання 1');

        await userEvent.click(screen.getByRole('button', { name: 'Додати стіл' }));
        expect(await screen.findByLabelText('Код столу')).toHaveValue('s1_4');
        expect(screen.getByLabelText('Назва')).toHaveValue('Пайка 1_4');
        await userEvent.click(screen.getByRole('button', { name: 'Створити стіл' }));

        await waitFor(() =>
            expect(productionApi.createWorkplace).toHaveBeenCalledWith({
                zone_item_id: 'zone-s',
                code: 's1_4',
                label_uk: 'Пайка 1_4',
                station_kind: 'soldering',
            }),
        );
        expect(
            await screen.findByText('Стіл «Пайка 1_4» (s1_4) створено вимкненим.'),
        ).toBeInTheDocument();
    });

    it('splits the sheet into pages once the shop outgrows one', async () => {
        // 36 tables that scan and one switched off: 35 cards on the first
        // sheet, one on the second, and the dead table on neither — so it
        // cannot add a page either.
        tablesAre(
            Array.from({ length: 37 }, (_, index) =>
                row({
                    id: index + 1,
                    code: `t_${index}`,
                    label_uk: `Стіл ${index + 1}`,
                    is_active: index < 36,
                }),
            ),
        );
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(await screen.findByRole('link', { name: 'Аркуш 1 з 2' })).toHaveAttribute(
            'href',
            expect.stringContaining('page=1'),
        );
        expect(screen.getByRole('link', { name: 'Аркуш 2 з 2' })).toHaveAttribute(
            'href',
            expect.stringContaining('page=2'),
        );
        expect(
            screen.queryByRole('link', { name: 'Відкрити аркуш QR-кодів' }),
        ).not.toBeInTheDocument();
    });

    it('keeps the tables off the scheme under «Прибрані» and returns one into a zone', async () => {
        const away = row({ id: 6, code: 's9_60', label_uk: 'Стіл s9_60', is_active: false });
        tablesAre([WELD_ROW, away], [factsOf(WELD_ROW), factsOf(away, { on_scheme: false })]);
        vi.mocked(productionApi.placeWorkplace).mockResolvedValue({
            item: {
                id: 'table-6',
                kind: 'workplace',
                x: 0,
                y: 0,
                w: 80,
                h: 40,
                z: 0,
                payload: { workplace_id: 6 },
            },
            hall: { key: 'hall', version: 4, items: [], updated_by_name: null, updated_at: null },
            notice: null,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const group = await screen.findByRole('region', { name: 'Прибрані' });
        expect(within(group).getByText('Стіл s9_60')).toBeInTheDocument();
        expect(within(group).queryByText('Зварювання 1')).not.toBeInTheDocument();

        await userEvent.click(within(group).getByRole('button', { name: 'Повернути на схему' }));
        expect(within(group).getByLabelText('Зона для столу s9_60')).toHaveValue('zone-s');
        await userEvent.click(within(group).getByRole('button', { name: 'Поставити в зону' }));

        await waitFor(() =>
            expect(productionApi.placeWorkplace).toHaveBeenCalledWith(6, {
                zone_item_id: 'zone-s',
            }),
        );
    });
});

describe('WorkplacesCard, the table’s card («Я-20» D3)', () => {
    it('names the occupant before it switches a busy table off', async () => {
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        await userEvent.click(within(card).getByRole('button', { name: 'Вимкнути стіл' }));

        // Since «О-4» the switch-off releases the occupant and ends his station
        // session, and flipping it back on does not seat him again -- so the
        // question is asked before the request, not after it.
        const question = await screen.findByRole('dialog', { name: /Вимкнути стіл «/ });
        expect(question).toHaveTextContent('Коваль Марія втратить це місце');
        expect(question).toHaveTextContent('Увімкнення столу назад його не поверне');
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Вимкнути стіл' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, { is_active: false }),
        );
    });

    it('switches an empty table on without asking anything', async () => {
        tablesAre([row({ id: 3, code: 'sold_2', label_uk: 'Паяння 2', is_active: false })]);
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue(
            row({ id: 3, code: 'sold_2', label_uk: 'Паяння 2' }),
        );
        renderPanel(true);
        const card = await openTable('sold_2', 'Паяння 2');

        await userEvent.click(within(card).getByRole('button', { name: 'Увімкнути стіл' }));

        expect(screen.queryByRole('dialog', { name: /Вимкнути/ })).not.toBeInTheDocument();
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(3, { is_active: true }),
        );
    });

    it('lets the code change before the first switch-on, and only the name after', async () => {
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue(row({ code: 'w1_1' }));
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        const code = within(card).getByLabelText('Код столу');
        expect(within(card).getByText(new RegExp(CODE_UNTIL_FIRST_ON))).toBeInTheDocument();
        await userEvent.clear(code);
        await userEvent.type(code, 'W1_1');
        await userEvent.click(within(card).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, { code: 'w1_1' }),
        );
    });

    it('reads the code of a table that has worked, with no field to change it', async () => {
        tablesAre([{ ...WELD_ROW, first_on_at: '2026-11-20T06:00:00Z' }]);
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        expect(within(card).queryByLabelText('Код столу')).not.toBeInTheDocument();
        expect(within(card).queryByText(new RegExp(CODE_UNTIL_FIRST_ON))).not.toBeInTheDocument();
        expect(within(card).getByLabelText('Назва')).toHaveValue('Зварювання 1');
    });

    it('offers «Видалити стіл» to a table that never worked and «Прибрати зі схеми» to one that did', async () => {
        tablesAre([row({ can_delete: true })]);
        vi.mocked(productionApi.removeWorkplace).mockResolvedValue({
            deleted: true,
            hall: { key: 'hall', version: 5, items: [], updated_by_name: null, updated_at: null },
        });
        const { unmount } = renderPanel(true);
        let card = await openTable('weld_1', 'Зварювання 1');

        expect(within(card).queryByRole('button', { name: 'Прибрати зі схеми' })).toBeNull();
        await userEvent.click(within(card).getByRole('button', { name: 'Видалити стіл' }));
        const question = await screen.findByRole('dialog', { name: /Видалити стіл «/ });
        expect(question).toHaveTextContent('код weld_1 звільниться');
        await userEvent.click(within(question).getByRole('button', { name: 'Видалити стіл' }));
        await waitFor(() => expect(productionApi.removeWorkplace).toHaveBeenCalledWith(1));
        unmount();

        tablesAre([row({ can_delete: false })]);
        renderPanel(true);
        card = await openTable('weld_1', 'Зварювання 1');
        expect(within(card).queryByRole('button', { name: 'Видалити стіл' })).toBeNull();
        expect(within(card).getByRole('button', { name: 'Прибрати зі схеми' })).toBeInTheDocument();
    });

    it('shows the devices on the table, and offers to put one only with manage_devices', async () => {
        tablesAre(
            [WELD_ROW],
            [
                factsOf(WELD_ROW, {
                    devices: [
                        {
                            kind: 'tablet',
                            id: '3',
                            name: 'Планшет 3',
                            state: 'online',
                            seen_at: null,
                            battery: 64,
                            plugged: false,
                        },
                    ],
                }),
            ],
        );
        const { unmount } = renderPanel(true, false, false);
        let card = await openTable('weld_1', 'Зварювання 1');

        const section = within(card).getByRole('region', { name: 'Пристрої на столі' });
        expect(await within(section).findByText('Планшет 3')).toBeInTheDocument();
        expect(within(section).getByText("на зв'язку")).toBeInTheDocument();
        expect(within(section).getByText('заряд 64 %')).toBeInTheDocument();
        expect(within(section).queryByLabelText('Поставити пристрій…')).toBeNull();
        unmount();

        renderPanel(true, false, true);
        card = await openTable('weld_1', 'Зварювання 1');
        expect(
            await within(card).findByRole('combobox', { name: 'Поставити пристрій…' }),
        ).toBeInTheDocument();
    });

    it('says a printer on a revoked PC cannot print, whatever its own card says', async () => {
        const asm = row({
            id: 7,
            code: 'asm_1',
            station_kind: 'assembly',
            label_uk: 'Складання 1',
            printer_id: 4,
            printer_label: 'Принтер столу «Складання 1»',
        });
        tablesAre(
            [asm],
            [
                factsOf(asm, {
                    printer: {
                        id: 4,
                        label_uk: 'Принтер столу «Складання 1»',
                        is_active: true,
                        state: 'revoked',
                        seen_at: null,
                    },
                }),
            ],
        );
        renderPanel(true);
        const card = await openTable('asm_1', 'Складання 1');

        const printer = within(card).getByRole('region', { name: 'Принтер' });
        expect(
            await within(printer).findByText('ПК відкликано, принтер недоступний'),
        ).toBeInTheDocument();
    });
});

/**
 * Where a table's labels come out, and the sticker that names the table («М»).
 *
 * A table with a machine of its own prints an arm's length from the person, a
 * table without one prints in the server room. Emptying the field does not
 * read as what it does — the labels do not stop, they move — so that one
 * direction asks first and names the machine that would print instead.
 */
describe('WorkplacesCard pointing a table at a printer', () => {
    async function withAnAssemblyTable(printerId: number | null = 4) {
        const asm = row({
            id: 7,
            code: 'asm_1',
            station_kind: 'assembly',
            label_uk: 'Складання 1',
            printer_id: printerId,
            printer_label: printerId === null ? null : 'Принтер столу «Складання 1»',
        });
        tablesAre([WELD_ROW, asm]);
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue(asm);
        renderPanel(true);
        const card = await openTable('asm_1', 'Складання 1');
        const select = within(card).getByLabelText('Принтер столу');
        await waitFor(() => expect(select).toBeEnabled());
        return select;
    }

    it('offers the machines to a table that mints labels and to no other', async () => {
        const select = await withAnAssemblyTable();

        expect(select).toHaveValue('4');
        // A switched-off machine is still listed and says so: a table pointed
        // at one must not silently lose its pointer on this screen.
        expect(
            screen.getByRole('option', { name: 'Принтер столу «Складання 2» (вимкнений)' }),
        ).toBeInTheDocument();
    });

    it('has no printer section on a table that does not mint labels', async () => {
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        expect(within(card).queryByRole('region', { name: 'Принтер' })).toBeNull();
    });

    it('moves a table to another machine without asking — walking to it is the undo', async () => {
        const select = await withAnAssemblyTable();

        await userEvent.selectOptions(select, '9');

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(7, { printer_id: 9 }),
        );
        expect(screen.queryByRole('dialog', { name: /Зняти принтер/ })).toBeNull();
    });

    it('asks before taking the machine away, and names where the paper would come out', async () => {
        const select = await withAnAssemblyTable();

        await userEvent.selectOptions(select, '');

        const dialog = await screen.findByRole('dialog', { name: /Зняти принтер зі столу/ });
        expect(dialog).toHaveTextContent(
            'Етикетки столу «Складання 1» друкуватиме «Принтер цеху» у серверній',
        );
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Зняти принтер' }));
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(7, { printer_id: null }),
        );
    });

    it('does not ask a table that never had a machine of its own', async () => {
        const select = await withAnAssemblyTable(null);

        await userEvent.selectOptions(select, '4');

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(7, { printer_id: 4 }),
        );
        expect(screen.queryByRole('dialog', { name: /Зняти принтер/ })).toBeNull();
    });
});

describe('WorkplacesCard, the table’s sticker («Я-19» D2)', () => {
    const tab = () => {
        const opened = { location: { href: '' }, opener: {}, close: vi.fn() };
        vi.spyOn(window, 'open').mockReturnValue(opened as unknown as Window);
        return opened;
    };
    afterEach(() => vi.mocked(window.open).mockRestore());

    it('opens the sticker of a table that is on', async () => {
        const opened = tab();
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        await userEvent.click(within(card).getByRole('button', { name: 'Наклейка столу' }));

        await waitFor(() =>
            expect(opened.location.href).toBe('/api/v1/production/workplaces/1/qr.png'),
        );
        expect(productionApi.switchOnForSticker).not.toHaveBeenCalled();
    });

    it('switches a table that is off on first, and says so on the button', async () => {
        const opened = tab();
        tablesAre([row({ id: 8, code: 'weld_9', label_uk: 'Зварювання 9', is_active: false })]);
        vi.mocked(productionApi.switchOnForSticker).mockResolvedValue(
            row({ id: 8, code: 'weld_9', label_uk: 'Зварювання 9' }),
        );
        renderPanel(true);
        const card = await openTable('weld_9', 'Зварювання 9');

        await userEvent.click(
            within(card).getByRole('button', { name: 'Увімкнути стіл і надрукувати наклейку' }),
        );

        await waitFor(() => expect(productionApi.switchOnForSticker).toHaveBeenCalledWith(8));
        await waitFor(() =>
            expect(opened.location.href).toBe('/api/v1/production/workplaces/8/qr.png'),
        );
    });
});

describe('WorkplacesCard, who works at a table', () => {
    /** Open «Хто працює» from the card of the welding table the beforeEach block sets up. */
    async function openAccess() {
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');
        await userEvent.click(within(card).getByRole('button', { name: 'Змінити' }));
        return screen.findByRole('dialog', { name: /Хто працює за столом/ });
    }

    it('says a table nobody narrowed is open to everyone', async () => {
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        expect(within(card).getByText('Будь-хто')).toBeInTheDocument();
    });

    it('ticks what the server calls that trade, not a list written here', async () => {
        // The dictionary answers who is a solderer, so the preset reaches both
        // solderer posts and neither the welder nor the packer.
        const dialog = await openAccess();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Паяльщики' }));

        expect(within(dialog).getByLabelText('Паяльщик')).toBeChecked();
        expect(within(dialog).getByLabelText('Паяльщик конекторів')).toBeChecked();
        expect(within(dialog).getByLabelText('Зварник')).not.toBeChecked();
        expect(within(dialog).getByLabelText('Пакувальник')).not.toBeChecked();
    });

    it('saves the ticked posts in the dictionary order, and says so afterwards', async () => {
        const dialog = await openAccess();
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            ...WELD_ROW,
            allowed_posts: ['welder', 'packer'],
        });

        // Ticked last, listed first: the row is read on two screens, and one
        // that reshuffles itself between edits reads as a different rule.
        await userEvent.click(within(dialog).getByLabelText('Пакувальник'));
        await userEvent.click(within(dialog).getByLabelText('Зварник'));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['welder', 'packer'],
            }),
        );
        expect(
            await screen.findByText('За столом «Зварювання 1» працюють: Зварник, Пакувальник.'),
        ).toBeInTheDocument();
    });

    it('asks before shutting out the person standing at the table', async () => {
        // «Коваль Марія» holds weld_1 as a «Зварник»; a solderers-only list
        // takes their next binding, and the panel cannot see them standing there.
        const dialog = await openAccess();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Паяльщики' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        const question = await screen.findByRole('dialog', { name: /Звузити доступ до столу/ });
        expect(question).toHaveTextContent('За столом зараз Коваль Марія (Зварник)');
        expect(question).toHaveTextContent('Нинішнє закріплення залишиться до кінця зміни');
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Звузити доступ' }));
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['solderer', 'connector_solderer'],
            }),
        );
    });

    it('asks nothing when the list still has the post of whoever is there', async () => {
        const dialog = await openAccess();
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            ...WELD_ROW,
            allowed_posts: ['welder'],
        });

        await userEvent.click(within(dialog).getByRole('button', { name: 'Зварники' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['welder'],
            }),
        );
        expect(screen.queryByRole('dialog', { name: /Звузити доступ до столу/ })).toBeNull();
    });

    it('reopens a narrowed table to everyone', async () => {
        tablesAre([row({ allowed_posts: ['welder'] })]);
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue(row({}));
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        expect(await within(card).findByText('Зварник')).toBeInTheDocument();
        await userEvent.click(within(card).getByRole('button', { name: 'Змінити' }));
        const dialog = await screen.findByRole('dialog', { name: /Хто працює за столом/ });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Будь-хто' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        // null, never an empty array: the column's own «anyone».
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, { allowed_posts: null }),
        );
        expect(
            await screen.findByText('Стіл «Зварювання 1» відкрито для всіх посад.'),
        ).toBeInTheDocument();
    });
});

// --------------------------------------------------------------------------
// «Р-18»: seating somebody without a phone, releasing a table
// --------------------------------------------------------------------------

const WELD: Workplace = {
    id: 1,
    code: 'weld_1',
    station_kind: 'welding',
    label_uk: 'Зварювання 1',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
};

const SEATABLE: SeatablePerson[] = [
    {
        worker_id: 7,
        full_name: 'Бойко Іван',
        unique_code: '031',
        post_label: 'Зварник',
        workplace_code: null,
    },
    {
        worker_id: 8,
        full_name: 'Гнатюк Олена',
        unique_code: '044',
        post_label: 'Паяльщик',
        workplace_code: 'sold_1',
    },
];

const MARIA = {
    seat_id: 1004,
    worker_id: 4,
    full_name: 'Коваль Марія',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-09-11T05:02:00Z',
};

const bound = (over: Partial<BindResult> = {}): BindResult => ({
    result: 'bound',
    binding: { ...MARIA, seat_id: 1007, worker_id: 7, full_name: 'Бойко Іван' },
    workplace: WELD,
    occupant: null,
    moved_from: null,
    ...over,
});

describe("WorkplacesCard, seating on somebody's behalf", () => {
    beforeEach(() => {
        vi.mocked(productionApi.getSeatable).mockResolvedValue(SEATABLE);
    });

    async function openSeat(action: 'Посадити' | 'Пересадити') {
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');
        await userEvent.click(within(card).getByRole('button', { name: action }));
        return screen.findByRole('dialog', { name: /Посадити за стіл/ });
    }

    it('says who sits at the table now, and since when', async () => {
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        expect(
            within(card).getByText('Зараз за столом: Коваль Марія, з 08:02'),
        ).toBeInTheDocument();
    });

    it('lists who may be seated, says who holds another table, and finds by number', async () => {
        const dialog = await openSeat('Пересадити');

        expect(await within(dialog).findByText('Бойко Іван')).toBeInTheDocument();
        expect(within(dialog).getByText('№ 031 · Зварник')).toBeInTheDocument();
        // Seating her here moves her: the foreman sees it before the tap.
        expect(within(dialog).getByText('зараз за столом sold_1')).toBeInTheDocument();

        await userEvent.type(
            within(dialog).getByLabelText('Пошук за прізвищем або номером'),
            '044',
        );
        expect(within(dialog).queryByText('Бойко Іван')).not.toBeInTheDocument();
        expect(within(dialog).getByText('Гнатюк Олена')).toBeInTheDocument();

        await userEvent.clear(within(dialog).getByLabelText('Пошук за прізвищем або номером'));
        await userEvent.type(within(dialog).getByLabelText('Пошук за прізвищем або номером'), 'Ящ');
        expect(within(dialog).getByText(/За запитом «Ящ» нікого немає/)).toBeInTheDocument();
    });

    it('asks, naming whoever sits there, and displaces exactly that person', async () => {
        vi.mocked(productionApi.seat)
            .mockResolvedValueOnce(bound({ result: 'occupied', binding: null, occupant: MARIA }))
            .mockResolvedValueOnce(bound());
        const dialog = await openSeat('Пересадити');

        await userEvent.click(await within(dialog).findByText('Бойко Іван'));

        const question = await screen.findByRole('dialog', {
            name: 'За столом «Зварювання 1» зараз Коваль Марія',
        });
        expect(question).toHaveTextContent('Посадити сюди Бойко Іван?');
        expect(productionApi.seat).toHaveBeenCalledTimes(1);
        expect(productionApi.seat).toHaveBeenLastCalledWith('weld_1', 7, undefined, undefined);

        await userEvent.click(within(question).getByRole('button', { name: 'Пересадити' }));

        await waitFor(() =>
            expect(productionApi.seat).toHaveBeenLastCalledWith('weld_1', 7, true, 1004),
        );
        expect(await screen.findByText('Бойко Іван за столом «Зварювання 1».')).toBeInTheDocument();
    });

    it('keeps a masked person’s table, seats over it and offers to release it («Ж-15c»)', async () => {
        const hidden = { ...MARIA, seat_id: 2001, worker_id: null, full_name: 'приховано' };
        tablesAre([row({ binding: hidden })]);
        vi.mocked(productionApi.seat)
            .mockResolvedValueOnce(bound({ result: 'occupied', binding: null, occupant: hidden }))
            .mockResolvedValueOnce(bound());
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');
        expect(within(card).getByText('Зараз за столом: приховано, з 08:02')).toBeInTheDocument();
        expect(within(card).getByRole('button', { name: 'Звільнити' })).toBeInTheDocument();

        await userEvent.click(within(card).getByRole('button', { name: 'Пересадити' }));
        const dialog = await screen.findByRole('dialog', { name: /Посадити за стіл/ });
        await userEvent.click(await within(dialog).findByText('Бойко Іван'));
        const question = await screen.findByRole('dialog', {
            name: 'За столом «Зварювання 1» зараз приховано',
        });
        await userEvent.click(within(question).getByRole('button', { name: 'Пересадити' }));

        await waitFor(() =>
            expect(productionApi.seat).toHaveBeenLastCalledWith('weld_1', 7, true, 2001),
        );
    });

    it('seats at once where nobody sits, and names the table it emptied', async () => {
        tablesAre([row({})]);
        vi.mocked(productionApi.seat).mockResolvedValue(
            bound({ moved_from: { code: 'sold_1', label_uk: 'Паяння 1' } }),
        );
        const dialog = await openSeat('Посадити');

        await userEvent.click(await within(dialog).findByText('Бойко Іван'));

        expect(
            await screen.findByText(
                'Бойко Іван за столом «Зварювання 1». Стіл «Паяння 1» звільнено.',
            ),
        ).toBeInTheDocument();
        expect(productionApi.seat).toHaveBeenCalledTimes(1);
    });

    it('puts the refusal of a narrowed table on the card, word for word', async () => {
        vi.mocked(productionApi.seat).mockRejectedValue(
            new ApiError(409, { detail: 'За столом «Зварювання 1» працюють лише: Зварник.' }),
        );
        const dialog = await openSeat('Пересадити');

        await userEvent.click(await within(dialog).findByText('Гнатюк Олена'));

        expect(
            await screen.findByText('За столом «Зварювання 1» працюють лише: Зварник.'),
        ).toBeInTheDocument();
    });

    it('asks before releasing a table, and releases it by code', async () => {
        vi.mocked(productionApi.releaseTable).mockResolvedValue({
            released: true,
            workplace: WELD,
        });
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        await userEvent.click(within(card).getByRole('button', { name: 'Звільнити' }));

        const question = await screen.findByRole('dialog', {
            name: 'Звільнити стіл «Зварювання 1»?',
        });
        expect(question).toHaveTextContent('Коваль Марія більше не за цим столом');
        expect(productionApi.releaseTable).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Звільнити стіл' }));

        await waitFor(() => expect(productionApi.releaseTable).toHaveBeenCalledWith('weld_1'));
        expect(
            await screen.findByText('Стіл «Зварювання 1» звільнено: Коваль Марія.'),
        ).toBeInTheDocument();
    });

    it('offers neither to a table that is switched off', async () => {
        tablesAre([row({ is_active: false })]);
        renderPanel(true);
        const card = await openTable('weld_1', 'Зварювання 1');

        expect(within(card).queryByRole('button', { name: 'Посадити' })).toBeNull();
        expect(within(card).queryByRole('button', { name: 'Звільнити' })).toBeNull();
    });
});

describe('WorkplacesCard, the idle threshold', () => {
    it('starts from the stored value and saves a new one', async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 120,
        });
        vi.mocked(productionApi.setIdleThreshold).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 45,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const field = await screen.findByLabelText('Поріг простою, хв');
        await waitFor(() => expect(field).toHaveValue(120));
        expect(screen.getByText(/Зараз: 2 год\./)).toBeInTheDocument();
        // Nothing to save until the number moves.
        expect(screen.getByRole('button', { name: 'Зберегти поріг' })).toBeDisabled();

        await userEvent.clear(field);
        await userEvent.type(field, '45');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти поріг' }));

        await waitFor(() => expect(productionApi.setIdleThreshold).toHaveBeenCalledWith(45));
        expect(await screen.findByText('Поріг простою: 45 хв.')).toBeInTheDocument();
    });

    it("shows the server's own sentence for a number out of range", async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 120,
        });
        vi.mocked(productionApi.setIdleThreshold).mockRejectedValue(
            new ApiError(422, {
                detail: 'Поріг простою — від 15 хвилин до 8 годин. Введіть число хвилин від 15 до 480.',
            }),
        );
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const field = await screen.findByLabelText('Поріг простою, хв');
        await waitFor(() => expect(field).toHaveValue(120));
        await userEvent.clear(field);
        await userEvent.type(field, '29');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти поріг' }));

        expect(
            await screen.findByText(/Поріг простою — від 15 хвилин до 8 годин/),
        ).toBeInTheDocument();
    });

    it('asks for a whole number before it asks the server', async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 120,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const field = await screen.findByLabelText('Поріг простою, хв');
        await waitFor(() => expect(field).toHaveValue(120));
        await userEvent.clear(field);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти поріг' }));

        expect(
            await screen.findByText('Введіть ціле число хвилин від 15 до 480.'),
        ).toBeInTheDocument();
        expect(productionApi.setIdleThreshold).not.toHaveBeenCalled();
    });
});

describe('WorkplacesCard, the pick mode («У-4»)', () => {
    it('turns the assembly pick to orders only and says what changed', async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            assembly_pick_mode: 'both',
        });
        vi.mocked(productionApi.setPickMode).mockResolvedValue({
            current_battery: null,
            assembly_pick_mode: 'order',
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const toggle = await screen.findByRole('switch', {
            name: /Друк на збиранні лише за замовленням/,
        });
        await waitFor(() => expect(toggle).toBeEnabled());
        expect(toggle).not.toBeChecked();
        await userEvent.click(toggle);

        await waitFor(() => expect(productionApi.setPickMode).toHaveBeenCalledWith('order'));
        expect(
            await screen.findByText('Столи збирання друкують лише за замовленням.'),
        ).toBeInTheDocument();
        expect(toggle).toBeChecked();
    });

    it('stays disabled against a server that does not send the mode', async () => {
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(
            await screen.findByRole('switch', { name: /Друк на збиранні лише за замовленням/ }),
        ).toBeDisabled();
    });

    it("shows the server's sentence when the switch is refused", async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            assembly_pick_mode: 'order',
        });
        vi.mocked(productionApi.setPickMode).mockRejectedValue(
            new ApiError(403, { detail: 'Режим вибору змінює бригадир або керівник.' }),
        );
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const toggle = await screen.findByRole('switch', {
            name: /Друк на збиранні лише за замовленням/,
        });
        await waitFor(() => expect(toggle).toBeChecked());
        await userEvent.click(toggle);

        expect(
            await screen.findByText('Режим вибору змінює бригадир або керівник.'),
        ).toBeInTheDocument();
    });
});
