import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';
import type { DefectOptions } from '@/types';

/**
 * QR production accounting (batch «З»): the stations, the phone binding, the
 * foreman's dashboard and the reconciliation against the paper day.
 *
 * Every shape here mirrors the batch contract of 11.09.2026 field for field,
 * and that is load-bearing rather than tidy: `validate` hands back the PARSED
 * payload on success, and zod strips any key a schema does not name — so a
 * field left out of a schema is a field no screen will ever see, silently.
 *
 * Stage codes are English enums and never Ukrainian. The words a worker reads
 * live in `features/production/stageLabels.ts`; the server sends codes, and a
 * station that printed a code it had not heard of would be the drift showing
 * up in Sentry the same evening, not a wrong word on the wall.
 *
 * Refusals need nothing here. `fetchClient` already throws `ApiError` with the
 * server's Ukrainian `detail` as its message, and the contract writes every
 * one of those sentences to be shown verbatim.
 */

const BASE = '/api/v1/production';

interface Envelope {
    status: string;
    data: unknown;
}

/** Where a unit stands now. `scrapped` is final; `defect` waits for the foreman. */
export const UnitStageSchema = z.enum([
    'assembled',
    'welded',
    'soldered',
    'ready',
    'defect',
    'scrapped',
]);
export type UnitStage = z.infer<typeof UnitStageSchema>;

/**
 * What one scan recorded. Deliberately a different list from `UnitStage`:
 * testing produces a verdict (`tested_ok` / `tested_defect`) rather than a
 * stage, and a reprint is an event that moves the unit nowhere.
 */
export const EventStageSchema = z.enum([
    'welded',
    'soldered',
    'tested_ok',
    'tested_defect',
    'reprint',
]);
export type EventStage = z.infer<typeof EventStageSchema>;

/** What a table is for. Null on the wire means a table that scans no stage. */
export const StationKindSchema = z.enum(['assembly', 'welding', 'soldering', 'testing']);
export type StationKind = z.infer<typeof StationKindSchema>;

export const ScanSourceSchema = z.enum(['station', 'handheld', 'manual']);
export type ScanSource = z.infer<typeof ScanSourceSchema>;

/** The two tasks norms and the reconciliation are counted in. */
export const ProductionTaskSchema = z.enum(['welding', 'soldering']);
export type ProductionTask = z.infer<typeof ProductionTaskSchema>;

export const WorkplaceSchema = z.object({
    id: z.number().int(),
    code: z.string(),
    station_kind: StationKindSchema.nullable(),
    label_uk: z.string(),
    is_active: z.boolean(),
    display_order: z.number().int(),
});
export type Workplace = z.infer<typeof WorkplaceSchema>;

/** Who is standing at a table now, as the station header draws them. */
export const BoundWorkerSchema = z.object({
    worker_id: z.number().int(),
    full_name: z.string(),
    unique_code: z.string().nullable(),
    post_label: z.string().nullable(),
    photo_version: z.number().int().nullable(),
    bound_at: z.string(),
});
export type BoundWorker = z.infer<typeof BoundWorkerSchema>;

/** The article the plant is making, which `/units` prints when none is named. */
export const CurrentBatterySchema = z.object({
    id: z.number().int(),
    name: z.string(),
    display_name: z.string().nullable(),
    norm: z.number().int(),
    norm_weld: z.number().int().nullable(),
});
export type CurrentBattery = z.infer<typeof CurrentBatterySchema>;

export const UnitViewSchema = z.object({
    id: z.number().int(),
    serial: z.string(),
    battery_id: z.number().int(),
    battery_name: z.string(),
    current_stage: UnitStageSchema,
    rework_pass: z.number().int(),
    defect_reason: z.string().nullable(),
    defect_stage: z.string().nullable(),
    created_at: z.string(),
});
export type UnitView = z.infer<typeof UnitViewSchema>;

export const ScanEventSchema = z.object({
    id: z.number().int(),
    serial: z.string(),
    battery_name: z.string(),
    stage: EventStageSchema,
    pass_no: z.number().int(),
    worker_id: z.number().int().nullable(),
    worker_name: z.string().nullable(),
    workplace_code: z.string().nullable(),
    scanned_at: z.string(),
    source: ScanSourceSchema,
    defect_reason: z.string().nullable(),
    defect_stage: z.string().nullable(),
});
export type ScanEvent = z.infer<typeof ScanEventSchema>;

/** The four event counts, shared by the worker page and the dashboard rows. */
const EventCountsSchema = z.object({
    welded: z.number().int(),
    soldered: z.number().int(),
    tested_ok: z.number().int(),
    tested_defect: z.number().int(),
});

/**
 * One station's whole screen in one answer.
 *
 * `today.assembled` is plant-wide, because a unit carries no workplace; the
 * other four are events recorded at THIS table today. A screen that put them
 * side by side under one heading would be comparing two different questions.
 */
export const StationViewSchema = z.object({
    workplace: WorkplaceSchema,
    binding: BoundWorkerSchema.nullable(),
    current_battery: CurrentBatterySchema.nullable(),
    today: EventCountsSchema.extend({ assembled: z.number().int() }),
    last_scan: ScanEventSchema.nullable(),
});
export type StationView = z.infer<typeof StationViewSchema>;

/**
 * What a scan or a test verdict produced.
 *
 * `message` is the station's own sentence — «Зараховано: …» or the warning
 * that nobody is bound — and the screen shows it as sent, so the wording is
 * decided in one place.
 */
export const ScanResultSchema = z.object({
    unit: UnitViewSchema,
    event: ScanEventSchema,
    credited: z
        .object({
            worker_id: z.number().int(),
            full_name: z.string(),
        })
        .nullable(),
    message: z.string(),
});
export type ScanResult = z.infer<typeof ScanResultSchema>;

/** A table named by its code and its sign, where the whole row is not needed. */
export const WorkplaceRefSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
});
export type WorkplaceRef = z.infer<typeof WorkplaceRefSchema>;

/**
 * The answer to a phone scanning a table's QR.
 *
 * `occupied` is an answer, not a refusal: the phone shows who holds the table
 * and offers to displace them, which is a second `/bind` with `displace`.
 */
export const BindResultSchema = z.object({
    result: z.enum(['bound', 'occupied']),
    binding: BoundWorkerSchema.nullable(),
    workplace: WorkplaceSchema,
    occupant: BoundWorkerSchema.nullable(),
    moved_from: WorkplaceRefSchema.nullable(),
});
export type BindResult = z.infer<typeof BindResultSchema>;

export const ReleaseResultSchema = z.object({
    released: z.boolean(),
    workplace: WorkplaceSchema.nullable(),
});
export type ReleaseResult = z.infer<typeof ReleaseResultSchema>;

export const CreateUnitsResultSchema = z.object({
    units: z.array(z.object({ serial: z.string() })),
    battery: CurrentBatterySchema,
    printer_label: z.string(),
});
export type CreateUnitsResult = z.infer<typeof CreateUnitsResultSchema>;

export const ReprintResultSchema = z.object({
    serial: z.string(),
    printer_label: z.string(),
});
export type ReprintResult = z.infer<typeof ReprintResultSchema>;

/** A row of «Робочі місця»: the table and whoever holds it now. */
export const WorkplaceWithBindingSchema = WorkplaceSchema.extend({
    binding: BoundWorkerSchema.nullable(),
});
export type WorkplaceWithBinding = z.infer<typeof WorkplaceWithBindingSchema>;

export const ProductionSettingsSchema = z.object({
    current_battery: CurrentBatterySchema.nullable(),
});
export type ProductionSettings = z.infer<typeof ProductionSettingsSchema>;

export const DefectShelfUnitSchema = UnitViewSchema.extend({
    defect_at: z.string(),
    found_by_name: z.string().nullable(),
});
export type DefectShelfUnit = z.infer<typeof DefectShelfUnitSchema>;

export const DashboardPersonSchema = z.object({
    worker_id: z.number().int(),
    full_name: z.string(),
    post_label: z.string().nullable(),
    photo_version: z.number().int().nullable(),
    workplace_code: z.string().nullable(),
    counts: EventCountsSchema,
    last_scan_at: z.string().nullable(),
    norm: z.object({
        percent: z.number().nullable(),
        without_norm: z.number().int(),
    }),
});
export type DashboardPerson = z.infer<typeof DashboardPersonSchema>;

/**
 * The foreman's floor.
 *
 * `wip` counts units by where they stand NOW and is not date-scoped (scrapped
 * units excluded); `ready_today` counts `tested_ok` events on the chosen day.
 * The two answer different questions and neither is derivable from the other.
 */
export const ProductionDashboardSchema = z.object({
    date: z.string(),
    current_battery: CurrentBatterySchema.nullable(),
    wip: z.array(
        z.object({
            battery_id: z.number().int(),
            battery_name: z.string(),
            assembled: z.number().int(),
            welded: z.number().int(),
            soldered: z.number().int(),
            ready: z.number().int(),
            defect: z.number().int(),
        }),
    ),
    ready_today: z.array(
        z.object({
            battery_id: z.number().int(),
            battery_name: z.string(),
            count: z.number().int(),
        }),
    ),
    defect_shelf: z.array(DefectShelfUnitSchema),
    people: z.array(DashboardPersonSchema),
    unattributed: z.number().int(),
});
export type ProductionDashboard = z.infer<typeof ProductionDashboardSchema>;

/**
 * Scans against the foreman's paper day, one row per person, article and task.
 *
 * Rows join on `worker_id`, never on names; a deleted worker's rows arrive
 * with `worker_id: null` and the server's own «картку видалено» as the name.
 */
export const ReconciliationRowSchema = z.object({
    worker_id: z.number().int().nullable(),
    full_name: z.string(),
    battery_name: z.string(),
    task: ProductionTaskSchema,
    scanned: z.number().int(),
    foreman: z.number().int(),
    delta: z.number().int(),
});
export type ReconciliationRow = z.infer<typeof ReconciliationRowSchema>;

export const ReconciliationSchema = z.object({
    date: z.string(),
    rows: z.array(ReconciliationRowSchema),
    totals: z.object({
        scanned: z.number().int(),
        foreman: z.number().int(),
        unattributed: z.number().int(),
        // Null on a day with no events at all: 0 % would read as «nobody bound».
        bind_rate: z.number().nullable(),
    }),
});
export type Reconciliation = z.infer<typeof ReconciliationSchema>;

export const WorkerScansSchema = z.object({
    worker: z.object({
        id: z.number().int(),
        full_name: z.string(),
    }),
    events: z.array(ScanEventSchema),
    counts: EventCountsSchema,
});
export type WorkerScans = z.infer<typeof WorkerScansSchema>;

/**
 * One line of the foreman's book for one person and day, as written.
 *
 * Raw `work_logs` rows, welding and soldering only, in written order (shift,
 * then row) — NOT consolidated. «Звірка» compares scans against these lines
 * after `consolidate_output` has merged them (per shift, the smaller of two
 * foremen's figures, scrap subtracted); the drilldown shows them unmerged so
 * a delta can be traced to the line that caused it.
 *
 * `time_period` is the tablet's half of the day (`MORNING` | `AFTERNOON` |
 * `EVENING`), kept an open string: an unknown value is shown as sent rather
 * than failing the whole list. `foreman_name` is null once the shift's
 * foreman card is gone (`ON DELETE SET NULL`).
 */
export const ForemanLineSchema = z.object({
    id: z.number().int(),
    shift_id: z.number().int(),
    foreman_name: z.string().nullable(),
    battery_name: z.string(),
    task: ProductionTaskSchema,
    amount: z.number().int(),
    time_period: z.string(),
    is_defect: z.boolean(),
    defect_reason: z.string().nullable(),
});
export type ForemanLine = z.infer<typeof ForemanLineSchema>;

export const NormArticleSchema = z.object({
    battery_id: z.number().int(),
    battery_name: z.string(),
    count: z.number().int(),
    norm: z.number().int().nullable(),
    percent: z.number().nullable(),
});
export type NormArticle = z.infer<typeof NormArticleSchema>;

export const NormTaskSchema = z.object({
    task: ProductionTaskSchema,
    percent: z.number().nullable(),
    without_norm: z.number().int(),
    articles: z.array(NormArticleSchema),
    over_norm_units: z.number().int(),
    bonus_kopecks: z.number().int(),
});
export type NormTask = z.infer<typeof NormTaskSchema>;

/** `source` says whether the day was counted from scans or from the foreman's paper. */
export const NormDaySchema = z.object({
    date: z.string(),
    worker_id: z.number().int(),
    source: z.enum(['scans', 'foreman']),
    tasks: z.array(NormTaskSchema),
    bonus_enabled: z.boolean(),
    threshold: z.number().int(),
});
export type NormDay = z.infer<typeof NormDaySchema>;

/**
 * One card of the assembly station's article picker (GET /batteries).
 *
 * The rows are the foreman tablet's `BatteryOptionSchema` row exactly — `id`
 * as a STRING, `weight`, `manufacturer`, `cell_code` — plus the two norms'
 * companions, so `BatteryPicker` takes them as they come. The station cannot
 * read the foreman route (it holds only the kiosk cookie), hence its own.
 *
 * Declared here rather than extended from `foreman.api.ts` on purpose: over
 * twenty tests mock that module with a factory that names only `foremanApi`,
 * and a runtime import of its schema would crash every one of them that
 * reaches a station screen. A test keeps the two field lists in step instead.
 * Note the `id` type: `createUnits` takes the number, so the screen converts.
 */
export const StationBatterySchema = z.object({
    id: z.string(),
    name: z.string(),
    norm: z.number(),
    weight: z.string().nullable(),
    manufacturer: z.string().nullable(),
    cell_code: z.string().nullable(),
    display_name: z.string().nullable(),
    norm_weld: z.number().int().nullable(),
});
export type StationBattery = z.infer<typeof StationBatterySchema>;

/**
 * The testing station's defect picker (GET /defect-reasons) — the foreman
 * route's shape: live reasons only, and the stages as an open list of strings
 * because the server derives them from the production phases.
 */
export const StationDefectOptionsSchema = z.object({
    reasons: z.array(z.object({ id: z.number().int(), code: z.string() })),
    stages: z.array(z.string()),
});

/**
 * What the phone shows at `/w/:code` before it offers any button.
 *
 * `occupant` is whoever holds THIS table now, the caller included, so the
 * screen can name them before offering to displace; `own_binding` is the
 * caller's open binding at ANOTHER table. An inactive table arrives with
 * `is_active: false` rather than as a refusal, and the screen says so.
 */
export const PhoneWorkplaceSchema = z.object({
    workplace: WorkplaceSchema,
    occupant: BoundWorkerSchema.nullable(),
    own_binding: WorkplaceRefSchema.nullable(),
});
export type PhoneWorkplace = z.infer<typeof PhoneWorkplaceSchema>;

export interface CreateUnitsBody {
    workplace_code: string;
    /** Omitted means «the current battery»; the server refuses when there is none. */
    battery_id?: number;
    quantity: number;
}

export interface ScanBody {
    serial: string;
    workplace_code: string;
    source?: ScanSource;
}

export interface TestResultBody {
    serial: string;
    workplace_code: string;
    verdict: 'ok' | 'defect';
    defect_reason?: string;
    defect_stage?: string;
}

export interface CreateWorkplaceBody {
    code: string;
    station_kind: StationKind | null;
    label_uk: string;
    display_order?: number;
}

/** Only the keys that changed: an absent key is «не чіпати» on this route. */
export type UpdateWorkplaceBody = Partial<{
    station_kind: StationKind | null;
    label_uk: string;
    is_active: boolean;
    display_order: number;
}>;

export interface DefectBody {
    defect_reason: string;
    defect_stage: string;
}

/** `?date=` when a day is named; absent means today in Kyiv, decided by the server. */
const dayQuery = (date?: string): string => (date ? `?date=${encodeURIComponent(date)}` : '');

const unitPath = (serial: string): string => `${BASE}/units/${encodeURIComponent(serial)}`;

/**
 * The printable sheet of table QR codes, as an `<img src>` or a link.
 *
 * Relative for the reason `catalogMediaUrl` is: a relative path rides the vite
 * proxy in development and nginx in production, same-origin both times, so
 * the session cookie goes with it and `img-src 'self'` allows it. The optional
 * `version` exists for the screen that has just added a table and needs the
 * browser to fetch the sheet again rather than show the one it already has.
 */
export function qrSheetUrl(version?: string | number): string {
    const tail = version === undefined ? '' : `?v=${encodeURIComponent(String(version))}`;
    return `${BASE}/workplaces/qr-sheet.png${tail}`;
}

export const productionApi = {
    /** One station's screen. Behind the kiosk cookie and the factory LAN. */
    getStation: async (code: string): Promise<StationView> => {
        const res = await api.get<Envelope>(`${BASE}/station/${encodeURIComponent(code)}`);
        return validate(StationViewSchema, res.data, 'production/station');
    },

    /** Mint serials and queue one label per unit at the assembly table. */
    createUnits: async (body: CreateUnitsBody): Promise<CreateUnitsResult> => {
        const res = await api.post<Envelope>(`${BASE}/units`, body);
        return validate(CreateUnitsResultSchema, res.data, 'production/units');
    },

    reprint: async (serial: string, workplaceCode: string): Promise<ReprintResult> => {
        const res = await api.post<Envelope>(`${unitPath(serial)}/reprint`, {
            workplace_code: workplaceCode,
        });
        return validate(ReprintResultSchema, res.data, 'production/units/reprint');
    },

    scan: async (body: ScanBody): Promise<ScanResult> => {
        const res = await api.post<Envelope>(`${BASE}/scan`, body);
        return validate(ScanResultSchema, res.data, 'production/scan');
    },

    /** The testing table's verdict. `defect` carries the reason and the stage it came from. */
    testResult: async (body: TestResultBody): Promise<ScanResult> => {
        const res = await api.post<Envelope>(`${BASE}/test-result`, body);
        return validate(ScanResultSchema, res.data, 'production/test-result');
    },

    /**
     * Take a table from a phone. `displace` is sent only when the worker has
     * already been shown who holds it and chose to take it anyway, and then
     * with the id of the person shown: somebody else at the table by the time
     * the request lands comes back `occupied` instead of being released.
     */
    bind: async (
        workplaceCode: string,
        displace?: boolean,
        expectedOccupantId?: number,
    ): Promise<BindResult> => {
        const res = await api.post<Envelope>(`${BASE}/bind`, {
            workplace_code: workplaceCode,
            ...(displace === undefined ? {} : { displace }),
            ...(expectedOccupantId === undefined
                ? {}
                : { expected_occupant_id: expectedOccupantId }),
        });
        return validate(BindResultSchema, res.data, 'production/bind');
    },

    /** Leave whatever table this phone's worker holds. The route takes no body. */
    release: async (): Promise<ReleaseResult> => {
        const res = await api.post<Envelope>(`${BASE}/release`);
        return validate(ReleaseResultSchema, res.data, 'production/release');
    },

    getWorkplaces: async (): Promise<WorkplaceWithBinding[]> => {
        const res = await api.get<Envelope>(`${BASE}/workplaces`);
        return validateList(WorkplaceWithBindingSchema, res.data ?? [], 'production/workplaces');
    },

    createWorkplace: async (body: CreateWorkplaceBody): Promise<Workplace> => {
        const res = await api.post<Envelope>(`${BASE}/workplaces`, body);
        return validate(WorkplaceSchema, res.data, 'production/workplaces/create');
    },

    updateWorkplace: async (id: number, patch: UpdateWorkplaceBody): Promise<Workplace> => {
        const res = await api.put<Envelope>(
            `${BASE}/workplaces/${encodeURIComponent(String(id))}`,
            patch,
        );
        return validate(WorkplaceSchema, res.data, 'production/workplaces/update');
    },

    qrSheetUrl,

    getSettings: async (): Promise<ProductionSettings> => {
        const res = await api.get<Envelope>(`${BASE}/settings`);
        return validate(ProductionSettingsSchema, res.data, 'production/settings');
    },

    /** Null clears it: every station then asks for an article before printing. */
    setCurrentBattery: async (batteryId: number | null): Promise<ProductionSettings> => {
        const res = await api.put<Envelope>(`${BASE}/current-battery`, { battery_id: batteryId });
        return validate(ProductionSettingsSchema, res.data, 'production/current-battery');
    },

    getDashboard: async (date?: string): Promise<ProductionDashboard> => {
        const res = await api.get<Envelope>(`${BASE}/dashboard${dayQuery(date)}`);
        return validate(ProductionDashboardSchema, res.data, 'production/dashboard');
    },

    getReconciliation: async (date?: string): Promise<Reconciliation> => {
        const res = await api.get<Envelope>(`${BASE}/reconcile${dayQuery(date)}`);
        return validate(ReconciliationSchema, res.data, 'production/reconcile');
    },

    getWorkerScans: async (workerId: number, date?: string): Promise<WorkerScans> => {
        const res = await api.get<Envelope>(
            `${BASE}/worker/${encodeURIComponent(String(workerId))}${dayQuery(date)}`,
        );
        return validate(WorkerScansSchema, res.data, 'production/worker');
    },

    /** The foreman's raw lines for one person and day. Unknown card: the server's 404 sentence. */
    getForemanLines: async (workerId: number, date?: string): Promise<ForemanLine[]> => {
        const res = await api.get<Envelope>(
            `${BASE}/worker/${encodeURIComponent(String(workerId))}/foreman-lines${dayQuery(date)}`,
        );
        return validateList(ForemanLineSchema, res.data ?? [], 'production/worker/foreman-lines');
    },

    getNorms: async (workerId: number, date?: string): Promise<NormDay> => {
        const res = await api.get<Envelope>(
            `${BASE}/norms/${encodeURIComponent(String(workerId))}${dayQuery(date)}`,
        );
        return validate(NormDaySchema, res.data, 'production/norms');
    },

    markDefect: async (serial: string, body: DefectBody): Promise<UnitView> => {
        const res = await api.post<Envelope>(`${unitPath(serial)}/defect`, body);
        return validate(UnitViewSchema, res.data, 'production/units/defect');
    },

    /** Open a defective unit for another pass. */
    rework: async (serial: string): Promise<UnitView> => {
        const res = await api.post<Envelope>(`${unitPath(serial)}/rework`);
        return validate(UnitViewSchema, res.data, 'production/units/rework');
    },

    scrap: async (serial: string): Promise<UnitView> => {
        const res = await api.post<Envelope>(`${unitPath(serial)}/scrap`);
        return validate(UnitViewSchema, res.data, 'production/units/scrap');
    },

    /** The assembly picker's cards. Behind the kiosk cookie, like the station itself. */
    getStationBatteries: async (): Promise<StationBattery[]> => {
        const res = await api.get<Envelope>(`${BASE}/batteries`);
        return validateList(StationBatterySchema, res.data ?? [], 'production/batteries');
    },

    /** The testing station's reasons and stages, typed as the foreman picker already takes them. */
    getDefectReasons: async (): Promise<DefectOptions> => {
        const res = await api.get<Envelope>(`${BASE}/defect-reasons`);
        return validate(StationDefectOptionsSchema, res.data, 'production/defect-reasons');
    },

    /**
     * The phone's first read of a table. Unknown code is the server's 404
     * sentence, surfaced by `ApiError` like every other refusal here.
     */
    getWorkplaceForPhone: async (code: string): Promise<PhoneWorkplace> => {
        const res = await api.get<Envelope>(`${BASE}/workplace/${encodeURIComponent(code)}`);
        return validate(PhoneWorkplaceSchema, res.data, 'production/workplace');
    },
};
