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
    /**
     * Who may take this table («О-4»), by post code. Null is «anyone», which
     * is what every table says until a foreman narrows one — and `[]` never
     * arrives, because the server stores one spelling of «anyone».
     *
     * Defaulted rather than required: the key is new, and a screen drawn from
     * a fixture written before it must still parse.
     */
    allowed_posts: z.array(z.string()).nullable().default(null),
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

/**
 * Which machine this table's labels come off, and whether it will print now
 * («М-5»). Null for a table that mints nothing — a welder has no print button,
 * and naming a printer beside it would name a thing he cannot use.
 *
 * `own` false means the plant's machine in the server room prints for this
 * table; the label is that machine's real name, so nobody waits at the wrong
 * room. The three `agent_*` states each name their own repair on screen: the
 * enrolment is missing, the table's PC is off the network, or the PC is up and
 * does not see the printer.
 */
export const PrinterStateSchema = z.enum([
    'ok',
    'none',
    'agent_pending',
    'agent_offline',
    'agent_no_device',
]);
export type PrinterState = z.infer<typeof PrinterStateSchema>;

export const TablePrinterSchema = z.object({
    label_uk: z.string(),
    own: z.boolean(),
    state: PrinterStateSchema,
    detail: z.string().nullable(),
    last_seen_at: z.string().nullable(),
});
export type TablePrinter = z.infer<typeof TablePrinterSchema>;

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
 * `today.printed` is plant-wide, because a unit carries no workplace; the
 * other four are events recorded at THIS table today. A screen that put them
 * side by side under one heading would be comparing two different questions.
 * It counts labels minted, not packs built — the name says so since «П-0».
 */
export const StationViewSchema = z.object({
    workplace: WorkplaceSchema,
    /**
     * The same restriction in Ukrainian, for the line the wall draws («О-4»).
     * Empty means the table is open, and then the screen says nothing: a table
     * that admits everyone needs no notice.
     */
    allowed_posts_labels: z.array(z.string()).default([]),
    /**
     * The stage this table records right now («О-4»).
     *
     * Equal to `workplace.station_kind` for a table that has one; for a table
     * without a kind it is the trade of whoever is bound, which is the answer
     * `record_scan` will give when the scanner fires. The screen routes on
     * this, never on `station_kind` — otherwise a bound welder at a kind-less
     * bench would read «ще не налаштований» over a table that accepts his
     * next scan.
     */
    effective_kind: StationKindSchema.nullable().default(null),
    /**
     * The base the table's own sticker carries, so a screen with nobody at it
     * can draw that sticker itself: `/workplaces/{id}/qr.png` sits behind
     * MANAGE_PRODUCTION and a station holds nothing but the kiosk cookie.
     */
    qr_base_url: z.string().default(''),
    binding: BoundWorkerSchema.nullable(),
    current_battery: CurrentBatterySchema.nullable(),
    today: EventCountsSchema.extend({ printed: z.number().int() }),
    last_scan: ScanEventSchema.nullable(),
    printer: TablePrinterSchema.nullable(),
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

/**
 * What a run of labels actually did («М-1»).
 *
 * Printing stopped being fire-and-forget the moment a printer stood on a
 * table's own PC: `printed` is the serials the machine acknowledged, and
 * `unprinted` the ones it owes. `printed` is null for the three machines in
 * the server room — they never acknowledge anything, and a number nobody
 * measured is not one to draw.
 *
 * `run_id` is what «Надрукувати решту» is pressed with, so the screen holds a
 * number instead of searching for its own run afterwards.
 */
const RunOutcomeSchema = {
    run_id: z.number().int(),
    printer_label: z.string(),
    printed: z.array(z.string()).nullable(),
    unprinted: z.array(z.string()),
    detail: z.string().nullable(),
};

export const CreateUnitsResultSchema = z.object({
    units: z.array(z.object({ serial: z.string() })),
    battery: CurrentBatterySchema,
    ...RunOutcomeSchema,
});
export type CreateUnitsResult = z.infer<typeof CreateUnitsResultSchema>;

export const ReprintResultSchema = z.object({
    serial: z.string(),
    ...RunOutcomeSchema,
});
export type ReprintResult = z.infer<typeof ReprintResultSchema>;

/** «Надрукувати решту»: the retry is a run of its own, with its own id. */
export const FinishRunResultSchema = z.object(RunOutcomeSchema);
export type FinishRunResult = z.infer<typeof FinishRunResultSchema>;

/** A row of «Робочі місця»: the table and whoever holds it now. */
export const WorkplaceWithBindingSchema = WorkplaceSchema.extend({
    binding: BoundWorkerSchema.nullable(),
    /**
     * The machine this table's unit labels come off, or null for the plant's
     * own («М-6»). Named as well as pointed at, so a select can draw a printer
     * that has since been switched off instead of an empty box beside a table
     * that does print.
     */
    printer_id: z.number().int().nullable(),
    printer_label: z.string().nullable(),
});
export type WorkplaceWithBinding = z.infer<typeof WorkplaceWithBindingSchema>;

/**
 * The machines a table may be pointed at, and the one that prints without a pointer.
 *
 * Deliberately thinner than the printers tab's own row: no key, no hostname,
 * no heartbeat. Choosing where a table prints is `manage_production`; the
 * agent behind that printer belongs to `manage_system`, and the two screens
 * carry exactly what their right pays for.
 */
export const TablePrinterChoiceSchema = z.object({
    id: z.number().int(),
    label_uk: z.string(),
    is_active: z.boolean(),
});
export type TablePrinterChoice = z.infer<typeof TablePrinterChoiceSchema>;

export const TablePrinterChoicesSchema = z.object({
    printers: z.array(TablePrinterChoiceSchema),
    /** What prints for a table without a printer of its own. Null when nothing does. */
    fallback_label: z.string().nullable(),
});
export type TablePrinterChoices = z.infer<typeof TablePrinterChoicesSchema>;

/**
 * One post the «Хто працює за столом» control may tick («О-4»).
 *
 * `trade` is the dictionary's own answer, not a map written in the browser:
 * it is what the two presets («Зварники», «Паяльники») tick, and a post the
 * server names no trade for is reached by hand. A second copy here is how
 * `SENIOR_TRADES` and `TRADE_GROUPS` came to disagree about who is a solderer.
 */
export const PostOptionSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    is_trainee: z.boolean(),
    trade: z.enum(['welder', 'solderer']).nullable(),
});
export type PostOption = z.infer<typeof PostOptionSchema>;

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
    // `printed` is not a scan — it is the labels this person minted («М-5»).
    // Until then whoever fills the cell holders had a row of dashes on this
    // board, because minting leaves no `stage_event` behind. It was called
    // `assembled` until «П-0», which is how the board came to say thirteen
    // packs were built when thirteen stickers had been printed.
    counts: EventCountsSchema.extend({ printed: z.number().int() }),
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
    /**
     * Whom this screen last drew as holding the table. The wall has no session
     * of its own, so it says what it showed, and a table that changed hands
     * since is answered rather than credited to the newcomer («О-9»). Omitted
     * asserts nothing, the way `expected_occupant_id` does on a bind.
     */
    expected_worker_id?: number;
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
    /** Who may take the table. Absent and null both mean «anyone» («О-4»). */
    allowed_posts?: string[] | null;
}

/**
 * Only the keys that changed: an absent key is «не чіпати» on this route.
 *
 * `printer_id: null` is the exception and a real answer — it detaches the
 * table's own printer and sends its labels back to the plant's machine.
 */
export type UpdateWorkplaceBody = Partial<{
    station_kind: StationKind | null;
    label_uk: string;
    is_active: boolean;
    display_order: number;
    printer_id: number | null;
    /**
     * The restriction, rewritten whole («О-4»). `[]` and null both open the
     * table again — the server stores one spelling of «anyone», so a screen
     * may send whichever it has.
     */
    allowed_posts: string[] | null;
}>;

export interface DefectBody {
    defect_reason: string;
    defect_stage: string;
}

/** One article's share of the labels printed over the range. */
export const PrintedByBatterySchema = z.object({
    battery_id: z.number().int(),
    battery_name: z.string(),
    count: z.number().int(),
});

/** One person's share. A label minted at a free table belongs to nobody and is
    counted in `unattributed` instead, never spread over these rows. */
export const PrintedByWorkerSchema = z.object({
    worker_id: z.number().int(),
    worker_name: z.string(),
    count: z.number().int(),
});

/**
 * One press of a print button.
 *
 * `printed` is null for a run on a server printer: those machines never
 * acknowledge a label, so the count is unknown rather than zero, and the card
 * writes «—» where a number would lie. `unprinted` is how many serials an
 * agent run did not confirm — non-zero means the run stopped half-way.
 */
export const PrintedRunSchema = z.object({
    id: z.number().int(),
    created_at: z.string(),
    worker_id: z.number().int().nullable(),
    worker_name: z.string().nullable(),
    workplace_code: z.string().nullable(),
    printer_code: z.string(),
    source: z.string(),
    requested: z.number().int(),
    printed: z.number().int().nullable(),
    unprinted: z.number().int(),
});
export type PrintedRun = z.infer<typeof PrintedRunSchema>;

/**
 * How many unit labels were printed over a range, by whom and for what
 * («П-0», 19.09.2026).
 *
 * Two counts that are not the same number and must not be added: `total` is
 * the labels themselves (minted serials), `requested_total` is what the
 * buttons asked for across `runs_total` presses. A reprint asks again for a
 * serial that already exists, so the second figure runs ahead of the first.
 *
 * `runs_shown` against `runs_limit` says whether the list below the totals is
 * the whole range or its newest slice — the totals always count every run.
 */
export const PrintedLabelsSchema = z.object({
    start: z.string(),
    end: z.string(),
    total: z.number().int(),
    unattributed: z.number().int(),
    runs_total: z.number().int(),
    requested_total: z.number().int(),
    runs_shown: z.number().int(),
    runs_limit: z.number().int(),
    by_battery: z.array(PrintedByBatterySchema),
    by_worker: z.array(PrintedByWorkerSchema),
    runs: z.array(PrintedRunSchema),
});
export type PrintedLabels = z.infer<typeof PrintedLabelsSchema>;

/** `?date=` when a day is named; absent means today in Kyiv, decided by the server. */
const dayQuery = (date?: string): string => (date ? `?date=${encodeURIComponent(date)}` : '');

const unitPath = (serial: string): string => `${BASE}/units/${encodeURIComponent(serial)}`;

/**
 * One table's own sticker («М-4»), for a code that wore out on the floor.
 *
 * A URL and not a call: the browser opens the PNG in a tab and the office
 * printer does the rest. No version parameter — the route answers `no-store`,
 * because a table renamed a minute ago must be on the card printed now.
 */
export function workplaceQrUrl(id: number): string {
    return `${BASE}/workplaces/${encodeURIComponent(String(id))}/qr.png`;
}

/**
 * How many tables one printed sheet holds, mirroring the server's `PAGE_SIZE`.
 *
 * The screen needs the number before it asks for anything: the sheet is opened
 * by a plain link, not fetched, so the count of pages has to come from the
 * list of tables the card already holds. The server decides the same number
 * again and refuses a page past the end, so the two can only disagree for as
 * long as it takes the list to refresh.
 */
export const QR_SHEET_PAGE_SIZE = 35;

/**
 * The printable sheet of table QR codes, as an `<img src>` or a link.
 *
 * Relative for the reason `catalogMediaUrl` is: a relative path rides the vite
 * proxy in development and nginx in production, same-origin both times, so
 * the session cookie goes with it and `img-src 'self'` allows it. The optional
 * `version` exists for the screen that has just added a table and needs the
 * browser to fetch the sheet again rather than show the one it already has;
 * `page` is which sheet of a shop past `QR_SHEET_PAGE_SIZE` tables to print
 * («О-3»), counted from 1 and left out for a shop that fits one.
 */
export function qrSheetUrl(version?: string | number, page?: number): string {
    const params = new URLSearchParams();
    if (version !== undefined) params.set('v', String(version));
    if (page !== undefined) params.set('page', String(page));
    const tail = params.toString();
    return `${BASE}/workplaces/qr-sheet.png${tail ? `?${tail}` : ''}`;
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

    /** Which printers a table may be sent to, and what prints when none is chosen. */
    getTablePrinters: async (): Promise<TablePrinterChoices> => {
        const res = await api.get<Envelope>(`${BASE}/printers`);
        return validate(TablePrinterChoicesSchema, res.data, 'production/printers');
    },

    /** The posts a table may be narrowed to, with the trade each preset ticks. */
    getPostOptions: async (): Promise<PostOption[]> => {
        const res = await api.get<Envelope>(`${BASE}/posts`);
        return validateList(PostOptionSchema, res.data ?? [], 'production/posts');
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
    workplaceQrUrl,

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

    /**
     * The printed-label card's range («П-0»). Both ends are Kyiv days and both
     * are inclusive; a range past the server's ceiling comes back as its own
     * Ukrainian sentence on a 422, which the card shows verbatim.
     */
    getPrinted: async (start: string, end: string): Promise<PrintedLabels> => {
        const query = `?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
        const res = await api.get<Envelope>(`${BASE}/printed${query}`);
        return validate(PrintedLabelsSchema, res.data, 'production/printed');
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

    /**
     * «Надрукувати решту» at the wall: the run is addressed by its id and the
     * table by the station's own cookie, so anybody standing there may finish
     * a run somebody else started and then walked away from.
     */
    finishRun: async (runId: number, workplaceCode: string): Promise<FinishRunResult> => {
        const res = await api.post<Envelope>(`${BASE}/runs/${runId}/finish`, {
            workplace_code: workplaceCode,
        });
        return validate(FinishRunResultSchema, res.data, 'production/runs/finish');
    },

    // ---------------------------------------------------------------------
    // The phone, at the table its holder is standing at («М-5»)
    //
    // No workplace code travels in any of these: the caller's own open binding
    // IS the table, so there is nothing on the wire to point at somebody
    // else's bench. The gate is the factory LAN plus the worker cookie — the
    // same one `/bind` asks for, because paper is at stake here too.
    // ---------------------------------------------------------------------

    /** The picker's cards for the phone — the very list the wall reads. */
    getMyTableBatteries: async (): Promise<StationBattery[]> => {
        const res = await api.get<Envelope>(`${BASE}/my-table/batteries`);
        return validateList(StationBatterySchema, res.data ?? [], 'production/my-table/batteries');
    },

    createMyTableUnits: async (
        batteryId: number | null,
        quantity: number,
    ): Promise<CreateUnitsResult> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/units`, {
            battery_id: batteryId ?? undefined,
            quantity,
        });
        return validate(CreateUnitsResultSchema, res.data, 'production/my-table/units');
    },

    /** One label again, for a sticker that came out and got scuffed. */
    reprintMyTableUnit: async (serial: string): Promise<ReprintResult> => {
        const res = await api.post<Envelope>(
            `${BASE}/my-table/units/${encodeURIComponent(serial)}/reprint`,
        );
        return validate(ReprintResultSchema, res.data, 'production/my-table/reprint');
    },

    /** The run's own author finishing it, at the table it was run at. */
    finishMyTableRun: async (runId: number): Promise<FinishRunResult> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/runs/${runId}/finish`);
        return validate(FinishRunResultSchema, res.data, 'production/my-table/runs/finish');
    },
};
