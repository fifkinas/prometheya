import { z } from 'zod';

import { api } from '@/api/client';
import { DayRefusalsSchema, PeriodRefusalsSchema, RefusalRowSchema } from '@/api/refusals.schema';
import type { PeriodRefusals } from '@/api/refusals.schema';
import { validate, validateList } from '@/api/validate';
import { BatteryColorSchema, type BatteryColor } from '@/lib/batteryColor';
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

/**
 * Where a unit stands now.
 *
 * `printed` is the first stage and is not work at all: the serial exists and
 * its sticker came off the roll («П-1», 20.09.2026). `assembled` is what the
 * assembly bench records when it scans that sticker on a filled holder — so
 * the two of them are the paper and the pack, and the board can finally tell
 * them apart. `discarded` is a label binned unused («П-8»), kept as a row so
 * that no bench ever accepts it again. `scrapped` is final; `defect` waits
 * for the foreman.
 */
export const UnitStageSchema = z.enum([
    'printed',
    'assembled',
    'welded',
    'soldered',
    'ready',
    // «ЗВ-3»: through the packing table, after «ВТК».
    'packed',
    'defect',
    'scrapped',
    'discarded',
]);
export type UnitStage = z.infer<typeof UnitStageSchema>;

/**
 * What one scan recorded. Deliberately a different list from `UnitStage`:
 * testing produces a verdict (`tested_ok` / `tested_defect`) rather than a
 * stage, and a reprint is an event that moves the unit nowhere. `printed`
 * and `discarded` are absent for the same reason — nobody scans a blank.
 */
export const EventStageSchema = z.enum([
    'assembled',
    'welded',
    'soldered',
    'tested_ok',
    'tested_defect',
    'reprint',
    // «ЗВ-3»: the packing table's scan — listed with a person's day, never paid.
    'packed',
]);
export type EventStage = z.infer<typeof EventStageSchema>;

/**
 * What a table is for. Null on the wire means a table that scans no stage.
 * `packing` («ЗВ-3») scans and counts, and has no norm, no clock and no label.
 */
export const StationKindSchema = z.enum(['assembly', 'welding', 'soldering', 'testing', 'packing']);
export type StationKind = z.infer<typeof StationKindSchema>;

/** `found` («КЯ-1»): a defect put aside at a work table — nobody's testing work. */
export const ScanSourceSchema = z.enum(['station', 'handheld', 'manual', 'found']);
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
    /**
     * When the table first worked («Я-19» D1); null is «never». Until then its
     * code may change and `can_delete` is true. Defaulted: a fixture written
     * before «Я-19» must still parse.
     */
    first_on_at: z.string().nullable().default(null),
    can_delete: z.boolean().default(false),
    /**
     * Who may take this table («О-4»), by post code. Null is «anyone», which
     * is what every table says until a foreman narrows one — and `[]` never
     * arrives, because the server stores one spelling of «anyone».
     *
     * Defaulted rather than required: the key is new, and a screen drawn from
     * a fixture written before it must still parse.
     */
    allowed_posts: z.array(z.string()).nullable().default(null),
    /** The sentence a change came back with (a printer dropped with the stage, «Я-19» D9). */
    notice: z.string().nullish(),
});
export type Workplace = z.infer<typeof WorkplaceSchema>;

/**
 * Who is standing at a table now, as the station header draws them.
 *
 * Never the payroll number («И-6h»): it is half of the table-PIN login and is
 * issued in sequence.
 *
 * `seat_id` is the sitting itself («Ж-15c»), new every time anybody sits
 * down. Every comparison, React key and cache key about a seat uses it, and a
 * displacing request names it. `worker_id` is null for a person this reader
 * sees as «приховано», and the table is held all the same: the id answers
 * only «is it me» on a phone, where nobody is masked from himself, and the
 * photo.
 */
export const BoundWorkerSchema = z.object({
    seat_id: z.number().int(),
    worker_id: z.number().int().nullable(),
    full_name: z.string(),
    post_label: z.string().nullable(),
    photo_version: z.number().int().nullable(),
    bound_at: z.string(),
});
export type BoundWorker = z.infer<typeof BoundWorkerSchema>;

/**
 * An article's colour («Ж-8»): the fill and the text drawn on it, both CSS
 * colours the server chose. Optional everywhere it appears, so a server from
 * before the field still parses and the screen falls back to a neutral
 * surface. One schema, kept in `lib/batteryColor.ts` beside the rule that
 * computes it; re-exported here for the station screens that import it from
 * this module.
 */
export { BatteryColorSchema, type BatteryColor };

/** The article the plant is making, which `/units` prints when none is named. */
export const CurrentBatterySchema = z.object({
    id: z.number().int(),
    name: z.string(),
    display_name: z.string().nullable(),
    norm: z.number().int(),
    norm_weld: z.number().int().nullable(),
    color: BatteryColorSchema.nullish(),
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
    // «С-2»: the table's PC is configured to emulate; a run is refused with
    // the server's sentence in `detail`, except on a bench.
    'agent_mock',
    // «Т-3»: a network printer silent for three sweeps of the poller; `detail`
    // names its address and the cable.
    'unreachable',
]);
export type PrinterState = z.infer<typeof PrinterStateSchema>;

export const TablePrinterSchema = z.object({
    label_uk: z.string(),
    own: z.boolean(),
    state: PrinterStateSchema,
    detail: z.string().nullable(),
    /**
     * «ПГ-1»: the header strip's form of `detail` («Принтер: ПК вимкнений з 17:41»).
     * Optional: a server from before it sends none, and the strip then draws
     * the old line.
     */
    short: z.string().nullish(),
    /**
     * «Р-27t»: the errand on one line, the cause and the repair, for a station
     * screen too short for `detail`. Optional: an older server sends none, and
     * the long sentence then stays.
     */
    folded: z.string().nullish(),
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

/** The four families a tempo is read in; both testing verdicts are one («П-6»). */
export const TempoFamilySchema = z.enum(['assembled', 'welded', 'soldered', 'testing']);

/**
 * One person's day at one stage family, read from the median («П-6»).
 *
 * `median_seconds` is the tempo; a gap longer than `threshold_seconds`
 * (three medians, never under ten minutes) was a break. The server sends
 * null, never zeros, under two intervals.
 */
export const TempoSchema = z.object({
    stage: TempoFamilySchema,
    n: z.number().int(),
    median_seconds: z.number(),
    threshold_seconds: z.number(),
    active_seconds: z.number(),
    break_seconds: z.number(),
    breaks: z.number().int(),
});
export type Tempo = z.infer<typeof TempoSchema>;

/**
 * «До норми» («У-5», «У-5a»): the task the person is on now, counted down in
 * units of the article in hand and timed by their own median. `norm` null is
 * «не задано» and nothing else is counted; `seconds_left` null is a day with
 * no tempo yet. The three money fields come only to the person's own phone —
 * the wall's copy leaves them off (`Backend/services/production_service.py`).
 */
export const NormClockSchema = z.object({
    task: z.enum(['assembly', 'welding', 'soldering', 'testing']),
    battery_id: z.number().int(),
    battery_name: z.string(),
    norm: z.number().int().nullable(),
    packs_left: z.number().int().nullable(),
    seconds_left: z.number().int().nullable(),
    tempo_seconds: z.number().nullable(),
    packs_to_premium: z.number().int().nullable(),
    finish_at: z.string().nullable().default(null),
    segments: z
        .array(
            z.object({
                task: z.string(),
                battery_id: z.number().int(),
                battery_name: z.string(),
                start: z.string(),
                end: z.string(),
                packs: z.number().int(),
                fraction: z.number().nullable(),
            }),
        )
        .default([]),
});
export type NormClock = z.infer<typeof NormClockSchema>;

/**
 * What a person's day strip draws on every scan («КЯ-15»), on management's
 * day read and the phone's own alike. Optional: an older server sends none.
 */
export const TimelineEventFields = {
    /** The id of the first scan of the pile this one is in; null outside a pile of two or more. */
    batch_head: z.number().int().nullable().optional(),
    /** Whether the scan is in `counts` — a desk decision and a found defect are not. */
    counted: z.boolean().optional(),
    /** The stage family the tick is coloured by; null for a reprint. */
    family: TempoFamilySchema.nullable().optional(),
    /** The table's own name, «Зварка 1_0»; the lane's label. */
    workplace_label: z.string().nullable().optional(),
    battery_id: z.number().int().optional(),
    /** «Ж-8»: the article's colour, drawn under the tick when the day holds several. */
    battery_color: BatteryColorSchema.nullable().optional(),
};

/** The day the strip is drawn against («КЯ-15»): the same fields on both day reads. */
export const DayFrameFields = {
    /** The plant's breaks in force that day; the deducted ones are bands behind the strip. */
    breaks_schedule: z
        .array(
            z.object({
                name: z.string(),
                start: z.string(),
                end: z.string(),
                deducted: z.boolean(),
            }),
        )
        .optional(),
    /** The article's norm per stage family; null when the day's articles of a family differ. */
    family_norms: z.record(z.string(), z.number().int().nullable()).optional(),
    norm_articles: z
        .array(
            z.object({
                family: TempoFamilySchema,
                battery_name: z.string(),
                count: z.number().int(),
                norm: z.number().int().nullable(),
            }),
        )
        .optional(),
    /** The people board's percent and the balance's Δ of the day. */
    day_norm: z
        .object({
            percent: z.number().nullable(),
            without_norm: z.number().int(),
            delta_percent: z.number().nullable(),
            source: z.enum(['scans', 'foreman']),
        })
        .optional(),
    /** The settled mark and the door's first entry; null when neither exists. */
    attendance: z
        .object({
            is_present: z.boolean().nullable(),
            hours: z.number().int().nullable(),
            minutes: z.number().int().nullable(),
            start: z.string().nullable(),
        })
        .nullable()
        .optional(),
};

/** «КЯ-15»: the days of a range with scans, oldest first — where ‹ and › go. */
export const ScanDaysSchema = z.array(z.object({ day: z.string(), count: z.number().int() }));
export type ScanDays = z.infer<typeof ScanDaysSchema>;

export const ScanEventSchema = z.object({
    id: z.number().int(),
    serial: z.string(),
    battery_name: z.string(),
    stage: EventStageSchema,
    pass_no: z.number().int(),
    worker_id: z.number().int().nullable(),
    worker_name: z.string().nullable(),
    /**
     * The station's `last_scan` only («Ж-15c»): the open sitting when this scan
     * is of it, null when it is somebody else's or from before they sat down.
     */
    seat_id: z.number().int().nullable().optional(),
    workplace_code: z.string().nullable(),
    scanned_at: z.string(),
    source: ScanSourceSchema,
    defect_reason: z.string().nullable(),
    defect_stage: z.string().nullable(),
    /**
     * A person's day only («П-6»): the seconds one pack took. Since «КЯ-11» a
     * pile scanned within a minute is one batch, and every pack of it carries
     * the gap before the pile, breaks deducted, divided by the pile's size.
     */
    interval_seconds: z.number().nullable().optional(),
    /** …and whether that gap was a break by the person's own median — on the pile's first scan only. */
    is_break: z.boolean().optional(),
    /** «КЯ-11»: on the first scan of a batch, how many packs it holds; null on the rest. */
    batch_size: z.number().int().nullable().optional(),
    ...TimelineEventFields,
});
export type ScanEvent = z.infer<typeof ScanEventSchema>;

/**
 * The five event counts, shared by the worker page and the dashboard rows.
 *
 * `assembled` joined them with «П-1»: the assembly bench scans now, so the
 * person who fills cell holders has a figure here like everybody else.
 */
const EventCountsSchema = z.object({
    assembled: z.number().int(),
    welded: z.number().int(),
    soldered: z.number().int(),
    tested_ok: z.number().int(),
    tested_defect: z.number().int(),
});

/**
 * Today's plan for one table («И-6d»), from the personnel board: who may sit
 * here by name, or by post, and the card's note. Null for a table anyone may
 * take that carries no note. `reserved` = the plan names people or posts,
 * and then nobody displaces the person at the table by his own scan. No
 * payroll number rides it: the wall draws initials, the phone the face
 * («И-6» review, 18.10.2026).
 */
export const TablePlanSchema = z.object({
    people: z.array(
        z.object({
            worker_id: z.number().int(),
            full_name: z.string(),
            /** «Р-27n»: the person's own post, for the free table's screen. */
            post_label: z.string().nullish(),
            photo_version: z.number().int().nullable(),
        }),
    ),
    posts: z.array(z.string()),
    note: z.string().nullable(),
    frame_label: z.string().nullable(),
    reserved: z.boolean(),
    /** «Р-27n»: who saved today's own plan, only when the server may name them. */
    seated_by: z.string().nullish(),
});
export type TablePlan = z.infer<typeof TablePlanSchema>;

/**
 * One station's whole screen in one answer.
 *
 * `today.printed` is plant-wide, because a unit carries no workplace; the
 * other five are events recorded at THIS table today. A screen that put them
 * side by side under one heading would be comparing two different questions.
 * It counts labels minted, not packs built — the name says so since «П-0».
 */
/**
 * «Р-27», pass 1: the seated person's day as the station draws it — the
 * board's percent across every task, the runs of one task and one article in
 * scan order, and what is still owed in units of the article in hand
 * (`Backend/services/station_day.py`). `remaining` is null at or over the
 * norm and when the article in hand has no norm (`norm_missing`).
 */
export const StationDaySchema = z.object({
    percent: z.number().nullable(),
    runs: z.array(
        z.object({
            from: z.string(),
            to: z.string().nullable(),
            task: z.string(),
            article: z.string(),
            battery_id: z.number().int(),
            count: z.number().int(),
            percent: z.number().nullable(),
        }),
    ),
    remaining: z
        .object({ count: z.number().int(), article: z.string(), percent_left: z.number() })
        .nullable(),
    norm_missing: z.boolean(),
    /** The bar under the figures: the day in units of the article in hand. */
    norm: z.number().int().nullable().default(null),
    done: z.number().int().nullable().default(null),
    article: z.string().nullable().default(null),
    tempo_seconds: z.number().nullable().default(null),
    /**
     * «Р-27w-1» (P-217 W7): what the seated person assembled today, i.e. their
     * «Зібрано» scans at every table, the people board's own count. Null when
     * nobody is seated; absent from a server older than this field.
     */
    assembled: z.number().int().nullable().optional(),
});
export type StationDay = z.infer<typeof StationDaySchema>;

/**
 * «Р-27w-1» (P-217 W8): one row of «Мій день», newest first. The words are
 * the station's (`desk/deskText.ts`); the server sends the facts only. A row
 * from another table says so with `other_table`, and `table_code` names it.
 */
export const StationDayRowSchema = z.object({
    at: z.string(),
    until: z.string().nullable(),
    kind: z.enum(['run', 'scans', 'defect', 'break', 'seat_in', 'seat_out']),
    table_code: z.string().nullable(),
    other_table: z.boolean().nullable().default(false),
    count: z.number().int().nullable(),
    article: z.string().nullable(),
    battery_name: z.string().nullable(),
    first_number: z.string().nullable(),
    last_number: z.string().nullable(),
    reason: z.string().nullable(),
});
export type StationDayRow = z.infer<typeof StationDayRowSchema>;

/** GET /production/station/{code}/day: a page of the seated person's day. */
export const StationDayFeedSchema = z.object({
    /** The sitting the page is of: the station's own `binding.seat_id`. */
    seat_id: z.number().int().nullable(),
    /** Null beside a `seat_id` for a person the wall calls «приховано» («Ж-15c»). */
    person_id: z.number().int().nullable(),
    rows: z.array(StationDayRowSchema),
    has_more: z.boolean(),
});
export type StationDayFeed = z.infer<typeof StationDayFeedSchema>;

/** One label of the table's last print job, in scan order. */
export const BatchLabelStateSchema = z.enum(['scanned', 'waiting', 'refused']);
export type BatchLabelState = z.infer<typeof BatchLabelStateSchema>;

/** «Р-27»: the assembly table's last label run today, label by label. */
export const StationBatchSchema = z.object({
    printed: z.number().int(),
    scanned: z.number().int(),
    refused: z.number().int().default(0),
    waiting: z.number().int(),
    printed_at: z.string(),
    labels: z.array(z.object({ serial: z.string(), state: BatchLabelStateSchema })),
});
export type StationBatch = z.infer<typeof StationBatchSchema>;

/** «Р-27»: the first break today whose end is still ahead; `now` while inside it. */
export const NextBreakSchema = z.object({
    name: z.string(),
    starts: z.string(),
    ends: z.string(),
    minutes_left: z.number().int(),
    now: z.boolean(),
});
export type NextBreak = z.infer<typeof NextBreakSchema>;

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
    /** «У-5»: «до норми» for whoever sits here, without money; null with nobody. */
    norm_clock: NormClockSchema.nullable().default(null),
    current_battery: CurrentBatterySchema.nullable(),
    /**
     * «СК-19»: the article of the last pack assembled at THIS table and when —
     * the assembly station's first offer, never its pick. Null for any other
     * table, and for one that assembled nothing in thirty days.
     */
    table_last_battery: z
        .object({
            id: z.number().int(),
            name: z.string(),
            display_name: z.string().nullable(),
            at: z.string(),
        })
        .nullish(),
    today: EventCountsSchema.extend({
        printed: z.number().int(),
        /** «ЗВ-3»: packs packed at this table today; absent from an older server. */
        packed: z.number().int().optional(),
    }),
    last_scan: ScanEventSchema.nullable(),
    printer: TablePrinterSchema.nullable(),
    /** «Т-2b»: «Пристрої» sent a command to a tablet at this table; beat now. */
    tablet_command_waiting: z.boolean().default(false),
    /** «Т-13a»: the screens plan's mark; a new one makes a tablet page beat now. */
    tablet_screen_mark: z.string().nullish(),
    /** «И-6d»: who today's plan puts at this table. */
    plan: TablePlanSchema.nullish(),
    /** «Р-27»: the seated person's day; null with nobody at the table. */
    day: StationDaySchema.nullish(),
    /** «Р-27»: the assembly table's last print job today; null elsewhere and before one. */
    batch: StationBatchSchema.nullish(),
    /** «Р-27»: the next break, or null when none is left today. */
    next_break: NextBreakSchema.nullish(),
    /** «Р-27»: who made the cells of the article in hand; null when the card does not say. */
    cells_from: z.string().nullish(),
});
export type StationView = z.infer<typeof StationViewSchema>;

/** What a station page knows about the tablet it runs on («Т-2b»). */
export interface TabletBeatBody {
    device_id: string;
    model: string | null;
    app: string | null;
    battery: number | null;
    plugged: boolean | null;
    /** «СК-3»: the bursts the page's wedge meter heard since the last beat. */
    bursts?: {
        len: number;
        max_gap_ms: number;
        at: number;
        shape: 'serial' | 'badge' | 'table' | 'other';
    }[];
    /** «Т-6a»: `pointerdown` on the page since the last beat. */
    touches?: number;
    /** «Т-13a»: whether the screen is lit, as the carrier read it; null when it cannot. */
    screen_on?: boolean | null;
    /** P-154 D1.3: what our shell found of a screen lock — `none`, `cleared`, `stuck`. */
    screen_lock?: 'none' | 'cleared' | 'stuck' | null;
    /** P-154 D1.3: when the shell cleared it, ms since the epoch. */
    screen_lock_cleared_at?: number | null;
    /** P-143a: the page under Fully has beaten three times in a row in the dark. */
    dark_proven?: boolean | null;
    /** «СК-56»: the scans this page still holds for the server. */
    outbox?: number;
    /** «СК-56», P-236a D3: `navigator.storage.persisted()`; absent until the page asked. */
    storage_persisted?: boolean;
    /** «Т-17a»: whether the battery is really charging; `plugged` says only that a cable is in. */
    battery_status?: 'charging' | 'full' | 'not_charging' | 'discharging' | null;
    /** «Т-17a»: the Wi-Fi access point as our shell's `info.ap` says it (`docs/stations.md`). */
    ap?: Record<string, unknown> | null;
}

/**
 * The screens plan both beat answers carry («Т-13a», `tablet_screen.wire`):
 * the shell keeps it and flips the screen by its own alarm; the page under
 * Fully follows it while it runs. `manual` is the press in force, if any.
 */
export const ScreenPlanSchema = z.object({
    want: z.enum(['on', 'off']),
    until: z.string().nullable(),
    by_schedule: z.boolean(),
    on_at: z.string(),
    off_at: z.string(),
    weekdays: z.number().int(),
    server_now: z.string().nullish(),
    manual: z.enum(['on', 'off']).nullish(),
});
export type ScreenPlan = z.infer<typeof ScreenPlanSchema>;

export const TabletCommandSchema = z.discriminatedUnion('kind', [
    z.object({ id: z.string(), kind: z.enum(['reload_page', 'reboot_tablet']) }),
    /** «СК-38»: go to this table; the beat that brought it has re-minted the kiosk cookie. */
    z.object({ id: z.string(), kind: z.literal('move_table'), to_code: z.string() }),
]);
export type TabletCommand = z.infer<typeof TabletCommandSchema>;

const TabletBeatResultSchema = z.object({
    tablet_id: z.number().int(),
    commands: z.array(TabletCommandSchema),
    /** «СК-29»: the kiosk identity the beat came under, for the screen's corner. */
    kiosk_id: z.string().nullish(),
    /** «Т-13a»: the screens plan; absent from an older server. */
    screen: ScreenPlanSchema.nullish(),
    /** «Т-14»: our shell's orders mark; only for a tablet whose `app` says «Прометея…». */
    shell_mark: z.string().nullish(),
});
export type TabletBeatResult = z.infer<typeof TabletBeatResultSchema>;

/**
 * The answer to the beat of a tablet on the bare `/station` («СК-38»): its name,
 * and the table its kiosk cookie is bound to, the server's word, or null.
 */
const TabletHomeResultSchema = TabletBeatResultSchema.extend({
    name: z.string(),
    bound: z.string().nullable(),
});
export type TabletHomeResult = z.infer<typeof TabletHomeResultSchema>;

/** What a station page on a PC says once a minute («О-4b», door 2). */
export interface PcBeatBody {
    device_id: string;
    /** «Т-6a»: `pointerdown` on the page since the last beat. */
    touches?: number;
    /** «СК-20»: the scans this page still holds for the server. */
    outbox?: number;
    /** «СК-20»: the page's clock minus the server's, from the latest scan answer. */
    clock_drift_seconds?: number;
    /**
     * «СК-20», P-32 amendment 4: the held scans' `client_id`s in FIFO order,
     * only while the outbox holds any. The server binds a backdated bench
     * time to the ids declared at the beat that closed the device's silence.
     */
    outbox_ids?: string[];
    /** «СК-56», P-236a D3: `navigator.storage.persisted()`; absent until the page asked. */
    storage_persisted?: boolean;
}

/**
 * The PC page's answer: the one command it can take, «go to this table».
 * The code is checked against the server's own rule, so a malformed answer
 * never sends the station to a URL no route matches.
 */
const PcBeatResultSchema = z.object({
    // Absent when the cookie-less beat («О-4c») was not taken: its id's line
    // belongs to another address, and the answer is `{}` on purpose.
    command: z.object({ move_to: z.string().regex(/^[0-9a-z_]{1,16}$/) }).nullish(),
    /** «СК-29»: the kiosk identity this beat came under, printed in the station's corner. */
    kiosk_id: z.string().nullish(),
});
export type PcBeatResult = z.infer<typeof PcBeatResultSchema>;

/**
 * The digests of an article's photo and model («У-4»). The shape of the
 * catalog's own `CatalogMediaSchema`, declared again here for the reason the
 * note above `StationBatterySchema` gives: a station screen must not pull
 * another api module's schema at runtime.
 */
const BatteryMediaSchema = z.object({
    photo: z.string().nullable(),
    model3d: z.string().nullable(),
    model3d_thumb: z.string().nullable(),
});

/**
 * The article as a bench checks it by hand («У-4»): the cell code the box in
 * front of the assembler carries, the S×P count of the holder, and the
 * picture. Every scan answers with it, and the station's orders carry it per
 * item, so the card is drawn without a second request.
 */
export const BatteryCardSchema = z.object({
    id: z.number().int(),
    name: z.string(),
    display_name: z.string().nullable(),
    cell_code: z.string().nullable(),
    cells_series: z.number().int().nullable(),
    cells_parallel: z.number().int().nullable(),
    media: BatteryMediaSchema,
    color: BatteryColorSchema.nullish(),
});
export type BatteryCard = z.infer<typeof BatteryCardSchema>;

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
            /** The open sitting when the scan is of it («Ж-15c»). */
            seat_id: z.number().int().nullable(),
            worker_id: z.number().int().nullable(),
            full_name: z.string(),
        })
        .nullable(),
    message: z.string(),
    /** The card of the article just scanned («У-4»). Optional so an answer
        from a server before the field still parses. */
    battery: BatteryCardSchema.nullable().optional(),
    /** «У-7»: what the shelf could not give this pack, one sentence a material. */
    stock_shortage: z.array(z.string()).default([]),
    /**
     * «СК-20», only on an answer to a body with the beep's clock: whether this
     * `client_id` was written before (the station's own earlier send), whether
     * the server stored its own time instead of the device's, how long the
     * scan waited on the device, and the device clock minus the server's.
     */
    replayed: z.boolean().optional(),
    time_corrected: z.boolean().optional(),
    queued_seconds: z.number().optional(),
    drift_seconds: z.number().optional(),
});
export type ScanResult = z.infer<typeof ScanResultSchema>;

/**
 * «Р-27p» (P-163 D4): the scan door's answer to the printer's test label
 * (`0000000000`). Nothing was recorded and nothing refused — the scanner
 * works. `detail` is the server's sentence for «Останнє сканування».
 */
export const ScanDiagnosticSchema = z.object({
    diagnostic: z.literal(true),
    detail: z.string(),
});
export type ScanDiagnostic = z.infer<typeof ScanDiagnosticSchema>;

/** What the scan door answers: a recorded scan, or the test label's word. */
export type ScanAnswer = ScanResult | ScanDiagnostic;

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

/**
 * What a table's one code did with a scan («СК-23», P-10): the same seat as
 * `/bind`'s, said by `/auth/check`, `/auth/login` and `/bind` with `session_id`.
 *
 * `bound` — the person sits here now; `occupied` — somebody else does, and the
 * code stays this device's for «Пересісти сюди»; `refused` — «present today»
 * or a rule of the table's own said no, in `detail`; `used` / `gone` — the
 * code was another device's, or its screen is not answering (`detail` again).
 * The screen says `detail` as it comes and never words a refusal itself.
 */
export const SeatSchema = z.object({
    result: z.enum(['bound', 'occupied', 'refused', 'used', 'gone']),
    detail: z.string().nullable().default(null),
    /** Which key let the person in: the door, the hand mark, or a door feed that is down. */
    presence: z.enum(['door', 'mark', 'feed_down']).nullable().default(null),
    workplace: WorkplaceSchema.nullable().default(null),
    binding: BoundWorkerSchema.nullable().default(null),
    occupant: BoundWorkerSchema.nullable().default(null),
    moved_from: WorkplaceRefSchema.nullable().default(null),
});
export type Seat = z.infer<typeof SeatSchema>;

export const ReleaseResultSchema = z.object({
    released: z.boolean(),
    workplace: WorkplaceSchema.nullable(),
});
export type ReleaseResult = z.infer<typeof ReleaseResultSchema>;

/**
 * Somebody a foreman may put at a table («Р-18»).
 *
 * The server's own list — the same filter the seat route applies — so the
 * dialog never offers a name the route then refuses. `workplace_code` is the
 * table the person holds now, if any: seating them elsewhere moves them.
 */
export const SeatablePersonSchema = z.object({
    worker_id: z.number().int(),
    full_name: z.string(),
    unique_code: z.string(),
    post_label: z.string().nullable(),
    workplace_code: z.string().nullable(),
});
export type SeatablePerson = z.infer<typeof SeatablePersonSchema>;

/**
 * One numbered label of a unit run («ДР-1», P-166 D1), in the run's order.
 *
 * `state` is the label's own truth: `queued` (not sent yet), `sent` (in the
 * printer now; on the server's own printers, where nothing answers, it stays
 * there), `printed`, `failed` (the transport refused it — no paper for
 * certain), `unconfirmed` (in the printer when it stopped — maybe paper) and
 * `dropped` (the run was closed without it). `confirmed_by` says how a
 * `printed` is known: `printer`, `ack`, `person` or `scan`.
 */
export const LabelRunLabelSchema = z.object({
    position: z.number().int(),
    serial: z.string(),
    state: z.string(),
    confirmed_by: z.string().nullable(),
    // «ДР-4», only once the run is not printing: whether «Вийшли не всі» may
    // pick it, whether its pack was scanned (and when), whether a reprint run
    // of this run already counted it.
    pickable: z.boolean().optional(),
    scanned: z.boolean().optional(),
    scanned_at: z.string().nullable().optional(),
    reprinted: z.boolean().optional(),
});
export type LabelRunLabel = z.infer<typeof LabelRunLabelSchema>;

/**
 * A unit run as the station's card draws it («ДР-2», D3): the counts, the
 * label in hand, the one that may have paper, and every label in order.
 *
 * `state` is `printing`, `stopped`, `done` or `closed`. `confirm_mode` says
 * what `printed` rests on: `printer` (it answered «ready» after the label),
 * `ack` (the station's PC accepted the bytes — nothing about paper), null for
 * the server's own printers, which answer nothing at all. `owed` is what
 * «Продовжити друк» would send; `left` is what is still on its way.
 */
export const LabelRunViewSchema = z.object({
    run_id: z.number().int(),
    state: z.string(),
    // «ДР-4»: the run this one reprints from; null for a run that minted.
    parent_run_id: z.number().int().nullable().optional(),
    workplace_code: z.string().nullable(),
    workplace_label: z.string().nullable().optional(),
    printer_code: z.string().nullable(),
    printer_label: z.string(),
    battery_id: z.number().int().nullable(),
    battery_name: z.string().nullable().optional(),
    order_id: z.number().int().nullable(),
    requested: z.number().int(),
    printed: z.number().int(),
    left: z.number().int(),
    owed: z.number().int(),
    in_hand: z.string().nullable(),
    uncertain: z.string().nullable(),
    dropped: z.number().int(),
    stop_detail: z.string().nullable(),
    confirm_mode: z.string().nullable(),
    created_at: z.string().nullable(),
    finished_at: z.string().nullable(),
    labels: z.array(LabelRunLabelSchema),
});
export type LabelRunView = z.infer<typeof LabelRunViewSchema>;

/** The table's unfinished run, asked when a screen opens; null when there is none. */
export const TableRunSchema = z.object({ run: LabelRunViewSchema.nullable() });

/** A row of «Запуски друку» on the panel: the run's counts, its labels on opening it. */
export const LabelRunRowSchema = z.object({
    run_id: z.number().int(),
    state: z.string(),
    created_at: z.string().nullable(),
    workplace_code: z.string().nullable(),
    workplace_label: z.string().nullable(),
    printer_label: z.string(),
    battery_id: z.number().int().nullable(),
    battery_name: z.string().nullable(),
    order_id: z.number().int().nullable(),
    requested: z.number().int(),
    printed: z.number().int(),
    sent: z.number().int(),
    uncertain: z.number().int(),
    owed: z.number().int(),
    dropped: z.number().int(),
    confirm_mode: z.string().nullable(),
    parent_run_id: z.number().int().nullable().optional(),
});
export type LabelRunRow = z.infer<typeof LabelRunRowSchema>;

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
    /** The order the run was picked by («У-4»); null on «За виробом». */
    order_id: z.number().int().nullable().optional(),
    /**
     * «У-8»: what that order still needs of the article after this run; null
     * on «За виробом». 0 is the moment the order's print closes, said without
     * waiting for the half-minute poll. Optional so an older server parses.
     */
    order_left: z.number().int().nullable().optional(),
    run_id: z.number().int(),
    printer_label: z.string(),
    // A run that waited («М-1») says what it did; a followed run («ДР-2»)
    // answers at once and carries `run` instead, so these three default.
    printed: z.array(z.string()).nullable().default(null),
    unprinted: z.array(z.string()).default([]),
    detail: z.string().nullable().default(null),
    /** «ДР-2»: the run itself, when the request asked to follow it. */
    run: LabelRunViewSchema.optional(),
});
export type CreateUnitsResult = z.infer<typeof CreateUnitsResultSchema>;

/**
 * What became of the serials a run just minted («П-1» D7).
 *
 * Asked of the server rather than remembered in the page: a Chromium
 * restart empties the tab's memory, a second screen never had it, and the
 * whole point of the row is to tell paper from packs hours later. A serial
 * the list names and the database no longer holds is simply absent from the
 * answer — an erased label, and the row then says so.
 */
export const UnitStateSchema = z.object({
    serial: z.string(),
    current_stage: UnitStageSchema,
    /** The assembly scan of the CURRENT pass, or null while it is paper. */
    assembled_at: z.string().nullable(),
});
export type UnitState = z.infer<typeof UnitStateSchema>;

/**
 * «ДР-6» (P-169): the «Передрукувати» pane as the server keeps it.
 *
 * The pane used to be the page's memory of its last run — gone after a
 * reload, absent on a second screen. Now a table asks which labels it
 * printed: the paper nobody scanned, grouped by run (`open`); how many were
 * scanned (`scanned`); the newest of those when the fold is opened
 * (`history`). Every part is optional on purpose (F7): a server without them
 * leaves the pane on its old last-run list instead of on an empty one.
 */
export const TableLabelStepSchema = z.object({
    stage: EventStageSchema,
    at: z.string(),
    /** The table it happened at, or null for a table since deleted. */
    table: z.string().nullable(),
});
export type TableLabelStep = z.infer<typeof TableLabelStepSchema>;

export const TableLabelRowSchema = UnitStateSchema.extend({
    product: z.string().nullable(),
    printed_at: z.string(),
    /** The table that printed it; null for a label minted before «ДР-1». */
    printed_table: z.string().nullable(),
    /** Printed at the table asking. */
    here: z.boolean(),
    steps: z.array(TableLabelStepSchema),
});
export type TableLabelRow = z.infer<typeof TableLabelRowSchema>;

export const TableLabelRunSchema = z.object({
    run_id: z.number(),
    printed_at: z.string(),
    product: z.string().nullable(),
    order_id: z.number().nullable(),
    /** The run's labels that reached paper. */
    paper: z.number(),
    /** Of those, the ones nobody has scanned yet. */
    open: z.number(),
    /** The open labels, in print order. */
    serials: z.array(z.string()),
    /**
     * «ДР-4»: those nobody has said came out — the panel's «Продовжити»
     * leaves them for the table. Optional: an older server sends none.
     */
    uncertain: z.array(z.string()).optional(),
});
export type TableLabelRun = z.infer<typeof TableLabelRunSchema>;

export const TableLabelsSchema = z.object({
    open: z
        .object({
            runs: z.array(TableLabelRunSchema),
            shown: z.number(),
            total: z.number(),
            limit: z.number(),
        })
        .optional(),
    scanned: z.number().optional(),
    history: z
        .object({ rows: z.array(TableLabelRowSchema), more: z.boolean() })
        .nullable()
        .optional(),
});
export type TableLabels = z.infer<typeof TableLabelsSchema>;

export const TableLabelSearchSchema = z.object({
    digits: z.string(),
    rows: z.array(TableLabelRowSchema),
});
export type TableLabelSearch = z.infer<typeof TableLabelSearchSchema>;

function tableLabelsQuery(params: Record<string, string | number>): string {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) query.set(key, String(value));
    return `?${query.toString()}`;
}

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
 * The hall plan's item kinds («О-5», «Я-3»). A `workplace` names its table row
 * by id, or is a table still on paper with a `planned_code`; `wall`, `door`
 * and `window` are lines from (x, y) to (x + w, y + h); everything else is a
 * box. A `room` is a box whose border is a wall; a `fixture` is equipment
 * with no row (a tunnel, a belt …).
 */
export const HallItemKindSchema = z.enum([
    'room',
    'zone',
    'workplace',
    'feeder',
    'rack',
    'fixture',
    'wall',
    'door',
    'window',
    'text',
]);
export type HallItemKind = z.infer<typeof HallItemKindSchema>;

/** What a wall or a room's border is made of («Я-3»); concrete when not said. */
export const WallMaterialSchema = z.enum(['concrete', 'brick', 'partition', 'glass']);
export type WallMaterial = z.infer<typeof WallMaterialSchema>;
export const WallThicknessSchema = z.enum(['thick', 'thin']);
export type WallThickness = z.infer<typeof WallThicknessSchema>;
/** The eight named zone tints («Я-3»); graphite when not said. No free picker. */
export const ZoneColorSchema = z.enum([
    'graphite',
    'amber',
    'sky',
    'green',
    'sand',
    'lavender',
    'coral',
    'mint',
]);
export type ZoneColor = z.infer<typeof ZoneColorSchema>;
export const FixtureKindSchema = z.enum([
    'tunnel',
    'belt',
    'machine',
    'column',
    'cabinet',
    'other',
]);
export type FixtureKind = z.infer<typeof FixtureKindSchema>;

/**
 * One payload shape for every kind, each key optional: the server keeps the
 * keys a kind carries and drops the rest, so the client never has to.
 */
export const HallPayloadSchema = z.object({
    label: z.string().nullish(),
    letter: z.string().nullish(),
    workplace_id: z.number().int().nullish(),
    planned_code: z.string().nullish(),
    label_uk: z.string().nullish(),
    station_kind: StationKindSchema.nullish(),
    text: z.string().nullish(),
    /** A zone's «Посади за замовчуванням» («Я-4»): post codes. */
    posts: z.array(z.string()).nullish(),
    /** A zone's tint («Я-3»). */
    color: ZoneColorSchema.nullish(),
    /** A wall's or a room's border («Я-3»). */
    material: WallMaterialSchema.nullish(),
    thickness: WallThicknessSchema.nullish(),
    /** The side a door's leaf opens to, seen from its start point («Я-3»). */
    swing: z.enum(['left', 'right']).nullish(),
    /** A fixture's kind («Я-3»). */
    kind: FixtureKindSchema.nullish(),
});
export type HallPayload = z.infer<typeof HallPayloadSchema>;

export const HallItemSchema = z.object({
    id: z.string(),
    kind: HallItemKindSchema,
    x: z.number().int(),
    y: z.number().int(),
    w: z.number().int(),
    h: z.number().int(),
    z: z.number().int(),
    payload: HallPayloadSchema,
});
export type HallItem = z.infer<typeof HallItemSchema>;

/** What «Заповнити з книги залу» did, beside the drawing it produced. */
export const HallSeedSchema = z.object({
    created: z.number().int(),
    linked: z.number().int(),
    tables: z.number().int(),
    planned: z.number().int(),
});
export type HallSeed = z.infer<typeof HallSeedSchema>;

export const HallDocumentSchema = z.object({
    key: z.string(),
    version: z.number().int(),
    items: z.array(HallItemSchema),
    updated_by_name: z.string().nullable(),
    updated_at: z.string().nullable(),
    seeded: HallSeedSchema.optional(),
});
export type HallDocument = z.infer<typeof HallDocumentSchema>;

/**
 * A table the server made where it stands («Я-19» D7): the row, its box on the
 * scheme (null when no zone carries the code's letter), the saved scheme after
 * it, and the sentence when the table went to a zone's corner or off the scheme.
 */
export const CreatedTableSchema = z.object({
    id: z.number().int(),
    code: z.string(),
    station_kind: StationKindSchema.nullable(),
    label_uk: z.string(),
    is_active: z.boolean(),
    first_on_at: z.string().nullable(),
    can_delete: z.boolean(),
    allowed_posts: z.array(z.string()).nullable().default(null),
    item: HallItemSchema.nullable(),
    hall: HallDocumentSchema,
    notice: z.string().nullable(),
});
export type CreatedTable = z.infer<typeof CreatedTableSchema>;

/** «Видалити стіл» deleted it; «Прибрати зі схеми» only took it off and switched it off. */
export const RemovedTableSchema = z.object({
    deleted: z.boolean(),
    hall: HallDocumentSchema,
});
export type RemovedTable = z.infer<typeof RemovedTableSchema>;

/**
 * «Я-20» / «Я-21»: what stands on a table. A tablet's state is its own
 * (`online` / `offline`); a PC page's is its PC's badge (`online`, `offline`,
 * `pending`, `revoked`). `id` is answered only to a holder of MANAGE_DEVICES
 * (the P-161 amendment) and is null for every other reader -- never a key.
 */
export const TableDeviceSchema = z.object({
    kind: z.enum(['tablet', 'pc']),
    id: z.string().nullable(),
    name: z.string(),
    state: z.string(),
    seen_at: z.string().nullable(),
    battery: z.number().int().nullable(),
    plugged: z.boolean().nullable(),
});
export type TableDevice = z.infer<typeof TableDeviceSchema>;

/**
 * The table's own printer and the one state its card says: a PC card takes its
 * PC's badge (`revoked` is the revoked-PC case), `no_pc` is a card whose PC is
 * gone, `server` a card the server writes to itself.
 */
export const TablePrinterStateSchema = z.object({
    id: z.number().int(),
    label_uk: z.string(),
    is_active: z.boolean(),
    state: z.string(),
    seen_at: z.string().nullable(),
});
export type TablePrinterState = z.infer<typeof TablePrinterStateSchema>;

export const TableOccupantSchema = z.object({
    kind: z.enum(['tablet', 'pc']),
    /** A tablet's row id or a PC page's device id; null for a reader without MANAGE_DEVICES. */
    id: z.string().nullable(),
    label: z.string(),
});
export type TableOccupant = z.infer<typeof TableOccupantSchema>;

export const TableWithDevicesSchema = z.object({
    id: z.number().int(),
    code: z.string(),
    label_uk: z.string(),
    station_kind: StationKindSchema.nullable(),
    is_active: z.boolean(),
    on_scheme: z.boolean(),
    zone: z.object({ id: z.string(), label: z.string() }).nullable(),
    held: z.boolean(),
    devices: z.array(TableDeviceSchema),
    printer: TablePrinterStateSchema.nullable(),
    refusals: z.object({ tablet: z.string().nullable(), pc: z.string().nullable() }),
    here: z.object({ tablet: z.string(), pc: z.string() }),
    /** «Щ-8»: the one device of each kind standing at the table, to swap with;
        null when there is none or more than one. Optional for an older server. */
    occupants: z
        .object({ tablet: TableOccupantSchema.nullable(), pc: TableOccupantSchema.nullable() })
        .optional(),
});
export type TableWithDevices = z.infer<typeof TableWithDevicesSchema>;

/** A zone of the scheme and what a new table there starts with («Я-21» D6). */
export const HallZoneOfferSchema = z.object({
    id: z.string(),
    label: z.string(),
    letter: z.string().nullable(),
    stage: StationKindSchema.nullable(),
    suggested_code: z.string().nullable(),
    suggested_label: z.string().nullable(),
});
export type HallZoneOffer = z.infer<typeof HallZoneOfferSchema>;

export const TablesWithDevicesSchema = z.object({
    zones: z.array(HallZoneOfferSchema),
    tables: z.array(TableWithDevicesSchema),
});
export type TablesWithDevices = z.infer<typeof TablesWithDevicesSchema>;

/** «Повернути на схему» («Я-20» D4): the table's new box and the saved scheme. */
export const PlacedTableSchema = z.object({
    item: HallItemSchema,
    hall: HallDocumentSchema,
    notice: z.string().nullable(),
});
export type PlacedTable = z.infer<typeof PlacedTableSchema>;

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
 * it is what the two presets («Зварники», «Паяльщики») tick, and a post the
 * server names no trade for is reached by hand. A second copy here is how the
 * server's old `SENIOR_TRADES` map and `TRADE_GROUPS` came to disagree about
 * who is a solderer.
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
    /** «Р-18»: how long a bound person may go without a scan before the foremen
        are told. Optional only so a cached answer from before the field parses. */
    idle_after_minutes: z.number().int().optional(),
    /** «У-4»: «both» offers «За виробом» beside the orders, «order» only the
        orders. Optional for the same reason as the field above. */
    assembly_pick_mode: z.enum(['both', 'order']).optional(),
    /* «ЗВ-0a»'s plant-wide `route`, `ready_stage` and `orders_in_work` left with
       «ЗВ-5c»: the scan stages are each order's own since «ЗВ-5». An older server
       still sending them parses: unknown keys are stripped. */
});
export type ProductionSettings = z.infer<typeof ProductionSettingsSchema>;
export type PickMode = 'both' | 'order';

export const DefectShelfUnitSchema = UnitViewSchema.extend({
    defect_at: z.string(),
    found_by_name: z.string().nullable(),
    /** «КЯ-1»: the sign of the work table the defect was found at; null for a
        testing verdict or a desk decision. Optional for an older server. */
    found_at_table: z.string().nullable().optional(),
    /** Who did the work the defect names («П-5»); null for «ВТК» or an unbound scan. */
    made_by_name: z.string().nullable().optional(),
    made_stage: z.string().nullable().optional(),
});
export type DefectShelfUnit = z.infer<typeof DefectShelfUnitSchema>;

/** One person's net day per task, and how many redos and debits went into it («КЯ-3»). */
export const DayCreditSchema = z.object({
    assembly: z.number().int(),
    welding: z.number().int(),
    soldering: z.number().int(),
    testing: z.number().int(),
    redos: z.number().int(),
    debits: z.number().int(),
});
export type DayCredit = z.infer<typeof DayCreditSchema>;

export const DashboardPersonSchema = z.object({
    /** Null for a hidden person below the stealth gate: «приховано», no photo («КЯ-13»). */
    worker_id: z.number().int().nullable(),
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
        /** «У-5»: «до норми» for the task the person is on now. */
        clock: NormClockSchema.nullable().optional(),
    }),
    /** Minutes at a table without a scan, past the threshold — today only
        («Р-18»). Null for everybody else and for every row of a past day. */
    idle_minutes: z.number().int().nullable().optional(),
    /** Defects found on the day in work this person did («П-5») — not ones they found. */
    defects_made: z.number().int().optional(),
    /** The family they scanned most, at their median («П-6»); null under two intervals. */
    tempo: TempoSchema.nullable().optional(),
    /**
     * «КЯ-3»: what the day is worth to the person, per task — first scans and
     * redos, less the defects of theirs found on the day. A pass-through scan
     * shows in `counts` and not here. Optional: a server older than «КЯ-3».
     */
    credit: DayCreditSchema.optional(),
});
export type DashboardPerson = z.infer<typeof DashboardPersonSchema>;

/** One rack of one article: its oldest pack's move onto it, and how many stood a week. */
export const RackAgeSchema = z.object({
    oldest_at: z.string().nullable(),
    over_week: z.number().int(),
});
export type RackAge = z.infer<typeof RackAgeSchema>;

/** The three racks between zones; a pack's rack is its stage («П-2», «О-3»). */
export const RACK_STAGES = ['assembled', 'welded', 'soldered'] as const;
export type RackStage = (typeof RACK_STAGES)[number];

/** The packs on one rack of one article, oldest first (GET /production/rack). */
export const RackSchema = z.object({
    stage: z.enum(RACK_STAGES),
    battery_id: z.number().int(),
    battery_name: z.string().nullable(),
    total: z.number().int(),
    units: z.array(
        z.object({
            serial: z.string(),
            since: z.string().nullable(),
            rework_pass: z.number().int(),
            last_by_name: z.string().nullable(),
            last_workplace_code: z.string().nullable(),
        }),
    ),
});
export type Rack = z.infer<typeof RackSchema>;

/**
 * One pack's whole history («Знайти виріб», GET /production/units/{serial}/timeline).
 *
 * `unit` is null and `erased` carries the tombstone when the label was erased
 * for good («П-8»); `delta_seconds` is the time since the previous step, the
 * first one counted from the print.
 */
/** One hand correction of a scan's person («КЯ-4», `stage_event_corrections`). */
export const EventCorrectionSchema = z.object({
    from_worker_name: z.string().nullable(),
    to_worker_name: z.string(),
    reason: z.string(),
    corrected_at: z.string().nullable(),
    corrected_by_name: z.string(),
});
export type EventCorrection = z.infer<typeof EventCorrectionSchema>;

/** One «Змінити виріб» of a pack («КЯ-14», `unit_corrections`); both names frozen. */
export const ArticleChangeSchema = z.object({
    from_battery_name: z.string(),
    to_battery_name: z.string(),
    reason: z.string(),
    corrected_at: z.string().nullable(),
    corrected_by_name: z.string(),
});
export type ArticleChange = z.infer<typeof ArticleChangeSchema>;

export const UnitTimelineSchema = z.object({
    unit: z
        .object({
            serial: z.string(),
            battery_id: z.number().int(),
            battery_name: z.string(),
            current_stage: z.string(),
            rework_pass: z.number().int(),
            defect_reason: z.string().nullable(),
            defect_stage: z.string().nullable(),
            printed_at: z.string().nullable(),
            printed_by_name: z.string().nullable(),
            discarded_at: z.string().nullable(),
            discarded_by_name: z.string().nullable(),
        })
        .nullable(),
    erased: z
        .object({
            serial: z.string(),
            battery_name: z.string(),
            printed_at: z.string().nullable(),
            printed_by_name: z.string().nullable(),
            discarded_at: z.string().nullable(),
            discarded_by_name: z.string().nullable(),
            erased_at: z.string().nullable(),
            erased_by_name: z.string().nullable(),
            /** The programmer deleted the whole test pack («КЯ-8»), not an unused label. */
            deleted_whole: z.boolean().optional(),
        })
        .nullable(),
    /** The pack's own refused scans, oldest first («КЯ-2»). */
    refusals: z.array(RefusalRowSchema).optional(),
    events: z.array(
        z.object({
            /** What «Зарахувати іншому» names («КЯ-4»). Optional: an older server. */
            id: z.number().int().optional(),
            stage: z.string(),
            pass_no: z.number().int(),
            /** «КЯ-10»: who it counts for now, by id. Optional: an older server. */
            worker_id: z.number().int().nullable().optional(),
            /** The person the scan counts for now — after any correction. */
            worker_name: z.string().nullable(),
            workplace_code: z.string().nullable(),
            /** «КЯ-1»: the table's sign, for «знайшов(ла) на столі …». */
            workplace_label: z.string().nullable().optional(),
            scanned_at: z.string().nullable(),
            source: z.string(),
            defect_reason: z.string().nullable(),
            defect_stage: z.string().nullable(),
            delta_seconds: z.number().int(),
            /** «КЯ-4»: the scan credited to somebody else by hand, oldest first. */
            corrections: z.array(EventCorrectionSchema).optional(),
        }),
    ),
    /** «КЯ-14»: the pack moved to another article by hand, oldest first. */
    article_changes: z.array(ArticleChangeSchema).optional(),
});
export type UnitTimeline = z.infer<typeof UnitTimelineSchema>;
export type TimelineEvent = UnitTimeline['events'][number];

/** Whom a scan may be credited to (GET /creditable): the floor today, in the house order. */
export const CreditablePersonSchema = z.object({
    worker_id: z.number().int(),
    full_name: z.string(),
    post_label: z.string().nullable(),
    /** The stage the person's post scans for, when it has one — the trade filter. */
    production_role: z.enum(['welding', 'soldering']).nullable(),
});
export type CreditablePerson = z.infer<typeof CreditablePersonSchema>;

/** What a re-credit answers with («КЯ-4»). */
export const RecreditResultSchema = z.object({
    event_id: z.number().int(),
    serial: z.string(),
    stage: z.string(),
    from_worker_name: z.string().nullable(),
    to_worker_name: z.string(),
});
export type RecreditResult = z.infer<typeof RecreditResultSchema>;

/** One run of nobody's scans at a table: neighbours at most `gap_minutes` apart («КЯ-13»). */
export const UnattributedRunSchema = z.object({
    start: z.string(),
    end: z.string(),
    count: z.number().int(),
    /** Scans per stage, e.g. `{ welded: 13 }`. */
    stages: z.record(z.string(), z.number().int()),
    event_ids: z.array(z.number().int()),
});
export type UnattributedRun = z.infer<typeof UnattributedRunSchema>;

export const UnattributedTableSchema = z.object({
    workplace_id: z.number().int(),
    workplace_code: z.string().nullable(),
    workplace_label: z.string().nullable(),
    count: z.number().int(),
    runs: z.array(UnattributedRunSchema),
});
export type UnattributedTable = z.infer<typeof UnattributedTableSchema>;

/** «Нічиї скани» for one day (GET /production/unattributed): the board's number, by table. */
export const UnattributedDaySchema = z.object({
    date: z.string(),
    total: z.number().int(),
    /** A handheld scan with no table: credited one at a time from the pack. */
    without_table: z.number().int(),
    gap_minutes: z.number().int(),
    tables: z.array(UnattributedTableSchema),
});
export type UnattributedDay = z.infer<typeof UnattributedDaySchema>;

/** What a run's credit answers, the preview and the commit alike («КЯ-13»). */
export const RecreditRunResultSchema = z.object({
    preview: z.boolean(),
    workplace_id: z.number().int(),
    workplace_label: z.string().nullable(),
    to_worker_name: z.string().nullable(),
    credited: z.number().int(),
    refused: z.number().int(),
    rows: z.array(
        z.object({
            event_id: z.number().int(),
            serial: z.string(),
            battery_name: z.string(),
            stage: z.string(),
            scanned_at: z.string(),
            /** The «КЯ-4» refusal in the server's words; null for a scan that is credited. */
            refusal: z.string().nullable(),
        }),
    ),
});
export type RecreditRunResult = z.infer<typeof RecreditRunResultSchema>;

export interface RecreditRunBody {
    workplace_id: number;
    /** The plant's wall clock without an offset, both ends inclusive. */
    start: string;
    end: string;
    to_worker_id: number;
    reason: string;
    preview: boolean;
}

/** What `DELETE /production/units/{serial}` took away («КЯ-8»). */
export const TestUnitDeletedSchema = z.object({
    serial: z.string(),
    battery_name: z.string(),
    stage: z.string(),
    events: z.number().int(),
    // «КЯ-8b»: the corrections of the pack's scans went with them.
    corrections: z.number().int().default(0),
    // «КЯ-14»: and the pack's article changes.
    article_changes: z.number().int().default(0),
});
export type TestUnitDeleted = z.infer<typeof TestUnitDeletedSchema>;

/** «Змінити виріб» («КЯ-14»): what the dialog offers (GET /units/change-battery/options). */
export const ChangeBatteryOptionsSchema = z.object({
    batteries: z.array(
        z.object({
            id: z.number().int(),
            name: z.string(),
            display_name: z.string().nullable(),
            color: BatteryColorSchema.nullish(),
        }),
    ),
    /** The plant-wide current article, marked «поточний». */
    current_battery_id: z.number().int().nullable(),
    /** The reasons in the server's order; the last asks for the person's own words. */
    reasons: z.array(z.string()),
    printers: z.array(TablePrinterChoiceSchema),
    /** What prints for a table without a printer of its own. */
    fallback_label: z.string().nullable(),
});
export type ChangeBatteryOptions = z.infer<typeof ChangeBatteryOptionsSchema>;

/** One pack's verdict: `ok`, or refused with the server's sentence in `detail`. */
export const ChangeBatteryRowSchema = z.object({
    serial: z.string(),
    from_battery_name: z.string().nullable(),
    ok: z.boolean(),
    detail: z.string().nullable(),
});
export type ChangeBatteryRow = z.infer<typeof ChangeBatteryRowSchema>;

export const ChangeBatteryResultSchema = z.object({
    preview: z.boolean(),
    to_battery_id: z.number().int(),
    to_battery_name: z.string(),
    rows: z.array(ChangeBatteryRowSchema),
    /** How many packs moved; 0 on a preview. */
    changed: z.number().int(),
    /** The printer of the table the first moved pack was assembled at; null is the plant's. */
    default_printer_id: z.number().int().nullable(),
});
export type ChangeBatteryResult = z.infer<typeof ChangeBatteryResultSchema>;

export const ChangedReprintSchema = z.object({
    requested: z.number().int(),
    printer_label: z.string(),
    unprinted: z.array(z.string()),
    detail: z.string().nullable(),
});
export type ChangedReprint = z.infer<typeof ChangedReprintSchema>;

/** «Відмови за період»'s question: both days, and the filters a person set. */
export interface RefusalsQuery {
    start: string;
    end: string;
    workerId?: number | null;
    workplaceId?: number | null;
    reason?: string | null;
}

const refusalsParams = (q: RefusalsQuery): Record<string, string | number> => {
    const params: Record<string, string | number> = { start: q.start, end: q.end };
    if (q.workerId != null) params.worker_id = q.workerId;
    if (q.workplaceId != null) params.workplace_id = q.workplaceId;
    if (q.reason) params.reason = q.reason;
    return params;
};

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
            /** How long the oldest pack has stood on each rack («П-2»). */
            ages: z
                .object({
                    assembled: RackAgeSchema,
                    welded: RackAgeSchema,
                    soldered: RackAgeSchema,
                })
                .optional(),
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
    /** Defects found on the day that name nobody: «ВТК», or work nobody was bound for. */
    defects_unattributed: z.number().int().optional(),
    /** Article × family: the median of everybody's intervals without their breaks («П-6»). */
    tempo_by_article: z
        .array(
            z.object({
                battery_id: z.number().int(),
                battery_name: z.string(),
                stage: TempoFamilySchema,
                median_seconds: z.number(),
                n: z.number().int(),
                people: z.number().int(),
            }),
        )
        .optional(),
    /** Today's idle tile («Р-18»); null on a past day, where idleness means nothing. */
    idle: z
        .object({
            after_minutes: z.number().int(),
            count: z.number().int(),
        })
        .nullable()
        .optional(),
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
    /** The day's refused scans per table («СК-2»); null from a server before it. */
    refusals: DayRefusalsSchema.nullish(),
});
export type Reconciliation = z.infer<typeof ReconciliationSchema>;

/** One working day of the exit read; `share` is null where the foreman wrote nothing. */
export const ExitDaySchema = z.object({
    date: z.string(),
    scans: z.number().int(),
    bound: z.number().int(),
    bind_rate: z.number().nullable(),
    bind_ok: z.boolean(),
    rows: z.number().int(),
    rows_over: z.number().int(),
    worst: ReconciliationRowSchema.extend({ share: z.number().nullable() }).nullable(),
    delta_ok: z.boolean(),
    passed: z.boolean(),
});
export type ExitDay = z.infer<typeof ExitDaySchema>;

/**
 * Whether the dual run may end («З-10»): the last five working days before
 * today, newest first, each judged on the bind rate and the worst row.
 */
export const ReconcileExitSchema = z.object({
    needed: z.number().int(),
    bind_percent: z.number().int(),
    delta_percent: z.number().int(),
    lookback_days: z.number().int(),
    days: z.array(ExitDaySchema),
    streak: z.number().int(),
    passed: z.boolean(),
});
export type ReconcileExit = z.infer<typeof ReconcileExitSchema>;

export const WorkerScansSchema = z.object({
    worker: z.object({
        id: z.number().int(),
        full_name: z.string(),
    }),
    events: z.array(ScanEventSchema),
    counts: EventCountsSchema,
    tempo: TempoSchema.nullable().optional(),
    /** «КЯ-11»: the day's piles over one pack, in time order — «пачками по 7, 5, 7». */
    batch_sizes: z.array(z.number().int()).optional(),
    ...DayFrameFields,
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
});
export type NormTask = z.infer<typeof NormTaskSchema>;

/** `source` says whether the day was counted from scans or from the foreman's paper. */
export const NormDaySchema = z.object({
    date: z.string(),
    worker_id: z.number().int(),
    source: z.enum(['scans', 'foreman']),
    tasks: z.array(NormTaskSchema),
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
    /** «У-4»: what the confirmation card checks. Optional so an older server's
        rows still parse — the card then shows the article alone. */
    cells_series: z.number().int().nullable().optional(),
    cells_parallel: z.number().int().nullable().optional(),
    media: BatteryMediaSchema.nullable().optional(),
    color: BatteryColorSchema.nullish(),
    /** «НЛ-3a»: the one sentence when the table's printer may not fit the name
        on «Шрифт принтера»; null when it fits or the sticker is drawn. */
    fit_warning: z.string().nullish(),
});
export type StationBattery = z.infer<typeof StationBatterySchema>;

/**
 * The orders in work as an assembly table picks them («У-4»), due first.
 *
 * `remaining` is the quantity less what is made, never below zero; since
 * «У-8» the server refuses a run over it, and an item at 0 is drawn as
 * printed rather than offered. `mode` says whether «За виробом» is offered
 * at all.
 */
export const StationOrderItemSchema = z.object({
    battery_id: z.number().int(),
    article: z.string(),
    quantity: z.number().int(),
    made: z.number().int(),
    remaining: z.number().int(),
    battery: BatteryCardSchema.nullable(),
    /** «НЛ-3a»: as on `StationBatterySchema`. */
    fit_warning: z.string().nullish(),
});
export type StationOrderItem = z.infer<typeof StationOrderItemSchema>;

export const StationOrderSchema = z.object({
    id: z.number().int(),
    customer: z.string(),
    external_number: z.string().nullable(),
    due_date: z.string().nullable(),
    stock: z.object({ status: z.string(), sentence: z.string().nullable() }).nullable(),
    items: z.array(StationOrderItemSchema),
});
export type StationOrder = z.infer<typeof StationOrderSchema>;

export const StationOrdersSchema = z.object({
    mode: z.enum(['both', 'order']),
    /** «ДР-7»: how many labels a run by order offers first (1..200, the plant's
        setting). Optional: an older server leaves it out and the card offers 10. */
    label_run_default_quantity: z.number().int().optional(),
    orders: z.array(StationOrderSchema),
});
export type StationOrders = z.infer<typeof StationOrdersSchema>;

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
    /** «И-6d»: the same plan block the station draws. */
    plan: TablePlanSchema.nullish(),
});
export type PhoneWorkplace = z.infer<typeof PhoneWorkplaceSchema>;

export interface CreateUnitsBody {
    workplace_code: string;
    /** Omitted means «the current battery»; the server refuses when there is none. */
    battery_id?: number;
    quantity: number;
    /**
     * The sitting this screen last drew at the table. The wall has no session
     * of its own, so it says what it showed, and a table that changed hands
     * since is answered rather than credited to the newcomer («О-9»). Omitted
     * asserts nothing, the way it does on a bind.
     */
    expected_seat_id?: number;
    /** The order the run is picked by («У-4»); omitted on «За виробом». */
    order_id?: number;
    /**
     * «ДР-2»: answer at once with the run and print in the background; the
     * card then follows it. Omitted = wait for the whole run, as before.
     */
    follow?: boolean;
}

/**
 * The beep's own record («СК-20»): an id minted once per beep and sent with
 * every retry of it, the device clock at the beep, and the device clock at
 * this send. A body without them is the path before the outbox, byte for byte.
 * `device_id` («СК-20c») is the id the page beats with: the server believes a
 * backdated time only for a scan the same device declared in its beat.
 */
export interface ScanClock {
    client_id?: string;
    scanned_at?: string;
    sent_at?: string;
    device_id?: string;
}

export interface ScanBody extends ScanClock {
    serial: string;
    workplace_code: string;
    source?: ScanSource;
}

export interface TestResultBody extends ScanClock {
    serial: string;
    workplace_code: string;
    verdict: 'ok' | 'defect';
    defect_reason?: string;
    defect_stage?: string;
}

/**
 * How long a station scan may go unanswered («СК-20»). Not the client's 20 s:
 * a scan that is not answered in 8 s is kept on the device and sent again, and
 * the person at the bench must not wait on it.
 */
export const SCAN_TIMEOUT_MS = 8_000;

/**
 * «Брак» at a work table («КЯ-1»). The stage may be the table's own or one
 * before it; left out, the server takes the stage before the table.
 */
export interface FloorDefectBody {
    serial: string;
    workplace_code: string;
    defect_reason?: string;
    defect_stage?: string;
}

/** The same from the holder's phone: the open binding is the table. */
export type MyTableDefectBody = Omit<FloorDefectBody, 'workplace_code'>;

/**
 * A new table («Я-19» D7); every key may be left out. The scheme names its zone
 * and the point; «Столи» sends a code and the server reads the zone from its
 * letter. `version` is the scheme version the caller drew over.
 */
export interface CreateWorkplaceBody {
    zone_item_id?: string;
    x?: number;
    y?: number;
    code?: string;
    label_uk?: string;
    station_kind?: StationKind | null;
    /** Who may take the table. Absent and null both mean «anyone» («О-4»). */
    allowed_posts?: string[] | null;
    version?: number;
}

/**
 * Only the keys that changed: an absent key is «не чіпати» on this route.
 *
 * `printer_id: null` is the exception and a real answer — it detaches the
 * table's own printer and sends its labels back to the plant's machine.
 */
export type UpdateWorkplaceBody = Partial<{
    /** Only until the table first works («Я-19» D1). */
    code: string;
    station_kind: StationKind | null;
    label_uk: string;
    is_active: boolean;
    printer_id: number | null;
    /**
     * The restriction, rewritten whole («О-4»). `[]` and null both open the
     * table again — the server stores one spelling of «anyone», so a screen
     * may send whichever it has.
     */
    allowed_posts: string[] | null;
}>;

export interface DefectBody {
    /** Null: «причину не вказано» — the record is not blocked by a cause nobody can name. */
    defect_reason: string | null;
    /** Null: the server writes «ВТК», which charges nobody («П-5», «КЯ-3»). */
    defect_stage: string | null;
}

/**
 * A sweep of the bin, by range and by person («П-8»).
 *
 * `worker_id` carries three answers, not two: a number picks one person's
 * labels, `'unattributed'` picks the ones a free table minted and nobody
 * owns, and null takes everybody in the range. `expected` is the figure the
 * confirm showed -- the server recounts under a lock and refuses a mismatch
 * rather than sweeping a number the person never saw.
 */
export interface LabelDiscardBody {
    start: string;
    end: string;
    worker_id?: number | 'unattributed' | null;
    expected: number;
}

/**
 * The same shape on the discard clock («П-8», the hard erase).
 *
 * The days are when the labels were binned, not when they were printed:
 * «empty what has sat in the bin a week» is a question about the bin.
 */
export interface LabelEraseBody {
    discarded_from: string;
    discarded_to: string;
    worker_id?: number | 'unattributed' | null;
    expected: number;
}

/** One article's share of the labels printed over the range. */
export const PrintedByBatterySchema = z.object({
    battery_id: z.number().int(),
    battery_name: z.string(),
    count: z.number().int(),
});

/** One person's share. A label minted at a free table belongs to nobody and is
    counted in `unattributed` instead, never spread over these rows. The people
    hidden from the reader are one row, «приховано», with no id («Ж-15c»). */
export const PrintedByWorkerSchema = z.object({
    worker_id: z.number().int().nullable(),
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
    /** Of `total`: printed, never binned, and no bench has read them yet. */
    unscanned: z.number().int(),
    /** Binned unused and recoverable from «Викинуті» («П-8»). */
    discarded: z.number().int(),
    /**
     * Erased for good, counted back in here by the day they were PRINTED, so
     * emptying the bin never moves «надруковано» for a day already read.
     */
    erased: z.number().int(),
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

/** One label in the bin or the tombstone, as both lists draw it. */
const BinnedLabelSchema = z.object({
    serial: z.string(),
    battery_id: z.number().int().nullable(),
    battery_name: z.string(),
    printed_at: z.string().nullable(),
    worker_id: z.number().int().nullable(),
    worker_name: z.string().nullable(),
});

/**
 * «Викинуті»: the bin, sweep by sweep.
 *
 * Grouped because a sweep is how the bin is undone — one tap puts back every
 * label of one discard, which is the shape of the mistake being repaired
 * («I binned the wrong day»), not of one stray serial.
 */
export const DiscardedLabelsSchema = z.object({
    start: z.string(),
    end: z.string(),
    total: z.number().int(),
    shown: z.number().int(),
    limit: z.number().int(),
    groups: z.array(
        z.object({
            discarded_at: z.string().nullable(),
            discarded_by_name: z.string().nullable(),
            count: z.number().int(),
            labels: z.array(BinnedLabelSchema),
        }),
    ),
});
export type DiscardedLabels = z.infer<typeof DiscardedLabelsSchema>;

/**
 * «Стерті»: the tombstone, flat and newest first.
 *
 * No grouping and no restore: these rows are the only trace left of a label
 * whose unit is gone, and they are what keeps «надруковано» for a past day
 * from moving when somebody empties the bin.
 */
export const ErasedLabelsSchema = z.object({
    start: z.string(),
    end: z.string(),
    total: z.number().int(),
    shown: z.number().int(),
    limit: z.number().int(),
    labels: z.array(
        BinnedLabelSchema.extend({
            discarded_at: z.string().nullable(),
            discarded_by_name: z.string().nullable(),
            erased_at: z.string().nullable(),
            erased_by_name: z.string().nullable(),
            reprints: z.number().int(),
        }),
    ),
});
export type ErasedLabels = z.infer<typeof ErasedLabelsSchema>;

/**
 * What an erase would take, asked before anything is taken.
 *
 * The panel cannot count this for itself. Two of the four fences the
 * erase applies are invisible to the bin's own list — a scan anywhere in
 * a pack's history, and a serial an unfinished run still owes paper for —
 * so a screen counting by age alone would put a number on the button that
 * the write then refuses, every time and for everybody.
 *
 * `refusal` carries the backend's own sentence when there is nothing to
 * press: a range whose newest day is still too young, or one with nothing
 * old enough in it. The panel draws that sentence instead of a dead
 * button, and never writes its own words for a rule it does not own.
 */
export const ErasableLabelsSchema = z.object({
    start: z.string(),
    end: z.string(),
    safe_end: z.string(),
    erasable: z.number().int(),
    blocked_scanned: z.number().int(),
    blocked_owed: z.number().int(),
    refusal: z.string().nullable(),
});
export type ErasableLabels = z.infer<typeof ErasableLabelsSchema>;

/**
 * What a sweep did, for the toast that has to say what changed.
 *
 * One of the three counts comes back, named after the act. The two
 * `blocked_*` figures are the erase's residue: labels the sweep left in the
 * bin because a station scanned them, or because a run still owes them a
 * print. They default to zero so a discard or a restore -- which return
 * neither -- reads as «nothing left behind», which is the truth for them.
 */
export const LabelSweepResultSchema = z.object({
    discarded: z.number().int().optional(),
    restored: z.number().int().optional(),
    erased: z.number().int().optional(),
    serials: z.array(z.string()).default([]),
    by_battery: z.array(PrintedByBatterySchema).default([]),
    blocked_scanned: z.number().int().default(0),
    blocked_owed: z.number().int().default(0),
});
export type LabelSweepResult = z.infer<typeof LabelSweepResultSchema>;

/** `?date=` when a day is named; absent means today in Kyiv, decided by the server. */
const dayQuery = (date?: string): string => (date ? `?date=${encodeURIComponent(date)}` : '');

/** Both ends of a range, both inclusive Kyiv days. */
const rangeQuery = (start: string, end: string): string =>
    `?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;

/**
 * The erasable read's query: both ends optional, on the discard clock.
 *
 * Absent ends are how «Стерти все, що старше 7 днів» asks its question —
 * the panel cannot know which days are old enough until the server has
 * answered once, so it asks without naming any.
 */
const erasableQuery = (
    discardedFrom?: string,
    discardedTo?: string,
    workerId?: number | 'unattributed' | null,
): string => {
    const params = new URLSearchParams();
    if (discardedFrom) params.set('discarded_from', discardedFrom);
    if (discardedTo) params.set('discarded_to', discardedTo);
    if (workerId !== undefined && workerId !== null) {
        params.set('worker_id', String(workerId));
    }
    const tail = params.toString();
    return tail ? `?${tail}` : '';
};

/** The serials a read asks about, comma-separated the way the route parses them. */
const serialsQuery = (serials: string[]): string =>
    `?serials=${encodeURIComponent(serials.join(','))}`;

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

    /** The tablet's heartbeat («Т-2b»): its row on «Пристрої», and a command if one waits. */
    tabletBeat: async (code: string, body: TabletBeatBody): Promise<TabletBeatResult> => {
        const res = await api.post<Envelope>(
            `${BASE}/station/${encodeURIComponent(code)}/tablet`,
            body,
        );
        return validate(TabletBeatResultSchema, res.data, 'production/station/tablet');
    },

    /** The beat of a tablet with no table in its address («СК-38»): which table is mine? */
    tabletHomeBeat: async (body: TabletBeatBody): Promise<TabletHomeResult> => {
        const res = await api.post<Envelope>(`${BASE}/station/tablet-beat`, body);
        return validate(TabletHomeResultSchema, res.data, 'production/station/tablet-beat');
    },

    /** The PC page's heartbeat («О-4b»): its table on «Пристрої», and a move if one waits. */
    pcBeat: async (code: string, body: PcBeatBody): Promise<PcBeatResult> => {
        const res = await api.post<Envelope>(
            `${BASE}/station/${encodeURIComponent(code)}/pc-beat`,
            body,
        );
        return validate(PcBeatResultSchema, res.data, 'production/station/pc-beat');
    },

    /**
     * The beat of a PC page that knows no table yet («О-4c»): the factory LAN
     * alone, no kiosk cookie, and the same answer — the move waiting for it.
     */
    pcBeatUnseated: async (body: PcBeatBody): Promise<PcBeatResult> => {
        const res = await api.post<Envelope>(`${BASE}/station/pc-beat`, body);
        return validate(PcBeatResultSchema, res.data, 'production/station/pc-beat (unseated)');
    },

    /**
     * The page's answer to a command, sent before it acts on it. `code` is null
     * on the bare `/station` («СК-38»), which has no table to put in the address.
     */
    ackTabletCommand: async (
        code: string | null,
        commandId: string,
        body: {
            device_id: string;
            status: 'done' | 'failed' | 'declined' | 'expired';
            error?: string;
        },
    ): Promise<void> => {
        const page = code === null ? 'tablet-beat' : `${encodeURIComponent(code)}/tablet`;
        await api.post(
            `${BASE}/station/${page}/commands/${encodeURIComponent(commandId)}/ack`,
            body,
        );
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

    /**
     * What became of a run's serials («П-1»): paper, pack, or gone.
     *
     * An empty list asks nothing of the server. A serial it no longer holds
     * is left out of the answer rather than refusing the whole list, so the
     * caller pairs the rows against its own serials and draws the missing
     * ones as erased -- never one row per serial by position.
     */
    getUnitStates: async (serials: string[]): Promise<UnitState[]> => {
        if (serials.length === 0) return [];
        const res = await api.get<Envelope>(`${BASE}/units${serialsQuery(serials)}`);
        return validateList(UnitStateSchema, res.data ?? [], 'production/units');
    },

    /** «ДР-6»: the table's «Передрукувати» pane; `history` scanned rows when > 0. */
    getTableLabels: async (code: string, history = 0): Promise<TableLabels> => {
        const res = await api.get<Envelope>(
            `${BASE}/table-labels${tableLabelsQuery({ workplace_code: code, history })}`,
        );
        return validate(TableLabelsSchema, res.data ?? {}, 'production/table-labels');
    },

    /** «ДР-6» F4: the plant's live labels whose number holds `digits`, this table's first. */
    searchTableLabels: async (code: string, digits: string): Promise<TableLabelSearch> => {
        const res = await api.get<Envelope>(
            `${BASE}/table-labels${tableLabelsQuery({ workplace_code: code, q: digits })}`,
        );
        const data = (res.data ?? {}) as { search?: unknown };
        return validate(TableLabelSearchSchema, data.search, 'production/table-labels/search');
    },

    /** A plain scan; the printer's test label comes back as `ScanDiagnostic` («Р-27p»). */
    scan: async (body: ScanBody): Promise<ScanAnswer> => {
        const res = await api.post<Envelope>(`${BASE}/scan`, body, { timeoutMs: SCAN_TIMEOUT_MS });
        const data: unknown = res.data;
        if (typeof data === 'object' && data !== null && 'diagnostic' in data) {
            return validate(ScanDiagnosticSchema, data, 'production/scan');
        }
        return validate(ScanResultSchema, data, 'production/scan');
    },

    /** The testing table's verdict. `defect` carries the reason and the stage it came from. */
    testResult: async (body: TestResultBody): Promise<ScanResult> => {
        const res = await api.post<Envelope>(`${BASE}/test-result`, body, {
            timeoutMs: SCAN_TIMEOUT_MS,
        });
        return validate(ScanResultSchema, res.data, 'production/test-result');
    },

    /** «Брак» at a welding, soldering or assembly table («КЯ-1»). */
    floorDefect: async (body: FloorDefectBody): Promise<ScanResult> => {
        const res = await api.post<Envelope>(`${BASE}/defect`, body);
        return validate(ScanResultSchema, res.data, 'production/defect');
    },

    /**
     * Take a table from a phone. `displace` is sent only when the worker has
     * already been shown who holds it and chose to take it anyway, and then
     * with the sitting shown: somebody else at the table by the time the
     * request lands comes back `occupied` instead of being released.
     */
    bind: async (
        workplaceCode: string,
        displace?: boolean,
        expectedSeatId?: number,
    ): Promise<BindResult> => {
        const res = await api.post<Envelope>(`${BASE}/bind`, {
            workplace_code: workplaceCode,
            ...(displace === undefined ? {} : { displace }),
            ...(expectedSeatId === undefined ? {} : { expected_seat_id: expectedSeatId }),
        });
        return validate(BindResultSchema, res.data, 'production/bind');
    },

    /**
     * «Пересісти сюди» after a table's code answered `occupied` («СК-23»): the
     * same code, by the same device, within its claim window, with the sitting
     * shown. A refusal comes back as the HTTP error — a 409 for a used code,
     * a 403 for «Вас сьогодні не відмічено…» — whose sentence the screen
     * says in place.
     */
    bindWithCode: async (body: {
        workplace_code: string;
        session_id: string;
        displace: boolean;
        expected_seat_id?: number;
        geo?: unknown;
    }): Promise<Seat> => {
        const res = await api.post<Envelope>(`${BASE}/bind`, body);
        return validate(SeatSchema, res.data, 'production/bind code');
    },

    /** Leave whatever table this phone's worker holds. The route takes no body. */
    release: async (): Promise<ReleaseResult> => {
        const res = await api.post<Envelope>(`${BASE}/release`);
        return validate(ReleaseResultSchema, res.data, 'production/release');
    },

    /** Everybody the seat dialog may offer, in the house order («Р-18»). */
    getSeatable: async (): Promise<SeatablePerson[]> => {
        const res = await api.get<Envelope>(`${BASE}/seatable`);
        return validateList(SeatablePersonSchema, res.data ?? [], 'production/seatable');
    },

    /**
     * A foreman puts somebody at a table («Р-18»). The phone's own answer comes
     * back: `occupied` names whoever sits there, and the second call carries
     * `displace` with that sitting, exactly as the phone does.
     */
    seat: async (
        workplaceCode: string,
        workerId: number,
        displace?: boolean,
        expectedSeatId?: number,
    ): Promise<BindResult> => {
        const res = await api.post<Envelope>(
            `${BASE}/workplaces/${encodeURIComponent(workplaceCode)}/seat`,
            {
                worker_id: workerId,
                ...(displace === undefined ? {} : { displace }),
                ...(expectedSeatId === undefined ? {} : { expected_seat_id: expectedSeatId }),
            },
        );
        return validate(BindResultSchema, res.data, 'production/seat');
    },

    /** Free a table on somebody's behalf — the person has left the bench. */
    releaseTable: async (workplaceCode: string): Promise<ReleaseResult> => {
        const res = await api.post<Envelope>(
            `${BASE}/workplaces/${encodeURIComponent(workplaceCode)}/release`,
        );
        return validate(ReleaseResultSchema, res.data, 'production/release-table');
    },

    /** 15…480 minutes («АВ-2»); outside it the server's own sentence comes back on a 422. */
    setIdleThreshold: async (minutes: number): Promise<ProductionSettings> => {
        const res = await api.put<Envelope>(`${BASE}/idle-threshold`, { minutes });
        return validate(ProductionSettingsSchema, res.data, 'production/idle-threshold');
    },

    /** «У-4»: «order» takes «За виробом» off every assembly table. */
    setPickMode: async (mode: PickMode): Promise<ProductionSettings> => {
        const res = await api.put<Envelope>(`${BASE}/pick-mode`, { mode });
        return validate(ProductionSettingsSchema, res.data, 'production/pick-mode');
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

    createWorkplace: async (body: CreateWorkplaceBody): Promise<CreatedTable> => {
        const res = await api.post<Envelope>(`${BASE}/workplaces`, body);
        return validate(CreatedTableSchema, res.data, 'production/workplaces/create');
    },

    /** «Видалити стіл» / «Прибрати зі схеми» («Я-19» D8): the server picks which. */
    removeWorkplace: async (id: number): Promise<RemovedTable> => {
        const res = await api.delete<Envelope>(
            `${BASE}/workplaces/${encodeURIComponent(String(id))}`,
        );
        return validate(RemovedTableSchema, res.data, 'production/workplaces/remove');
    },

    /** «Я-20»: every table with its zone, devices and printer, in the scheme's order. */
    getTableDevices: async (): Promise<TablesWithDevices> => {
        const res = await api.get<Envelope>(`${BASE}/workplaces/devices`);
        return validate(TablesWithDevicesSchema, res.data, 'production/workplaces/devices');
    },

    /** «Повернути на схему» («Я-20» D4): a table from «Прибрані» stands in a zone again. */
    placeWorkplace: async (
        id: number,
        body: { zone_item_id: string; version?: number },
    ): Promise<PlacedTable> => {
        const res = await api.post<Envelope>(
            `${BASE}/workplaces/${encodeURIComponent(String(id))}/place`,
            body,
        );
        return validate(PlacedTableSchema, res.data, 'production/workplaces/place');
    },

    /**
     * A sticker for a table that is off switches it on first («Я-19» D2) — a
     * write of its own, because the card's GET changes nothing.
     */
    switchOnForSticker: async (id: number): Promise<Workplace> => {
        const res = await api.post<Envelope>(
            `${BASE}/workplaces/${encodeURIComponent(String(id))}/switch-on-for-sticker`,
        );
        return validate(WorkplaceSchema, res.data, 'production/workplaces/switch-on');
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

    /** The hall plan («О-5»): read by whoever may read the floor. */
    getHall: async (): Promise<HallDocument> => {
        const res = await api.get<Envelope>(`${BASE}/hall`);
        return validate(HallDocumentSchema, res.data, 'production/hall');
    },

    /**
     * The whole drawing, and the version it was drawn over. A save over an
     * older version comes back as a 409 whose `code` is `stale_version` and
     * whose sentence names who saved last.
     */
    saveHall: async (version: number, items: HallItem[]): Promise<HallDocument> => {
        const res = await api.put<Envelope>(`${BASE}/hall`, { version, items });
        return validate(HallDocumentSchema, res.data, 'production/hall/save');
    },

    /**
     * Fill an empty plan from the hall workbook; every table it draws becomes
     * a row, switched off («Я-19»). `replace` with the version seen («Я-2»)
     * («Перезаповнити зі схеми заводу») replaces a drawing that is not
     * empty with the workbook's.
     */
    seedHall: async (replace?: { version: number }): Promise<HallDocument> => {
        const res = await api.post<Envelope>(
            `${BASE}/hall/seed`,
            replace ? { replace: true, version: replace.version } : undefined,
        );
        return validate(HallDocumentSchema, res.data, 'production/hall/seed');
    },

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

    /** The packs on one rack of one article, oldest first («П-2»). */
    getRack: async (stage: RackStage, batteryId: number): Promise<Rack> => {
        const res = await api.get<Envelope>(`${BASE}/rack`, {
            params: { stage, battery_id: batteryId },
        });
        return validate(RackSchema, res.data, 'production/rack');
    },

    /** «Знайти виріб»: a 404 or 422 carries the server's own sentence. */
    getUnitTimeline: async (serial: string): Promise<UnitTimeline> => {
        const res = await api.get<Envelope>(`${BASE}/units/${encodeURIComponent(serial)}/timeline`);
        return validate(UnitTimelineSchema, res.data, 'production/unit-timeline');
    },

    /** Everybody «Зарахувати іншому» may name — the same people the route accepts («КЯ-4»). */
    getCreditable: async (): Promise<CreditablePerson[]> => {
        const res = await api.get<Envelope>(`${BASE}/creditable`);
        return validateList(CreditablePersonSchema, res.data ?? [], 'production/creditable');
    },

    /** «Нічиї скани»: the day's scans nobody was bound for, by table and run («КЯ-13»). */
    getUnattributed: async (day: string): Promise<UnattributedDay> => {
        const res = await api.get<Envelope>(`${BASE}/unattributed`, { params: { day } });
        return validate(UnattributedDaySchema, res.data, 'production/unattributed');
    },

    /** Credit a run of nobody's scans to one person: `preview` writes nothing («КЯ-13»). */
    recreditRun: async (body: RecreditRunBody): Promise<RecreditRunResult> => {
        const res = await api.post<Envelope>(`${BASE}/unattributed/recredit`, body);
        return validate(RecreditRunResultSchema, res.data, 'production/unattributed/recredit');
    },

    /** The desk «Позначити брак» picker — the testing table's reasons and stages («КЯ-4»). */
    getDeskDefectOptions: async (): Promise<DefectOptions> => {
        const res = await api.get<Envelope>(`${BASE}/defect-options`);
        return validate(StationDefectOptionsSchema, res.data, 'production/defect-options');
    },

    /** Credit one work scan to the person who did it, with a reason («КЯ-4»). */
    recredit: async (
        eventId: number,
        body: { worker_id: number; reason: string },
    ): Promise<RecreditResult> => {
        const res = await api.post<Envelope>(
            `${BASE}/events/${encodeURIComponent(String(eventId))}/recredit`,
            body,
        );
        return validate(RecreditResultSchema, res.data, 'production/events/recredit');
    },

    /** «Змінити виріб» («КЯ-14»): the active cards, the reasons, the printers. */
    getChangeBatteryOptions: async (): Promise<ChangeBatteryOptions> => {
        const res = await api.get<Envelope>(`${BASE}/units/change-battery/options`);
        return validate(ChangeBatteryOptionsSchema, res.data, 'production/change-battery/options');
    },

    /**
     * Move packs to another article («КЯ-14»). `preview: true` answers every
     * pack's verdict and writes nothing; a commit moves the packs that pass and
     * lists the rest, and a batch where none passes is the server's 409.
     */
    changeBattery: async (body: {
        serials: string[];
        to_battery_id: number;
        reason: string;
        preview: boolean;
    }): Promise<ChangeBatteryResult> => {
        const res = await api.post<Envelope>(`${BASE}/units/change-battery`, body);
        return validate(ChangeBatteryResultSchema, res.data, 'production/change-battery');
    },

    /** The moved packs' labels again, under the article they have now; null is the plant's printer. */
    reprintChanged: async (body: {
        serials: string[];
        printer_id: number | null;
    }): Promise<ChangedReprint> => {
        const res = await api.post<Envelope>(`${BASE}/units/change-battery/labels`, body);
        return validate(ChangedReprintSchema, res.data, 'production/change-battery/labels');
    },

    /**
     * «Видалити назавжди (тестовий виріб)» («КЯ-8»): the programmer's alone.
     * `confirm` is the ten digits typed again; a mismatch is the server's 422
     * sentence, a second delete its 409 — both shown verbatim.
     */
    deleteTestUnit: async (serial: string, confirm: string): Promise<TestUnitDeleted> => {
        const res = await api.delete<Envelope>(`${BASE}/units/${encodeURIComponent(serial)}`, {
            body: JSON.stringify({ confirm_serial: confirm }),
        });
        return validate(TestUnitDeletedSchema, res.data, 'production/units/delete');
    },

    /**
     * The printed-label card's range («П-0»). Both ends are Kyiv days and both
     * are inclusive; a range past the server's ceiling comes back as its own
     * Ukrainian sentence on a 422, which the card shows verbatim.
     */
    getPrinted: async (start: string, end: string): Promise<PrintedLabels> => {
        const res = await api.get<Envelope>(`${BASE}/printed${rangeQuery(start, end)}`);
        return validate(PrintedLabelsSchema, res.data, 'production/printed');
    },

    /**
     * «Викинуті»: the bin over a range of discard days, sweep by sweep.
     *
     * The range is when the labels were binned, not when they were printed --
     * the card above it counts paper, this list counts an act.
     */
    getDiscarded: async (start: string, end: string): Promise<DiscardedLabels> => {
        const res = await api.get<Envelope>(`${BASE}/printed/discarded${rangeQuery(start, end)}`);
        return validate(DiscardedLabelsSchema, res.data, 'production/printed/discarded');
    },

    /** «Стерті»: the tombstone, by the day each label was erased. */
    getErased: async (start: string, end: string): Promise<ErasedLabels> => {
        const res = await api.get<Envelope>(`${BASE}/printed/erased${rangeQuery(start, end)}`);
        return validate(ErasedLabelsSchema, res.data, 'production/printed/erased');
    },

    /**
     * How many binned labels an erase would take now, and what holds the rest.
     *
     * Asked before the confirm is drawn, because the confirm names both
     * numbers: how many would go, and how many stay behind because a bench
     * scanned them. Behind the erase right, so a viewer without it never
     * asks and reads the refusal sentence on the card instead.
     */
    getErasable: async (
        discardedFrom?: string,
        discardedTo?: string,
        workerId?: number | 'unattributed' | null,
    ): Promise<ErasableLabels> => {
        const res = await api.get<Envelope>(
            `${BASE}/printed/erasable${erasableQuery(discardedFrom, discardedTo, workerId)}`,
        );
        return validate(ErasableLabelsSchema, res.data, 'production/printed/erasable');
    },

    /**
     * Bin somebody's unscanned labels («П-8», the soft mode).
     *
     * Reversible by «Повернути»: the numbers stay in the database, no bench
     * takes them, and «надруковано» for those days does not move.
     */
    discardPrinted: async (body: LabelDiscardBody): Promise<LabelSweepResult> => {
        const res = await api.post<Envelope>(`${BASE}/printed/discard`, body);
        return validate(LabelSweepResultSchema, res.data, 'production/printed/discard');
    },

    /** Put serials back from the bin -- one row, or a whole sweep's list. */
    restorePrinted: async (serials: string[]): Promise<LabelSweepResult> => {
        const res = await api.post<Envelope>(`${BASE}/printed/restore`, { serials });
        return validate(LabelSweepResultSchema, res.data, 'production/printed/restore');
    },

    /**
     * Erase binned labels for good («П-8», the hard mode, rank 6 only).
     *
     * The rows leave the database and only the tombstone remains, so
     * «Повернути» stops working for them. The answer's `blocked_*` figures
     * are what the sweep left behind -- labels a bench scanned, or ones a run
     * still owes a print -- and the screen names both rather than reporting
     * a count that is short for reasons nobody can see.
     */
    erasePrinted: async (body: LabelEraseBody): Promise<LabelSweepResult> => {
        const res = await api.post<Envelope>(`${BASE}/printed/erase`, body);
        return validate(LabelSweepResultSchema, res.data, 'production/printed/erase');
    },

    /**
     * «Відмови за період» on «Звірка» («КЯ-2»): kept rows, totals per person
     * and per table. A period past the ceiling is the server's 413 sentence.
     */
    getRefusals: async (q: RefusalsQuery): Promise<PeriodRefusals> => {
        const res = await api.get<Envelope>(`${BASE}/refusals`, { params: refusalsParams(q) });
        return validate(PeriodRefusalsSchema, res.data, 'production/refusals');
    },

    /** The same rows as a sheet, with the same filters. */
    downloadRefusals: (q: RefusalsQuery) =>
        api.download(`${BASE}/refusals.xlsx`, `Відмови_сканування_${q.start}_${q.end}.xlsx`, {
            params: refusalsParams(q),
        }),

    getReconciliation: async (date?: string): Promise<Reconciliation> => {
        const res = await api.get<Envelope>(`${BASE}/reconcile${dayQuery(date)}`);
        return validate(ReconciliationSchema, res.data, 'production/reconcile');
    },

    getReconcileExit: async (): Promise<ReconcileExit> => {
        const res = await api.get<Envelope>(`${BASE}/reconcile/exit`);
        return validate(ReconcileExitSchema, res.data, 'production/reconcile/exit');
    },

    getWorkerScans: async (workerId: number, date?: string): Promise<WorkerScans> => {
        const res = await api.get<Envelope>(
            `${BASE}/worker/${encodeURIComponent(String(workerId))}${dayQuery(date)}`,
        );
        return validate(WorkerScansSchema, res.data, 'production/worker');
    },

    /** «КЯ-15»: the days of `[from, to]` on which the person scanned — the day picker's arrows. */
    getWorkerScanDays: async (workerId: number, from: string, to: string): Promise<ScanDays> => {
        const res = await api.get<Envelope>(
            `${BASE}/worker/${encodeURIComponent(String(workerId))}/days?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
        );
        return validate(ScanDaysSchema, res.data, 'production/worker/days');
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
    getStationBatteries: async (table?: string): Promise<StationBattery[]> => {
        // «НЛ-3a»: the table names its printer, so the estimate is of the roll it prints on.
        const res = table
            ? await api.get<Envelope>(`${BASE}/batteries`, { params: { table } })
            : await api.get<Envelope>(`${BASE}/batteries`);
        return validateList(StationBatterySchema, res.data ?? [], 'production/batteries');
    },

    /** The orders an assembly table picks by («У-4»); behind the kiosk cookie. */
    getStationOrders: async (code: string): Promise<StationOrders> => {
        const res = await api.get<Envelope>(`${BASE}/station/${encodeURIComponent(code)}/orders`);
        return validate(StationOrdersSchema, res.data, 'production/station/orders');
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
    // The run card («ДР-2», P-166 D3/D6): the wall follows a run label by label
    // ---------------------------------------------------------------------

    /**
     * «Р-27w-1» (P-217 W8): «Мій день» at a table, behind the kiosk cookie —
     * the person seated here now, `limit` rows older than `before` (the newest
     * page without it).
     */
    getStationDay: async (
        code: string,
        before: string | null,
        limit: number,
    ): Promise<StationDayFeed> => {
        const res = await api.get<Envelope>(`${BASE}/station/${encodeURIComponent(code)}/day`, {
            params: { limit, ...(before ? { before } : {}) },
        });
        return validate(StationDayFeedSchema, res.data, 'production/station/day');
    },

    /** The table's unfinished run, asked when the station opens — null when there is none. */
    getTableRun: async (workplaceCode: string): Promise<LabelRunView | null> => {
        const res = await api.get<Envelope>(`${BASE}/table-run`, {
            params: { workplace_code: workplaceCode },
        });
        return validate(TableRunSchema, res.data, 'production/table-run').run;
    },

    /** One run of this table, label by label — asked every second while it prints. */
    getLabelRun: async (runId: number, workplaceCode: string): Promise<LabelRunView> => {
        const res = await api.get<Envelope>(`${BASE}/runs/${runId}`, {
            params: { workplace_code: workplaceCode },
        });
        return validate(LabelRunViewSchema, res.data, 'production/runs');
    },

    /** «Зупинити друк»: after the label in hand. */
    stopLabelRun: async (runId: number, workplaceCode: string): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/runs/${runId}/stop`, {
            workplace_code: workplaceCode,
        });
        return validate(LabelRunViewSchema, res.data, 'production/runs/stop');
    },

    /**
     * «Продовжити друк»: the SAME run goes on. `uncertainPrinted` answers
     * «Наклейка № … вийшла цілою?»; null leaves it unanswered.
     */
    continueLabelRun: async (
        runId: number,
        workplaceCode: string,
        uncertainPrinted: boolean | null,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/runs/${runId}/continue`, {
            workplace_code: workplaceCode,
            uncertain_printed: uncertainPrinted,
        });
        return validate(LabelRunViewSchema, res.data, 'production/runs/continue');
    },

    /** «Не друкувати решту»: the never-sent labels' units erased, the uncertain one kept. */
    closeLabelRun: async (
        runId: number,
        workplaceCode: string,
        uncertainPrinted: boolean | null,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/runs/${runId}/close`, {
            workplace_code: workplaceCode,
            uncertain_printed: uncertainPrinted,
        });
        return validate(LabelRunViewSchema, res.data, 'production/runs/close');
    },

    /**
     * «Надрукувати вибрані ще раз» («ДР-4»): the pickable labels from `first`
     * to `last` of this run (one label when they are the same) as a reprint
     * run of its own; the answer is that new run, printing.
     */
    reprintLabelRun: async (
        runId: number,
        workplaceCode: string,
        first: string,
        last: string,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/runs/${runId}/reprint`, {
            workplace_code: workplaceCode,
            first,
            last,
        });
        return validate(LabelRunViewSchema, res.data, 'production/runs/reprint');
    },

    /** «Запуски друку» on the panel: today's runs, a stopped one first. */
    getLabelRuns: async (): Promise<LabelRunRow[]> => {
        const res = await api.get<Envelope>(`${BASE}/label-runs`);
        return validateList(LabelRunRowSchema, res.data ?? [], 'production/label-runs');
    },

    /** One run opened on the panel, label by label. */
    getPanelLabelRun: async (runId: number): Promise<LabelRunView> => {
        const res = await api.get<Envelope>(`${BASE}/label-runs/${runId}`);
        return validate(LabelRunViewSchema, res.data, 'production/label-runs/run');
    },

    /** «Вийшли не всі» from the panel: on the printer of the run's own table. */
    reprintPanelLabelRun: async (
        runId: number,
        first: string,
        last: string,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/label-runs/${runId}/reprint`, {
            first,
            last,
        });
        return validate(LabelRunViewSchema, res.data, 'production/label-runs/reprint');
    },

    /**
     * «Продовжити друк» from the panel, at the run's own table («ДР-4»): no
     * answer about the uncertain label is sent — the server prints the labels
     * after it and leaves it for the table's «Передрукувати».
     */
    continuePanelLabelRun: async (runId: number): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/label-runs/${runId}/continue`, {});
        return validate(LabelRunViewSchema, res.data, 'production/label-runs/continue');
    },

    /** «Не друкувати решту» from the panel, at the run's own table. */
    closePanelLabelRun: async (
        runId: number,
        uncertainPrinted: boolean | null,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/label-runs/${runId}/close`, {
            uncertain_printed: uncertainPrinted,
        });
        return validate(LabelRunViewSchema, res.data, 'production/label-runs/close');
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

    /**
     * «Брак»'s reasons on the holder's phone («КЯ-10»): the station's list
     * behind the phone's own gate. The station's `/defect-reasons` asks for the
     * kiosk cookie, and its 401 threw the worker out of the cabinet.
     */
    getMyTableDefectReasons: async (): Promise<DefectOptions> => {
        const res = await api.get<Envelope>(`${BASE}/my-table/defect-reasons`);
        return validate(StationDefectOptionsSchema, res.data, 'production/my-table/defect-reasons');
    },

    /** «Брак» from the holder's phone, at the table they hold («КЯ-1»). */
    myTableDefect: async (body: MyTableDefectBody): Promise<ScanResult> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/defect`, body);
        return validate(ScanResultSchema, res.data, 'production/my-table/defect');
    },

    createMyTableUnits: async (
        batteryId: number | null,
        quantity: number,
    ): Promise<CreateUnitsResult> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/units`, {
            battery_id: batteryId ?? undefined,
            quantity,
            // «ДР-2»: the phone's card follows the run as the wall's does.
            follow: true,
        });
        return validate(CreateUnitsResultSchema, res.data, 'production/my-table/units');
    },

    /** The same read as the wall's, behind the phone's own gate. */
    getMyTableUnitStates: async (serials: string[]): Promise<UnitState[]> => {
        if (serials.length === 0) return [];
        const res = await api.get<Envelope>(`${BASE}/my-table/units${serialsQuery(serials)}`);
        return validateList(UnitStateSchema, res.data ?? [], 'production/my-table/units');
    },

    /** «ДР-6»: the same pane, of the table this phone's holder is bound to. */
    getMyTableLabels: async (history = 0): Promise<TableLabels> => {
        const res = await api.get<Envelope>(
            `${BASE}/my-table/table-labels${tableLabelsQuery({ history })}`,
        );
        return validate(TableLabelsSchema, res.data ?? {}, 'production/my-table/table-labels');
    },

    searchMyTableLabels: async (digits: string): Promise<TableLabelSearch> => {
        const res = await api.get<Envelope>(
            `${BASE}/my-table/table-labels${tableLabelsQuery({ q: digits })}`,
        );
        const data = (res.data ?? {}) as { search?: unknown };
        return validate(
            TableLabelSearchSchema,
            data.search,
            'production/my-table/table-labels/search',
        );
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

    /** The phone's twin of `getTableRun`: the run of the table this person holds. */
    getMyTableRun: async (): Promise<LabelRunView | null> => {
        const res = await api.get<Envelope>(`${BASE}/my-table/run`);
        return validate(TableRunSchema, res.data, 'production/my-table/run').run;
    },

    getMyTableLabelRun: async (runId: number): Promise<LabelRunView> => {
        const res = await api.get<Envelope>(`${BASE}/my-table/runs/${runId}`);
        return validate(LabelRunViewSchema, res.data, 'production/my-table/runs');
    },

    stopMyTableRun: async (runId: number): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/runs/${runId}/stop`);
        return validate(LabelRunViewSchema, res.data, 'production/my-table/runs/stop');
    },

    continueMyTableRun: async (
        runId: number,
        uncertainPrinted: boolean | null,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/runs/${runId}/continue`, {
            uncertain_printed: uncertainPrinted,
        });
        return validate(LabelRunViewSchema, res.data, 'production/my-table/runs/continue');
    },

    closeMyTableRun: async (
        runId: number,
        uncertainPrinted: boolean | null,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/runs/${runId}/close`, {
            uncertain_printed: uncertainPrinted,
        });
        return validate(LabelRunViewSchema, res.data, 'production/my-table/runs/close');
    },

    reprintMyTableRun: async (
        runId: number,
        first: string,
        last: string,
    ): Promise<LabelRunView> => {
        const res = await api.post<Envelope>(`${BASE}/my-table/runs/${runId}/reprint`, {
            first,
            last,
        });
        return validate(LabelRunViewSchema, res.data, 'production/my-table/runs/reprint');
    },
};
