import { beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import type { BatteryOption, DefectOptions } from '@/types';

import { BatteryOptionSchema, DefectOptionsSchema } from './foreman.api';
import { PersonProfileSchema } from './people.api';
import {
    BindResultSchema,
    CreateUnitsResultSchema,
    NormArticleSchema,
    NormDaySchema,
    NormTaskSchema,
    PhoneWorkplaceSchema,
    PrintedByWorkerSchema,
    ProductionDashboardSchema,
    productionApi,
    ProductionSettingsSchema,
    qrSheetUrl,
    ReconciliationSchema,
    ReleaseResultSchema,
    SCAN_TIMEOUT_MS,
    FinishRunResultSchema,
    ReprintResultSchema,
    ScanEventSchema,
    ScanResultSchema,
    StationBatterySchema,
    StationDayFeedSchema,
    StationDefectOptionsSchema,
    StationViewSchema,
    TablePrinterChoicesSchema,
    TablePrinterSchema,
    TablesWithDevicesSchema,
    UnitViewSchema,
    WorkerScansSchema,
    WorkplaceSchema,
    WorkplaceWithBindingSchema,
    BoundWorkerSchema,
    CurrentBatterySchema,
} from './production.api';
import { overviewApi, ProductionTodaySchema } from './overview.api';
import { overviewKeys, productionKeys } from './queryKeys';

vi.mock('@/api/client', () => ({
    api: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);

/** Every route answers in the house envelope; the calls must unwrap it. */
const envelope = (data: unknown) => ({ status: 'success', data });

// Contract-shaped samples, one per shape. Field for field from contract.md.
const WORKPLACE = {
    id: 3,
    code: 'weld_1',
    station_kind: 'welding',
    label_uk: 'Зварювання 1',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    // «О-4»: null is «anyone», which is what every table says until a foreman
    // narrows one. The round-trip below is what keeps the key in the contract.
    allowed_posts: null,
};

const BOUND = {
    seat_id: 1017,
    worker_id: 17,
    full_name: 'Іваненко Петро',
    post_label: 'Зварник',
    photo_version: 2,
    bound_at: '2026-09-11T06:02:00+00:00',
};

/** A hidden person as a reader below the gate gets him once his id is gone («Ж-15c»). */
const MASKED = {
    seat_id: 2001,
    worker_id: null,
    full_name: 'приховано',
    post_label: null,
    photo_version: null,
    bound_at: '2026-09-11T06:02:00+00:00',
};

const BATTERY = { id: 5, name: '8S4P', display_name: null, norm: 40, norm_weld: 60 };

const UNIT = {
    id: 101,
    serial: '0000000018',
    battery_id: 5,
    battery_name: '8S4P',
    current_stage: 'welded',
    rework_pass: 1,
    defect_reason: null,
    defect_stage: null,
    created_at: '2026-09-11T06:00:00+00:00',
};

const EVENT = {
    id: 900,
    serial: '0000000018',
    battery_name: '8S4P',
    stage: 'welded',
    pass_no: 1,
    worker_id: 17,
    worker_name: 'Іваненко Петро',
    workplace_code: 'weld_1',
    scanned_at: '2026-09-11T06:05:00+00:00',
    source: 'station',
    defect_reason: null,
    defect_stage: null,
};

// «П-1»: the bench that fills the holders scans it now, so `assembled` is
// an event like the rest and rides in the same counts.
const COUNTS = { assembled: 6, welded: 4, soldered: 0, tested_ok: 0, tested_defect: 0 };

// «М-1»: a run of labels is awaited label by label, so every print answer
// carries the run it belongs to and the two lists that say what came out.
const RUN = {
    run_id: 41,
    printer_label: 'Принтер столу «Складання 1»',
    printed: ['0000000018', '0000000026'],
    unprinted: [],
    detail: null,
};

const TABLE_PRINTER = {
    label_uk: 'Принтер столу «Складання 1»',
    own: true,
    state: 'ok',
    detail: null,
    last_seen_at: '2026-09-17T09:59:40+03:00',
};

const STATION = {
    workplace: WORKPLACE,
    // «О-4»: the restriction in Ukrainian for the wall's line, the stage this
    // table records right now (its own kind here), and the base the seat
    // screen draws its own sticker from when nobody is standing at it.
    allowed_posts_labels: [],
    effective_kind: 'welding',
    qr_base_url: 'https://svarog.net.ua',
    binding: BOUND,
    norm_clock: null,
    current_battery: BATTERY,
    today: { printed: 30, ...COUNTS },
    last_scan: EVENT,
    printer: TABLE_PRINTER,
    // «Т-2b»: «Пристрої» left a command for a tablet at this table.
    tablet_command_waiting: false,
};

const SCAN_RESULT = {
    unit: UNIT,
    event: EVENT,
    credited: { seat_id: 1017, worker_id: 17, full_name: 'Іваненко Петро' },
    message: 'Зараховано: Іваненко Петро.',
    stock_shortage: [],
};

const NORM_ARTICLE = { battery_id: 5, battery_name: '8S4P', count: 30, norm: 60, percent: 50 };

const NORM_TASK = {
    task: 'welding',
    percent: 50,
    without_norm: 0,
    articles: [NORM_ARTICLE],
};

const NORM_DAY = {
    date: '2026-09-11',
    worker_id: 17,
    source: 'scans',
    tasks: [NORM_TASK],
    threshold: 100,
};

const DASHBOARD = {
    date: '2026-09-11',
    current_battery: BATTERY,
    wip: [
        {
            battery_id: 5,
            battery_name: '8S4P',
            assembled: 6,
            welded: 4,
            soldered: 3,
            ready: 9,
            defect: 1,
        },
    ],
    ready_today: [{ battery_id: 5, battery_name: '8S4P', count: 9 }],
    defect_shelf: [
        {
            ...UNIT,
            current_stage: 'defect',
            defect_reason: 'Холодна пайка',
            defect_stage: 'soldering',
            defect_at: '2026-09-11T08:00:00+00:00',
            found_by_name: null,
        },
    ],
    people: [
        {
            worker_id: 17,
            full_name: 'Іваненко Петро',
            post_label: 'Зварник',
            photo_version: null,
            workplace_code: 'weld_1',
            // Printing is not a scan: the board reads it off the labels this
            // person minted, and a welder's row simply carries a zero.
            counts: { ...COUNTS, printed: 0 },
            last_scan_at: '2026-09-11T06:05:00+00:00',
            norm: { percent: 50, without_norm: 0 },
        },
    ],
    unattributed: 2,
};

const RECONCILIATION = {
    date: '2026-09-11',
    rows: [
        {
            worker_id: null,
            full_name: 'картку видалено',
            battery_name: '8S4P',
            task: 'soldering',
            scanned: 5,
            foreman: 7,
            delta: -2,
        },
    ],
    totals: { scanned: 5, foreman: 7, unattributed: 0, bind_rate: null },
};

const WORKER_SCANS = {
    worker: { id: 17, full_name: 'Іваненко Петро' },
    events: [EVENT],
    counts: COUNTS,
};

// The three rows the contract added on 11.09.2026 after wave 1.
const STATION_BATTERY = {
    id: '5',
    name: '8S4P',
    norm: 40,
    weight: '2.1',
    manufacturer: null,
    cell_code: 'INR18650-35E',
    display_name: 'Акумулятор 8S4P',
    norm_weld: 60,
};

const DEFECT_OPTIONS = {
    reasons: [{ id: 1, code: 'Холодна пайка' }],
    stages: ['welding', 'soldering'],
};

const PHONE_WORKPLACE = {
    workplace: WORKPLACE,
    occupant: BOUND,
    own_binding: { code: 'weld_2', label_uk: 'Зварювання 2' },
};

// «Я-20»: what stands on a table, as a holder of manage_devices reads it.
const TABLES_WITH_DEVICES = {
    zones: [],
    tables: [
        {
            id: 12,
            code: 'a1_2',
            label_uk: 'Складання 1_2',
            station_kind: 'assembly',
            is_active: true,
            on_scheme: true,
            zone: { id: 'zone-a', label: 'Складання' },
            held: false,
            devices: [
                {
                    kind: 'tablet',
                    id: '3',
                    name: 'Планшет 3',
                    state: 'online',
                    seen_at: '2026-11-26T08:00:00Z',
                    battery: 70,
                    plugged: true,
                },
                {
                    kind: 'pc',
                    id: 'page-1',
                    name: 'station-a12',
                    state: 'offline',
                    seen_at: null,
                    battery: null,
                    plugged: null,
                },
            ],
            printer: null,
            refusals: { tablet: null, pc: null },
            here: { tablet: 'тут', pc: 'тут' },
        },
    ],
};

beforeEach(() => {
    vi.clearAllMocks();
});

describe('the schemas accept what the contract promises', () => {
    it.each([
        ['Workplace', WorkplaceSchema, WORKPLACE],
        ['a workplace that scans no stage', WorkplaceSchema, { ...WORKPLACE, station_kind: null }],
        ['BoundWorker', BoundWorkerSchema, BOUND],
        ['a masked sitter with no id («Ж-15c»)', BoundWorkerSchema, MASKED],
        [
            'a station held by a masked sitter',
            StationViewSchema,
            {
                ...STATION,
                binding: MASKED,
                last_scan: { ...EVENT, seat_id: 2001, worker_id: null, worker_name: 'приховано' },
            },
        ],
        [
            'a table the phone reads with a masked sitter',
            PhoneWorkplaceSchema,
            { workplace: WORKPLACE, occupant: MASKED, own_binding: null, plan: null },
        ],
        [
            'a taken table with a masked sitter',
            BindResultSchema,
            {
                result: 'occupied',
                binding: null,
                workplace: WORKPLACE,
                occupant: MASKED,
                moved_from: null,
            },
        ],
        [
            'the panel’s table with a masked sitter',
            WorkplaceWithBindingSchema,
            { ...WORKPLACE, binding: MASKED, printer_id: null, printer_label: null },
        ],
        [
            'a scan credited to a masked person',
            ScanResultSchema,
            {
                ...SCAN_RESULT,
                credited: { seat_id: 2001, worker_id: null, full_name: 'приховано' },
            },
        ],
        [
            'a scan of an earlier sitting',
            ScanResultSchema,
            { ...SCAN_RESULT, credited: { seat_id: null, worker_id: 17, full_name: 'І' } },
        ],
        [
            'a masked person’s day',
            StationDayFeedSchema,
            { seat_id: 2001, person_id: null, rows: [], has_more: false },
        ],
        ['CurrentBattery', CurrentBatterySchema, BATTERY],
        ['UnitView', UnitViewSchema, UNIT],
        ['ScanEvent', ScanEventSchema, EVENT],
        ['StationView', StationViewSchema, STATION],
        [
            'a free station with nothing scanned yet',
            StationViewSchema,
            { ...STATION, binding: null, current_battery: null, last_scan: null },
        ],
        ['ScanResult', ScanResultSchema, SCAN_RESULT],
        [
            'a scan nobody is credited for',
            ScanResultSchema,
            { ...SCAN_RESULT, credited: null, event: { ...EVENT, worker_id: null } },
        ],
        [
            'BindResult (bound)',
            BindResultSchema,
            {
                result: 'bound',
                binding: BOUND,
                workplace: WORKPLACE,
                occupant: null,
                moved_from: { code: 'weld_2', label_uk: 'Зварювання 2' },
            },
        ],
        [
            'BindResult (occupied)',
            BindResultSchema,
            {
                result: 'occupied',
                binding: null,
                workplace: WORKPLACE,
                occupant: BOUND,
                moved_from: null,
            },
        ],
        ['ReleaseResult', ReleaseResultSchema, { released: false, workplace: null }],
        [
            'CreateUnitsResult',
            CreateUnitsResultSchema,
            {
                units: [{ serial: '0000000018' }, { serial: '0000000026' }],
                battery: BATTERY,
                ...RUN,
            },
        ],
        [
            'a run that stopped half way',
            CreateUnitsResultSchema,
            {
                units: [{ serial: '0000000018' }, { serial: '0000000026' }],
                battery: BATTERY,
                ...RUN,
                printed: ['0000000018'],
                unprinted: ['0000000026'],
                detail: 'Надруковано 1 із 2. Принтер перестав відповідати після етикетки № 18.',
            },
        ],
        [
            // The server's own printers never acknowledge a label, so a run on
            // one reports no count rather than a number nobody measured.
            'a run on a printer of the server that acknowledges nothing',
            CreateUnitsResultSchema,
            {
                units: [{ serial: '0000000018' }],
                battery: BATTERY,
                ...RUN,
                printer_label: 'Принтер цеху',
                printed: null,
            },
        ],
        [
            'ReprintResult',
            ReprintResultSchema,
            { serial: '0000000018', ...RUN, printed: ['0000000018'] },
        ],
        ['FinishRunResult', FinishRunResultSchema, { ...RUN, run_id: 42 }],
        ['TablePrinter', TablePrinterSchema, TABLE_PRINTER],
        [
            'a table that prints on the machine in the server room',
            TablePrinterSchema,
            {
                ...TABLE_PRINTER,
                label_uk: 'Принтер цеху',
                own: false,
                state: 'agent_offline',
                detail: "Принтер столу «Складання 1» не на зв'язку (востаннє о 09:12).",
                last_seen_at: '2026-09-17T09:12:00+03:00',
            },
        ],
        [
            'TablePrinterChoices',
            TablePrinterChoicesSchema,
            {
                printers: [
                    { id: 4, label_uk: 'Принтер столу «Складання 1»', is_active: true },
                    { id: 9, label_uk: 'Принтер столу «Складання 2»', is_active: false },
                ],
                fallback_label: 'Принтер цеху',
            },
        ],
        [
            'WorkplaceWithBinding',
            WorkplaceWithBindingSchema,
            {
                ...WORKPLACE,
                binding: null,
                printer_id: 4,
                printer_label: 'Принтер столу «Складання 1»',
            },
        ],
        [
            'a table that prints where the plant prints',
            WorkplaceWithBindingSchema,
            { ...WORKPLACE, binding: null, printer_id: null, printer_label: null },
        ],
        ['TablesWithDevices (a device manager)', TablesWithDevicesSchema, TABLES_WITH_DEVICES],
        [
            'TablesWithDevices for a reader without manage_devices: every device id null',
            TablesWithDevicesSchema,
            {
                ...TABLES_WITH_DEVICES,
                tables: TABLES_WITH_DEVICES.tables.map((table) => ({
                    ...table,
                    devices: table.devices.map((device) => ({ ...device, id: null })),
                })),
            },
        ],
        ['ProductionSettings', ProductionSettingsSchema, { current_battery: BATTERY }],
        ['ProductionDashboard', ProductionDashboardSchema, DASHBOARD],
        ['Reconciliation', ReconciliationSchema, RECONCILIATION],
        ['WorkerScans', WorkerScansSchema, WORKER_SCANS],
        ['NormArticle', NormArticleSchema, NORM_ARTICLE],
        ['NormTask', NormTaskSchema, NORM_TASK],
        ['NormDay', NormDaySchema, NORM_DAY],
        [
            'ProductionToday',
            ProductionTodaySchema,
            { assembled: 15, welded: 12, soldered: 9, ready: 9 },
        ],
        ['StationBattery', StationBatterySchema, STATION_BATTERY],
        [
            'a hand-named card with no cell and no weld norm',
            StationBatterySchema,
            {
                ...STATION_BATTERY,
                weight: null,
                cell_code: null,
                display_name: null,
                norm_weld: null,
            },
        ],
        ['StationDefectOptions', StationDefectOptionsSchema, DEFECT_OPTIONS],
        ['PhoneWorkplace', PhoneWorkplaceSchema, PHONE_WORKPLACE],
        [
            'a free table the caller holds nothing else at',
            PhoneWorkplaceSchema,
            { workplace: { ...WORKPLACE, is_active: false }, occupant: null, own_binding: null },
        ],
    ] as const)('%s', (_name, schema, sample) => {
        const result = schema.safeParse(sample);
        expect(result.success, JSON.stringify(result.error?.issues)).toBe(true);
        // And keeps every field it was given. `validate` returns the PARSED
        // payload and zod drops unnamed keys, so a field missing from a schema
        // would still parse "successfully" and vanish before any screen saw it.
        expect(result.data).toEqual(sample);
    });
});

describe('the schemas refuse a code the contract does not have', () => {
    // Every schema that carries a stage, a station kind or a task, reached
    // where it sits — a nested enum that went unchecked would pass a drifted
    // code through the parent schema just as silently as a missing one.
    const BAD_WORKPLACE = { ...WORKPLACE, station_kind: 'painting' };

    it.each([
        [
            'UnitView: a unit stage outside the six',
            UnitViewSchema,
            { ...UNIT, current_stage: 'finished' },
        ],
        [
            'UnitView: an event stage used as a unit stage',
            UnitViewSchema,
            { ...UNIT, current_stage: 'tested_ok' },
        ],
        [
            // `discarded` is where a label stands — in the bin — and no bench
            // ever records it. `assembled` used to sit here and cannot any
            // more: since «П-1» it is a scan the assembly bench writes.
            'ScanEvent: a unit stage used as an event stage',
            ScanEventSchema,
            { ...EVENT, stage: 'discarded' },
        ],
        [
            'ScanEvent: a Ukrainian word for the stage',
            ScanEventSchema,
            { ...EVENT, stage: 'Зварено' },
        ],
        ['ScanEvent: a source outside the three', ScanEventSchema, { ...EVENT, source: 'phone' }],
        ['Workplace: a station kind outside the five', WorkplaceSchema, BAD_WORKPLACE],
        [
            'WorkplaceWithBinding: a station kind outside the five',
            WorkplaceWithBindingSchema,
            { ...BAD_WORKPLACE, binding: null },
        ],
        ['StationView: its workplace', StationViewSchema, { ...STATION, workplace: BAD_WORKPLACE }],
        [
            'StationView: its last scan',
            StationViewSchema,
            { ...STATION, last_scan: { ...EVENT, stage: 'discarded' } },
        ],
        [
            'ScanResult: its unit',
            ScanResultSchema,
            { ...SCAN_RESULT, unit: { ...UNIT, current_stage: 'finished' } },
        ],
        [
            'ScanResult: its event',
            ScanResultSchema,
            { ...SCAN_RESULT, event: { ...EVENT, stage: 'discarded' } },
        ],
        [
            'BindResult: its workplace',
            BindResultSchema,
            {
                result: 'bound',
                binding: BOUND,
                workplace: BAD_WORKPLACE,
                occupant: null,
                moved_from: null,
            },
        ],
        [
            'ReleaseResult: its workplace',
            ReleaseResultSchema,
            { released: true, workplace: BAD_WORKPLACE },
        ],
        [
            'PhoneWorkplace: its workplace',
            PhoneWorkplaceSchema,
            { ...PHONE_WORKPLACE, workplace: BAD_WORKPLACE },
        ],
        [
            'WorkerScans: an event in the list',
            WorkerScansSchema,
            { ...WORKER_SCANS, events: [{ ...EVENT, stage: 'reprinted' }] },
        ],
        [
            'ProductionDashboard: a unit on the defect shelf',
            ProductionDashboardSchema,
            {
                ...DASHBOARD,
                defect_shelf: [{ ...DASHBOARD.defect_shelf[0], current_stage: 'broken' }],
            },
        ],
        [
            'NormTask: a Ukrainian task name where the English code belongs',
            NormTaskSchema,
            { ...NORM_TASK, task: 'Зварювання' },
        ],
        [
            'NormDay: a task in the list',
            NormDaySchema,
            { ...NORM_DAY, tasks: [{ ...NORM_TASK, task: 'testing' }] },
        ],
        [
            'Reconciliation: a row task',
            ReconciliationSchema,
            { ...RECONCILIATION, rows: [{ ...RECONCILIATION.rows[0], task: 'Паяння' }] },
        ],
    ] as const)('%s', (_name, schema, sample) => {
        expect(schema.safeParse(sample).success).toBe(false);
    });
});

describe('the calls hit the contract routes with the contract bodies', () => {
    it('reads a station and unwraps the envelope', async () => {
        get.mockResolvedValueOnce(envelope(STATION));

        await expect(productionApi.getStation('weld_1')).resolves.toEqual(STATION);
        expect(get).toHaveBeenCalledWith('/api/v1/production/station/weld_1');
    });

    it('encodes the path parameters', async () => {
        get.mockResolvedValue(envelope(STATION));
        post.mockResolvedValue(envelope(UNIT));

        await productionApi.getStation('a/b c');
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/station/a%2Fb%20c');

        await productionApi.scrap('00/0');
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/units/00%2F0/scrap');
    });

    it('creates units', async () => {
        post.mockResolvedValueOnce(
            envelope({ units: [{ serial: '0000000018' }], battery: BATTERY, printer_label: 'P' }),
        );

        await productionApi.createUnits({ workplace_code: 'asm_1', battery_id: 5, quantity: 12 });
        expect(post).toHaveBeenCalledWith('/api/v1/production/units', {
            workplace_code: 'asm_1',
            battery_id: 5,
            quantity: 12,
        });
    });

    it('reprints one label', async () => {
        post.mockResolvedValueOnce(envelope({ serial: '0000000018', printer_label: 'P' }));

        await productionApi.reprint('0000000018', 'asm_1');
        expect(post).toHaveBeenCalledWith('/api/v1/production/units/0000000018/reprint', {
            workplace_code: 'asm_1',
        });
    });

    it('scans', async () => {
        post.mockResolvedValueOnce(envelope(SCAN_RESULT));

        await productionApi.scan({ serial: '0000000018', workplace_code: 'weld_1' });
        // «СК-20»: a scan waits 8 s, not the client's 20 — then it is kept.
        expect(post).toHaveBeenCalledWith(
            '/api/v1/production/scan',
            { serial: '0000000018', workplace_code: 'weld_1' },
            { timeoutMs: SCAN_TIMEOUT_MS },
        );
    });

    it('records a test verdict with its defect', async () => {
        post.mockResolvedValueOnce(envelope(SCAN_RESULT));

        await productionApi.testResult({
            serial: '0000000018',
            workplace_code: 'test_1',
            verdict: 'defect',
            defect_reason: 'Холодна пайка',
            defect_stage: 'soldering',
        });
        expect(post).toHaveBeenCalledWith(
            '/api/v1/production/test-result',
            {
                serial: '0000000018',
                workplace_code: 'test_1',
                verdict: 'defect',
                defect_reason: 'Холодна пайка',
                defect_stage: 'soldering',
            },
            { timeoutMs: SCAN_TIMEOUT_MS },
        );
    });

    it('binds without displacing unless asked to', async () => {
        post.mockResolvedValue(
            envelope({
                result: 'bound',
                binding: BOUND,
                workplace: WORKPLACE,
                occupant: null,
                moved_from: null,
            }),
        );

        await productionApi.bind('weld_1');
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/bind', {
            workplace_code: 'weld_1',
        });
        // The key itself must be absent, not merely undefined.
        expect(Object.keys(post.mock.lastCall?.[1] as object)).toEqual(['workplace_code']);

        await productionApi.bind('weld_1', true);
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/bind', {
            workplace_code: 'weld_1',
            displace: true,
        });
    });

    it('names the sitting it displaces, from the phone and from the panel («Ж-15c»)', async () => {
        const answer = envelope({
            result: 'bound',
            binding: BOUND,
            workplace: WORKPLACE,
            occupant: null,
            moved_from: null,
        });
        post.mockResolvedValueOnce(answer).mockResolvedValueOnce(answer);

        await productionApi.bind('weld_1', true, 2001);
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/bind', {
            workplace_code: 'weld_1',
            displace: true,
            expected_seat_id: 2001,
        });

        await productionApi.seat('weld_1', 7, true, 2001);
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/workplaces/weld_1/seat', {
            worker_id: 7,
            displace: true,
            expected_seat_id: 2001,
        });
    });

    it('releases with no body at all', async () => {
        post.mockResolvedValueOnce(envelope({ released: true, workplace: WORKPLACE }));

        await productionApi.release();
        expect(post).toHaveBeenCalledWith('/api/v1/production/release');
    });

    it('lists, creates and updates workplaces', async () => {
        get.mockResolvedValueOnce(envelope([{ ...WORKPLACE, binding: BOUND }]));
        post.mockResolvedValueOnce(envelope(WORKPLACE));
        put.mockResolvedValueOnce(envelope(WORKPLACE));

        await expect(productionApi.getWorkplaces()).resolves.toEqual([
            { ...WORKPLACE, binding: BOUND },
        ]);
        expect(get).toHaveBeenCalledWith('/api/v1/production/workplaces');

        await productionApi.createWorkplace({
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
        });
        expect(post).toHaveBeenCalledWith('/api/v1/production/workplaces', {
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
        });

        await productionApi.updateWorkplace(3, { is_active: false });
        expect(put).toHaveBeenCalledWith('/api/v1/production/workplaces/3', {
            is_active: false,
        });
    });

    it('answers an empty list, not a crash, when the workplaces payload is not a list', async () => {
        get.mockResolvedValueOnce(envelope(null));

        await expect(productionApi.getWorkplaces()).resolves.toEqual([]);
    });

    it('reads and sets the current battery', async () => {
        get.mockResolvedValueOnce(envelope({ current_battery: BATTERY }));
        put.mockResolvedValue(envelope({ current_battery: null }));

        await productionApi.getSettings();
        expect(get).toHaveBeenCalledWith('/api/v1/production/settings');

        await productionApi.setCurrentBattery(5);
        expect(put).toHaveBeenLastCalledWith('/api/v1/production/current-battery', {
            battery_id: 5,
        });

        // Null has to reach the server: it is how the current battery is cleared.
        await productionApi.setCurrentBattery(null);
        expect(put).toHaveBeenLastCalledWith('/api/v1/production/current-battery', {
            battery_id: null,
        });
    });

    it('names the day in the query, and leaves it to the server when none is given', async () => {
        get.mockResolvedValue(envelope(DASHBOARD));

        await productionApi.getDashboard('2026-09-10');
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/dashboard?date=2026-09-10');

        await productionApi.getDashboard();
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/dashboard');

        await productionApi.getReconciliation('2026-09-10');
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/reconcile?date=2026-09-10');

        await productionApi.getWorkerScans(17, '2026-09-10');
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/worker/17?date=2026-09-10');

        await productionApi.getNorms(17, '2026-09-10');
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/norms/17?date=2026-09-10');
    });

    it('marks a defect, reopens and scraps a unit', async () => {
        post.mockResolvedValue(envelope(UNIT));

        await productionApi.markDefect('0000000018', {
            defect_reason: 'Холодна пайка',
            defect_stage: 'soldering',
        });
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/units/0000000018/defect', {
            defect_reason: 'Холодна пайка',
            defect_stage: 'soldering',
        });

        await productionApi.rework('0000000018');
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/units/0000000018/rework');

        await productionApi.scrap('0000000018');
        expect(post).toHaveBeenLastCalledWith('/api/v1/production/units/0000000018/scrap');
    });

    it('reads today for «Огляд» from the director route', async () => {
        const today = { welded: 12, soldered: 9, ready: 9 };
        get.mockResolvedValueOnce(envelope(today));

        await expect(overviewApi.getProductionToday()).resolves.toEqual(today);
        expect(get).toHaveBeenCalledWith('/api/v1/director/production-today');
    });
});

describe('the three routes the contract added after wave 1', () => {
    it('reads the assembly picker cards from the station route, not the foreman one', async () => {
        get.mockResolvedValueOnce(envelope([STATION_BATTERY]));

        await expect(productionApi.getStationBatteries()).resolves.toEqual([STATION_BATTERY]);
        expect(get).toHaveBeenCalledWith('/api/v1/production/batteries');
    });

    it('names the table, so the fit warning is of its printer («НЛ-3a»)', async () => {
        const warning = 'Назва може не влізти на наклейку 58×40.';
        get.mockResolvedValueOnce(envelope([{ ...STATION_BATTERY, fit_warning: warning }]));

        const [card] = await productionApi.getStationBatteries('a1_1');
        expect(card?.fit_warning).toBe(warning);
        expect(get).toHaveBeenCalledWith('/api/v1/production/batteries', {
            params: { table: 'a1_1' },
        });
    });

    it('answers an empty picker, not a crash, when the cards payload is not a list', async () => {
        get.mockResolvedValueOnce(envelope(null));

        await expect(productionApi.getStationBatteries()).resolves.toEqual([]);
    });

    it('reads the defect reasons and stages from the station route', async () => {
        get.mockResolvedValueOnce(envelope(DEFECT_OPTIONS));

        await expect(productionApi.getDefectReasons()).resolves.toEqual(DEFECT_OPTIONS);
        expect(get).toHaveBeenCalledWith('/api/v1/production/defect-reasons');
    });

    it('reads a table for the phone with its code encoded', async () => {
        get.mockResolvedValue(envelope(PHONE_WORKPLACE));

        await expect(productionApi.getWorkplaceForPhone('weld_1')).resolves.toEqual(
            PHONE_WORKPLACE,
        );
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/workplace/weld_1');

        await productionApi.getWorkplaceForPhone('a/b c');
        expect(get).toHaveBeenLastCalledWith('/api/v1/production/workplace/a%2Fb%20c');
    });

    it('a station card is a foreman picker card plus two fields, so BatteryPicker takes it', () => {
        // The station schema is declared apart from `foreman.api.ts` (see its
        // doc comment); this is what keeps the two from drifting. The typed
        // assignments are the compile-time half of the same check.
        const card: BatteryOption = StationBatterySchema.parse(STATION_BATTERY);

        expect(Object.keys(StationBatterySchema.shape)).toEqual(
            expect.arrayContaining(Object.keys(BatteryOptionSchema.shape)),
        );
        // The foreman schema reads the same row and keeps everything but the two extras.
        expect(BatteryOptionSchema.parse(STATION_BATTERY)).toEqual({
            id: '5',
            name: '8S4P',
            norm: 40,
            weight: '2.1',
            manufacturer: null,
            cell_code: 'INR18650-35E',
        });
        expect(card.id).toBe('5');
    });

    it('the defect options are the foreman route shape field for field', () => {
        const options: DefectOptions = StationDefectOptionsSchema.parse(DEFECT_OPTIONS);

        expect(Object.keys(StationDefectOptionsSchema.shape)).toEqual(
            Object.keys(DefectOptionsSchema.shape),
        );
        expect(DefectOptionsSchema.parse(DEFECT_OPTIONS)).toEqual(options);
    });

    it('their keys sit under the production prefix', () => {
        for (const key of [
            productionKeys.batteries(),
            productionKeys.defectReasons(),
            productionKeys.phoneWorkplace('weld_1'),
        ]) {
            expect(key[0]).toBe(productionKeys.all[0]);
        }
        expect(productionKeys.phoneWorkplace('weld_1')).not.toEqual(
            productionKeys.phoneWorkplace('weld_2'),
        );
    });
});

describe('qrSheetUrl', () => {
    it('stays relative, so the session cookie goes with the <img>', () => {
        expect(qrSheetUrl()).toBe('/api/v1/production/workplaces/qr-sheet.png');
        expect(productionApi.qrSheetUrl().startsWith('/api/')).toBe(true);
    });

    it('carries a version when the caller needs a fresh sheet', () => {
        expect(qrSheetUrl(4)).toBe('/api/v1/production/workplaces/qr-sheet.png?v=4');
    });

    it('names a page once the shop is bigger than one sheet', () => {
        expect(qrSheetUrl(undefined, 2)).toBe('/api/v1/production/workplaces/qr-sheet.png?page=2');
        expect(qrSheetUrl(4, 2)).toBe('/api/v1/production/workplaces/qr-sheet.png?v=4&page=2');
    });
});

describe('productionKeys', () => {
    it('the `production` prefix reaches every production query', () => {
        // A `production` topic_update invalidates the prefix; a key outside it
        // would stay stale on the foreman's screen after a scan.
        for (const key of [
            productionKeys.station('weld_1'),
            productionKeys.workplaces(),
            productionKeys.settings(),
            productionKeys.dashboard('2026-09-11'),
            productionKeys.reconciliation('2026-09-11'),
            productionKeys.workerScans(17, '2026-09-11'),
            productionKeys.norms(17, '2026-09-11'),
        ]) {
            expect(productionKeys.all.every((segment, i) => key[i] === segment)).toBe(true);
        }
    });

    it('two days and two people are separate cache entries', () => {
        expect(productionKeys.dashboard('2026-09-10')).not.toEqual(
            productionKeys.dashboard('2026-09-11'),
        );
        expect(productionKeys.norms(17, '2026-09-11')).not.toEqual(
            productionKeys.norms(18, '2026-09-11'),
        );
        expect(productionKeys.workerScans(17, '2026-09-11')).not.toEqual(
            productionKeys.norms(17, '2026-09-11'),
        );
    });

    it('today’s counts are read under the overview prefix, not the production one', () => {
        // «Огляд» refreshes them on its own beat: a production-prefix key
        // would be swept by the foreman's invalidations and refetched
        // together with the production reads.
        expect(overviewKeys.productionToday()[0]).not.toBe(productionKeys.all[0]);
    });
});

describe('a person hidden from the reader («Ж-15c»)', () => {
    it('is a row with a word and no id in the printed labels', () => {
        const hidden = { worker_id: null, worker_name: 'приховано', count: 7 };
        expect(PrintedByWorkerSchema.parse(hidden)).toEqual(hidden);
    });

    it('is a foreman with a word and no id on a profile', () => {
        const foreman = PersonProfileSchema.shape.person.shape.foreman;
        const hidden = { id: null, full_name: 'приховано' };
        expect(foreman.parse(hidden)).toEqual(hidden);
    });
});
