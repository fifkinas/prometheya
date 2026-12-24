import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { devicesApi } from '@/api/devices.api';
import type { PersonnelItem } from '@/api/personnel.api';
import {
    productionApi,
    type HallItem,
    type TableWithDevices,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PersonnelInspector from '@/features/personnel/PersonnelInspector';

import TableInspector from './TableInspector';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getWorkplaces: vi.fn(),
            getTableDevices: vi.fn(),
            getTablePrinters: vi.fn(),
            getPostOptions: vi.fn(),
        },
    };
});
vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return { ...actual, devicesApi: { ...actual.devicesApi, getDevices: vi.fn() } };
});

/**
 * «Я-20» D3: one table card in three homes — the scheme of «Розподіл», the
 * board's «Люди» and «Столи» — reading the same table, saying the same
 * things; and the rights decide what may change, nothing else.
 */

const ROW: WorkplaceWithBinding = {
    id: 12,
    code: 'a1_2',
    label_uk: 'Складання 1_2',
    station_kind: 'assembly',
    is_active: true,
    first_on_at: '2026-11-02T06:00:00Z',
    can_delete: false,
    allowed_posts: null,
    binding: {
        seat_id: 1005,
        worker_id: 5,
        full_name: 'Тестова Людина',
        post_label: 'Складальник',
        photo_version: null,
        bound_at: '2026-11-26T06:10:00Z',
    },
    printer_id: 4,
    printer_label: 'Принтер столу «Складання 1_2»',
};

const FACTS: TableWithDevices = {
    id: 12,
    code: 'a1_2',
    label_uk: 'Складання 1_2',
    station_kind: 'assembly',
    is_active: true,
    on_scheme: true,
    zone: { id: 'zone-a', label: 'Складання' },
    held: true,
    devices: [
        {
            kind: 'tablet',
            id: '3',
            name: 'Планшет 3',
            state: 'online',
            seen_at: null,
            battery: 70,
            plugged: true,
        },
        {
            kind: 'pc',
            id: '8',
            name: 'station-a12',
            state: 'offline',
            seen_at: '2026-11-26T08:00:00Z',
            battery: null,
            plugged: null,
        },
    ],
    printer: {
        id: 4,
        label_uk: 'Принтер столу «Складання 1_2»',
        is_active: true,
        state: 'online',
        seen_at: null,
    },
    refusals: { tablet: null, pc: null },
    here: { tablet: 'тут', pc: 'тут' },
};

function wrap(children: ReactNode) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return (
        <MemoryRouter>
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([ROW]);
    vi.mocked(productionApi.getTableDevices).mockResolvedValue({ zones: [], tables: [FACTS] });
    vi.mocked(productionApi.getPostOptions).mockResolvedValue([]);
    vi.mocked(devicesApi.getDevices).mockResolvedValue({
        server: { printers: [], attached_unbound: [] },
        pcs: [],
        cards_without_pc: [],
        tablets: [],
        pages: null,
    });
    vi.mocked(productionApi.getTablePrinters).mockResolvedValue({
        printers: [{ id: 4, label_uk: 'Принтер столу «Складання 1_2»', is_active: true }],
        fallback_label: null,
    });
});

const schemeItem: HallItem = {
    id: 'table-12',
    kind: 'workplace',
    x: 0,
    y: 0,
    w: 80,
    h: 40,
    z: 0,
    payload: { workplace_id: 12 },
};

const boardItem: PersonnelItem = {
    id: 'table-12',
    kind: 'workplace',
    x: 0,
    y: 0,
    w: 80,
    h: 40,
    z: -1,
    payload: { workplace_id: 12, people: [], posts: [], note: null },
};

const homes: [string, () => ReactNode][] = [
    [
        'the scheme',
        () => (
            <PersonnelInspector
                mode="scheme"
                item={schemeItem}
                posts={[]}
                onPatch={vi.fn()}
                onRemove={vi.fn()}
                onRestack={vi.fn()}
                onDone={vi.fn()}
                canDevices
            />
        ),
    ],
    [
        'the board',
        () => (
            <PersonnelInspector
                item={boardItem}
                member={undefined}
                rosterLoaded
                postLabel={(code) => code}
                onPatch={vi.fn()}
                onRemove={vi.fn()}
                onRestack={vi.fn()}
                onDone={vi.fn()}
                tables={{ tables: [], posts: [] }}
                roster={[]}
                canProduction
                canDevices
            />
        ),
    ],
    ['«Столи»', () => <TableInspector workplaceId={12} canProduction canDevices seatActions />],
];

describe('TableInspector in its three homes', () => {
    it.each(homes)('says the same about the table in %s', async (_home, home) => {
        render(wrap(home()));

        expect(await screen.findByLabelText('Назва')).toHaveValue('Складання 1_2');
        expect(screen.getByText('a1_2')).toBeInTheDocument();
        expect(screen.getByLabelText('Етап')).toHaveValue('assembly');
        expect(screen.getByText('Хто може сісти')).toBeInTheDocument();
        expect(screen.getByText('Увімкнений')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вимкнути стіл' })).toBeInTheDocument();

        const devices = screen.getByRole('region', { name: 'Пристрої на столі' });
        expect(await within(devices).findByText('Планшет 3')).toBeInTheDocument();
        expect(within(devices).getByText('ПК station-a12')).toBeInTheDocument();
        expect(within(devices).getByText('заряд 70 %, заряджається')).toBeInTheDocument();
        expect(
            within(devices).getByRole('combobox', { name: 'Поставити пристрій…' }),
        ).toBeInTheDocument();

        const printer = screen.getByRole('region', { name: 'Принтер' });
        expect(within(printer).getByText("на зв'язку")).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Наклейка столу' })).toBeInTheDocument();
        expect(screen.getByText(/Зараз за столом: Тестова Людина, з /)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Прибрати зі схеми' })).toBeInTheDocument();
    });
});

describe('TableInspector and a masked sitter («Ж-15c»)', () => {
    it('says the table is held and offers to release it', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            {
                ...ROW,
                binding: {
                    seat_id: 2001,
                    worker_id: null,
                    full_name: 'приховано',
                    post_label: null,
                    photo_version: null,
                    bound_at: '2026-11-26T06:10:00Z',
                },
            },
        ]);
        render(wrap(<TableInspector workplaceId={12} canProduction canDevices seatActions />));

        expect(await screen.findByText(/Зараз за столом: приховано, з /)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Звільнити' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Пересадити' })).toBeInTheDocument();
    });
});

describe('TableInspector and the rights', () => {
    it('reads the table without manage_production: no field, no switch, no removal', async () => {
        render(wrap(<TableInspector workplaceId={12} canProduction={false} canDevices />));

        expect(await screen.findByText('Складання 1_2')).toBeInTheDocument();
        expect(screen.queryByLabelText('Назва')).toBeNull();
        expect(screen.queryByLabelText('Етап')).toBeNull();
        expect(screen.getByText('Збірка')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Вимкнути стіл' })).toBeNull();
        expect(screen.queryByLabelText('Принтер столу')).toBeNull();
        expect(screen.queryByRole('button', { name: 'Прибрати зі схеми' })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Змінити' })).toBeNull();
    });

    it('shows the devices without manage_devices, and offers none to put on the table', async () => {
        render(wrap(<TableInspector workplaceId={12} canProduction canDevices={false} />));

        const devices = await screen.findByRole('region', { name: 'Пристрої на столі' });
        expect(await within(devices).findByText('Планшет 3')).toBeInTheDocument();
        expect(within(devices).queryByRole('combobox')).toBeNull();
        expect(within(devices).queryByLabelText('Поставити пристрій…')).toBeNull();
    });

    it('names the devices for a reader whose payload carries no device id', async () => {
        const tablet = FACTS.devices[0]!;
        vi.mocked(productionApi.getTableDevices).mockResolvedValue({
            zones: [],
            tables: [
                {
                    ...FACTS,
                    devices: [
                        ...FACTS.devices.map((device) => ({ ...device, id: null })),
                        { ...tablet, id: null, name: 'Планшет 4' },
                    ],
                },
            ],
        });
        render(wrap(<TableInspector workplaceId={12} canProduction={false} canDevices={false} />));

        const devices = await screen.findByRole('region', { name: 'Пристрої на столі' });
        expect(await within(devices).findByText('Планшет 3')).toBeInTheDocument();
        expect(within(devices).getByText('Планшет 4')).toBeInTheDocument();
        expect(within(devices).getByText('ПК station-a12')).toBeInTheDocument();
        expect(within(devices).getAllByRole('listitem')).toHaveLength(3);
        expect(within(devices).queryByRole('combobox')).toBeNull();
    });

    it('says a printer on a revoked PC is out of reach', async () => {
        vi.mocked(productionApi.getTableDevices).mockResolvedValue({
            zones: [],
            tables: [{ ...FACTS, printer: { ...FACTS.printer!, state: 'revoked', seen_at: null } }],
        });
        render(wrap(<TableInspector workplaceId={12} canProduction canDevices={false} />));

        const printer = await screen.findByRole('region', { name: 'Принтер' });
        expect(
            await within(printer).findByText('ПК відкликано, принтер недоступний'),
        ).toBeInTheDocument();
    });
});
