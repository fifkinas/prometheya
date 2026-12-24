// src/api/authService.ts
import { z } from 'zod';

import { API_BASE_URL, api } from '@/api/client';
import {
    MyPhonesSchema,
    OwnPhoneAnswerResultSchema,
    type MyPhones,
    type OwnPhoneAnswerResult,
    type PhoneAnswer,
} from '@/api/phones.schema';
import {
    PayDaySchema,
    RequestReadersSchema,
    WorkerRequestFileSchema,
    WorkerRequestSchema,
    type RequestReaders,
    type WorkerRequest,
    type WorkerRequestFile,
    type WorkerRequestKind,
} from '@/api/payments.schema';
import { type UploadProgress, xhrUpload } from '@/api/upload';
import {
    BatteryCardSchema,
    BindResultSchema,
    CurrentBatterySchema,
    SeatSchema,
    DayFrameFields,
    HallItemSchema,
    LabelSweepResultSchema,
    NormClockSchema,
    ScanDaysSchema,
    StationKindSchema,
    TablePrinterSchema,
    TempoSchema,
    TimelineEventFields,
    WorkplaceRefSchema,
    WorkplaceSchema,
    type BindResult,
    type LabelSweepResult,
    type ScanDays,
} from '@/api/production.api';
import {
    NotificationPrefsEnvelope,
    type NotificationMode,
    type NotificationPrefsAnswer,
} from '@/api/notificationPrefs.schema';
import { OwnNormBalanceSchema } from '@/api/productionCharts.api';
import { validate } from '@/api/validate';
import { positionBody, positionHeader, type Position } from '@/lib/position';
import { UiSettingsSchema, type UiSettings } from '@/api/uiSettings.schema';

// Server truth for every /api/v1/auth answer: `status` is always there; the
// worker fields appear on success, `detail`/`message` on the other outcomes.
// Validation is report-only (api/validate.ts) — drift goes to Sentry, the
// payload passes through.
export const AuthResponseSchema = z.object({
    status: z.string(),
    worker_id: z.string().optional(),
    /**
     * The card's own id («И-6h»). `worker_id` above is the payroll number,
     * named before this field existed; a table's occupant is compared to this.
     * Optional so an older server's answer still parses.
     */
    worker_pk: z.number().int().optional(),
    worker_name: z.string().optional(),
    role: z.string().optional(),
    has_tg: z.boolean().optional(),
    detail: z.string().optional(),
    message: z.string().optional(),
    /**
     * Whether the `?session=` in the address bar is a code the server would
     * still honour. Null when there was no code to ask about, and absent from
     * an older server's answer — so only an outright `false` means «dead», and
     * everything else reads as «leave the scan alone». Written this way so a
     * browser on yesterday's bundle, and every fixture built before the field
     * existed, still parse.
     */
    qr_valid: z.boolean().nullish(),
    /**
     * «СК-23»: whether the scanned code was a table's and the person now sits
     * there, and what the code did (`seat`). Both absent or null for the wall
     * kiosk's code, for no code, and on an older server.
     */
    seated: z.boolean().optional(),
    seat: SeatSchema.nullish(),
    /**
     * «СК-30», `status: "confirm_device"`: no session, this phone is new to this
     * person. `line` names who confirms; `via` is the same fact as a code.
     */
    via: z.enum(['telegram', 'device']).optional(),
    request_id: z.string().optional(),
    title: z.string().optional(),
    line: z.string().optional(),
});
export type AuthResponse = z.infer<typeof AuthResponseSchema>;

/**
 * What the waiting phone hears from /auth/device-status («СК-30»). `trusted` on
 * `expired` says which of two things the next scan meets: the cabinet at once,
 * or the question again.
 */
export const DeviceStatusSchema = z.discriminatedUnion('status', [
    z.object({
        status: z.literal('pending'),
        via: z.enum(['telegram', 'device']),
        title: z.string(),
        line: z.string(),
    }),
    z.object({ status: z.literal('denied'), detail: z.string() }),
    z.object({ status: z.literal('expired'), detail: z.string(), trusted: z.boolean() }),
    AuthResponseSchema.extend({ status: z.literal('success') }),
]);
export type DeviceStatus = z.infer<typeof DeviceStatusSchema>;

// «Вашу роль змінено: X → Y». `null` is the normal answer — the notice exists
// only between somebody's role changing and their next sign-in, because the
// change kills the session any toast would have been drawn in.
export const RoleNoticeSchema = z.object({
    notice: z
        .object({
            from: z.string(),
            from_label: z.string(),
            to: z.string(),
            to_label: z.string(),
            at: z.string().nullable(),
        })
        .nullable(),
});
export type RoleNotice = z.infer<typeof RoleNoticeSchema>['notice'];

/**
 * What the promotion screen still has to ask for («Х-4», 08.10.2026):
 * `step: null` once the password and the Telegram bot are both in place.
 */
export const PromotionStateSchema = z.object({
    status: z.string(),
    step: z.enum(['password', 'telegram']).nullable(),
    post: z.string(),
    reset: z.boolean(),
});
export type PromotionState = z.infer<typeof PromotionStateSchema>;

/**
 * The answer to the promotion password. The session stays, and a chat that was
 * bound is cleared by the same write («СК-32»), so what is left is the bot.
 */
export const PromotionPasswordSchema = z.object({
    status: z.string(),
    ended: z.number().optional(),
    step: z.enum(['password', 'telegram']).nullable(),
    post: z.string(),
    reset: z.boolean(),
});
export type PromotionPasswordAnswer = z.infer<typeof PromotionPasswordSchema>;

/**
 * Which door a phone number or email opens.
 *
 * Three outcomes, not four. The server folds «a worker» and «nobody» into one
 * `telegram` answer with identical fields on purpose — otherwise the login
 * form would answer «does this person work here» for any number in the
 * country. See the route's own comment for the whole rule.
 */
export const IdentifySchema = z.object({
    status: z.string(),
    outcome: z.enum(['management', 'promoted', 'telegram']),
    /** Stands in for a payroll number on /foreman/request-auth. */
    login_ticket: z.string().nullable(),
    /**
     * Payload for a `?start=lnk_…` deep link. Only a management contact gets
     * one here, and it saves typing a payroll number; a worker's binding link
     * comes from the cabinet («СК-32», `getTelegramLink`).
     */
    telegram_ticket: z.string().nullable(),
    /** «Вас підвищено до …» — only ever set for a management contact. */
    role_label: z.string().nullable(),
    /**
     * With `promoted`: whether this account lost its password to a reset
     * rather than never having had one. The two states are identical in the
     * database and need two different sentences on screen — «вас підвищено»
     * and «ваш пароль скинуло керівництво».
     */
    password_reset: z.boolean(),
    /**
     * The plant's switch «Вхід з дому для працівників» («СК-45», D4): a fact
     * about the plant, the same on all three answers, so it tells nobody what
     * the contact is. Optional for a server from before the door.
     */
    home_login: z.boolean().optional(),
});
export type IdentifyResult = z.infer<typeof IdentifySchema>;

/**
 * «Мій профіль». `editable` comes from the server rather than being decided
 * again here: a form that works out for itself which fields are its to write
 * is how an edit the server will refuse ends up on screen.
 */
export const ProfileSchema = z.object({
    full_name: z.string(),
    unique_code: z.string(),
    specialization: z.string().nullable(),
    /**
     * The post as the person reads it, resolved by the server («Е5»).
     *
     * The code above stays for a client that keys logic off it; this is what
     * goes on screen. Optional rather than required so that a rolled-back
     * server — which answers without the field — makes the profile fall back to
     * the shipped map rather than fail validation and show nothing at all.
     */
    specialization_label: z.string().optional(),
    phone: z.string().nullable(),
    email: z.string().nullable(),
    editable: z.array(z.string()),
    /**
     * Whether this account signs in with a password at all — what decides
     * whether «Налаштування» offers to change one («Р-10»).
     *
     * The server's own gate, shipped once, for the reason `print_for` exists:
     * this modal is mounted in the worker cabinet as well as in the three
     * panels, and a screen working it out from a role code would offer a form
     * the route refuses. Optional so a rolled-back server, which answers
     * without the field, hides the card rather than failing validation.
     */
    password_login: z.boolean().optional(),
    /** Whether a Telegram chat is bound. The fact, never the chat id. */
    telegram_bound: z.boolean().optional(),
    /** The chat went with the phone that bound it («СК-35»), until the person binds again. */
    telegram_lost_with_phone: z.boolean().optional(),
    /** Whose card this is: the photograph's URL is built from it («Т-7»). */
    worker_id: z.number().optional(),
    /** The photograph's version, null with no photograph. See `workerPhotoUrl`. */
    photo_version: z.number().nullable().optional(),
    /**
     * Whether «Мій бейдж» is offered («Т-7»): the gate `GET /auth/my-badge` itself
     * applies, shipped once. Absent on a rolled-back server: no button.
     */
    phone_badge: z.boolean().optional(),
    /** Only on the answer to a save — whether anything actually moved. */
    changed: z.boolean().optional(),
});
export type MyProfile = z.infer<typeof ProfileSchema>;

/** «Т-7»: a one-time badge code. It stays in the view that draws it (`MyBadge`). */
export const MyBadgeSchema = z.object({ code: z.string(), expires_at: z.string() });
export type MyBadgeCode = z.infer<typeof MyBadgeSchema>;

export const TelegramLinkSchema = z.object({ status: z.string(), ticket: z.string() });
export type TelegramLink = z.infer<typeof TelegramLinkSchema>;

/**
 * One signed-in device.
 *
 * Revoked and expired rows are in the list on purpose, which is why `is_live`
 * exists as a field rather than being inferred from a date: «вийшов о 14:20»
 * is the line somebody asking about a strange login needs to read, and the
 * server is the one holding the clock that decides it.
 */
export const DeviceSchema = z.object({
    id: z.number(),
    device: z.string(),
    ip: z.string().nullable(),
    created_at: z.string().nullable(),
    last_seen_at: z.string().nullable(),
    is_live: z.boolean(),
    /** The browser this list is being read in. Exactly one row, or none. */
    is_current: z.boolean(),
    ended_at: z.string().nullable(),
    ended_reason: z.string().nullable(),
    /**
     * «СК-24», «СК-25»: when a table's code last proved this device at the
     * plant, whether it signed in from outside the plant's network, and the
     * server's line about its position — «вхід не з заводу (≈ 3,2 км)»,
     * «геопозиція: відмовлено», or null. Words the server wrote; the screen
     * never measures a distance itself. Optional for an older server.
     */
    proved_at: z.string().nullish(),
    proved_station_code: z.string().nullish(),
    off_plant_network: z.boolean().optional(),
    geo_state: z.string().nullish(),
    place_line: z.string().nullish(),
});
export type Device = z.infer<typeof DeviceSchema>;

/**
 * «Моя явка сьогодні»: how long the person reading this was here today.
 *
 * `allowed` is the server's answer to a question the browser cannot settle on
 * its own — the per-person «Може відмічати себе» switch AND the rank floor
 * under it — so the widget asks rather than reimplementing the rule.
 *
 * `locked` means a director settled the day with «Перезаписати явку»; the
 * fields go read-only rather than offering a save that would come back 409.
 *
 * `shift_status` is the status of the person's own shift that holds the mark
 * («ДФ-1b»): `draft` means it sits among the crew's marks and reaches the
 * board and the 17:40 export only when that shift is handed in. Optional so a
 * server one release behind still parses.
 */
export const SelfAttendanceSchema = z.object({
    date: z.string(),
    allowed: z.boolean(),
    marked: z.boolean(),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    absence_reason: z.string().nullable(),
    locked: z.boolean(),
    marked_at: z.string().nullable(),
    shift_status: z.enum(['draft', 'closed', 'exported']).nullable().optional(),
    /**
     * «Х-10»: how many people somebody actually marked in that draft. Since
     * 29.10.2026 a self-mark stays in a draft only when a crew is being run in
     * it — a draft of untouched prefills is collapsed and closed instead.
     */
    crew_count: z.number().optional(),
    /**
     * «ДФ-3»: the server's answer that this person's own mark never waits in a
     * draft (a supervisor who may mark himself) — the page does not repeat the
     * rank rule. Optional so a server one release behind still parses.
     */
    own_never_waits: z.boolean().optional(),
    /** «ДФ-3»: the marks of other people in the person's own draft of today. */
    draft_others: z.number().optional(),
});
export type SelfAttendance = z.infer<typeof SelfAttendanceSchema>;

/**
 * «Оплата» in the cabinet: the caller's own month, and everything still owed.
 *
 * The same rows the office reads on «Оплати» — one function serves both, so
 * the phone and the cash drawer cannot name two different sums for one day —
 * minus the plant-wide `rates` pair, which the server strips: a number this
 * screen never draws has no business in its payload.
 *
 * `totals` is what the header sums. Its windows slide from the real today, not
 * from the month on screen: «скільки я заробив сьогодні» does not change when
 * the calendar is paged back.
 */
export const MyPaySchema = z.object({
    worker: z.object({
        id: z.number(),
        full_name: z.string(),
        specialization: z.string().nullable(),
        is_archived: z.boolean(),
    }),
    month: z.string(),
    /** The worked days of the month on screen. An absence is not a day here. */
    days: z.array(PayDaySchema),
    /** Days the month settled as «не був», with the reason CODE. Month-bounded. */
    absences: z.array(z.object({ date: z.string(), reason: z.string() })),
    /**
     * The days the plant counts as owed, oldest first — the debt is not
     * month-bounded. Since «БХ-5» the server keeps `owed` days only, so with
     * no «Виплати ведуться з» this is empty.
     */
    unpaid: z.array(PayDaySchema),
    /** «БХ-5»: ISO date, null = no debt is counted; absent from an older server. */
    payouts_from: z.string().nullish(),
    totals: z.object({
        today: z.number(),
        last3: z.number(),
        week: z.number(),
        month: z.number(),
    }),
    debt: z.object({
        days: z.number(),
        hours: z.number(),
        amount: z.number(),
        oldest: z.string().nullable(),
    }),
});
export type MyPay = z.infer<typeof MyPaySchema>;

/**
 * The table this person holds, read from their own phone («М-5»).
 *
 * `binding: null` is an answer and not a refusal: the cabinet asks this on
 * every load, and «you hold no table» simply leaves the tab out. The refusals
 * live on the buttons, where paper is at stake.
 *
 * `moved_from` names the table the person was moved OFF in the very move that
 * seated them here — the bind screen hands them to the cabinet now, so the
 * notice would otherwise live for the second the card is on screen.
 */
export const MyTableSchema = z.object({
    binding: z
        .object({
            workplace: WorkplaceSchema,
            /**
             * Who works at this table, in Ukrainian («О-4»). The same line the
             * wall draws, so the person standing at the table and the screen
             * above it read one sentence. Empty means the table is open.
             */
            allowed_posts_labels: z.array(z.string()).default([]),
            bound_at: z.string().nullable(),
            moved_from: WorkplaceRefSchema.nullable(),
        })
        .nullable(),
    printer: TablePrinterSchema.nullable(),
    current_battery: CurrentBatterySchema.nullable(),
    /**
     * The plant prints only for an order and this is an assembly table
     * (E1 (c), 05.10.2026): the run is picked on the table's tablet, so the
     * phone's run form gives way to the sentence that says where. Defaults to
     * false so an answer cached before the field existed still parses.
     */
    orders_only: z.boolean().default(false),
});
export type MyTable = z.infer<typeof MyTableSchema>;

/**
 * One table as the cabinet offers it while nobody holds one for this person
 * (GET /auth/profile/tables, «П-10»). `refusal` is the «О-4» gate's own
 * sentence — the one `/production/bind` would answer — so the list never
 * offers a table the bind refuses. An occupied table is not refused: the bind
 * names the occupant and asks. A switched-off table arrives refused with its
 * own sentence; the list leaves it out and the plan draws it grey.
 */
export const TakeableTableSchema = z.object({
    id: z.number().int(),
    code: z.string(),
    label_uk: z.string(),
    station_kind: StationKindSchema.nullable(),
    is_active: z.boolean(),
    occupant: z
        .object({
            /** The sitting, and the person when this reader may know them («Ж-15c»). */
            seat_id: z.number().int(),
            worker_id: z.number().int().nullable(),
            full_name: z.string(),
            bound_at: z.string().nullable(),
        })
        .nullable(),
    may_take: z.boolean(),
    refusal: z.string().nullable(),
    allowed_posts_labels: z.array(z.string()).default([]),
    on_plan: z.boolean(),
});
export type TakeableTable = z.infer<typeof TakeableTableSchema>;

export const MyTablesSchema = z.object({
    tables: z.array(TakeableTableSchema),
    /** The hall drawing, or null while the plan is empty — then the plan door is left out. */
    plan: z.object({ version: z.number().int(), items: z.array(HallItemSchema) }).nullable(),
    /** The zone letter the post's group works in («s», «w»), opened first; null for everybody else. */
    home_letter: z.string().nullable(),
});
export type MyTables = z.infer<typeof MyTablesSchema>;

/**
 * One person's own day: what they scanned, and what their labels became.
 *
 * `counts` are scans, and `assembled` is one of them since «П-1»
 * (20.09.2026): the assembly bench reads a filled holder, so whoever packs
 * the cells finally has a figure of their own. `printed` in the same block
 * is paper — the labels the mint made for them that day — and it is the one
 * count there that no scan stands behind.
 *
 * `labels` is that paper properly sliced: printed, of which so many were
 * scanned onto holders, so many binned, so many erased, so many still lying
 * unused. The five add up over one set, which is what lets the card on the
 * phone show them as one sentence, and `unused_serials` is exactly what the
 * «Викинути» button would take — the list and the sweep read one WHERE.
 * Neither book carries a norm: assembly has none, and paper was never
 * output.
 *
 * Two books, and the phone labels them as two: «Огляд» keeps showing the
 * foreman's `pieces` and this block shows the scans. They are allowed to
 * differ — that gap is what «Звірка» exists to measure.
 */
export const MyProductionSchema = z.object({
    date: z.string(),
    counts: z.object({
        printed: z.number().int(),
        assembled: z.number().int(),
        welded: z.number().int(),
        soldered: z.number().int(),
        tested_ok: z.number().int(),
        tested_defect: z.number().int(),
    }),
    printed_by_battery: z.array(
        z.object({
            battery_id: z.number().int(),
            battery_name: z.string(),
            count: z.number().int(),
        }),
    ),
    /**
     * The paper book: one day's labels, sliced by what became of each.
     *
     * `scanned` is the remainder, not a count of `assembled` events, so a
     * pack sent back for rework stays in it instead of falling out of the
     * figures until somebody scans it again.
     */
    labels: z.object({
        printed: z.number().int(),
        scanned: z.number().int(),
        discarded: z.number().int(),
        erased: z.number().int(),
        unused: z.number().int(),
        unused_serials: z.array(z.string()),
    }),
    events: z.array(
        z.object({
            serial: z.string(),
            battery_name: z.string(),
            stage: z.string(),
            workplace_code: z.string().nullable(),
            scanned_at: z.string(),
            defect_reason: z.string().nullable(),
            defect_stage: z.string().nullable(),
            /** «КЯ-15»: what «Мій день» draws. Optional for an older server. */
            id: z.number().int().optional(),
            interval_seconds: z.number().nullable().optional(),
            is_break: z.boolean().optional(),
            batch_size: z.number().int().nullable().optional(),
            ...TimelineEventFields,
        }),
    ),
    /** «КЯ-11»: the day's piles over one pack — «пачками по 7, 5, 7». */
    batch_sizes: z.array(z.number().int()).optional(),
    ...DayFrameFields,
    /**
     * The defects this person MADE that were found on the day («П-5»): the
     * tester named the stage, and the pack's own scan of that stage is theirs.
     * The ones they found themselves are `counts.tested_defect`.
     */
    defects_made: z
        .array(
            z.object({
                serial: z.string(),
                battery_name: z.string(),
                defect_reason: z.string().nullable(),
                defect_stage: z.string().nullable(),
                pass_no: z.number().int(),
                found_at: z.string().nullable(),
                // Absent from home (`/home/production` drops the names of other
                // people, «СК-45»): read as unknown, never as a contract break.
                found_by_name: z.string().nullable().default(null),
            }),
        )
        .optional(),
    /**
     * «КЯ-3»: why the norm's count is not the scan count. Each pack of theirs
     * found faulty on the day (−1, `at` the finding, `made_at` the scan), and
     * each pack they redid (+1). The ordinary first scan is the tiles above
     * and is not listed. Optional for an older server.
     */
    credit: z
        .array(
            z.object({
                kind: z.enum(['redo', 'debit']),
                delta: z.number().int(),
                task: z.string(),
                serial: z.string(),
                battery_name: z.string(),
                pass_no: z.number().int(),
                at: z.string(),
                made_at: z.string().nullable(),
            }),
        )
        .optional(),
    /** The median between their own scans («П-6»); null under two intervals. */
    tempo: TempoSchema.nullable().optional(),
    /**
     * The newest scan of the day with its article's card («У-4»): what the
     * «Стіл» tab draws the way the station does. Optional for an older server.
     */
    latest: z
        .object({
            serial: z.string(),
            stage: z.string(),
            scanned_at: z.string(),
            battery: BatteryCardSchema,
        })
        .nullable()
        .optional(),
    norm: z.object({
        percent: z.number().nullable(),
        without_norm: z.number().int(),
        source: z.enum(['scans', 'foreman']),
        /** «У-5»: «до норми» and the day in segments; no money since «ПР-4». */
        clock: NormClockSchema.nullable().optional(),
        tasks: z.array(
            z.object({
                task: z.string(),
                percent: z.number().nullable(),
                without_norm: z.number().int(),
                articles: z.array(
                    z.object({
                        battery_name: z.string(),
                        count: z.number().int(),
                        norm: z.number().int().nullable(),
                        percent: z.number().nullable(),
                    }),
                ),
            }),
        ),
    }),
    /** «КЯ-5»: the unpaid days of the last month; null when none had a norm. */
    norm_balance: OwnNormBalanceSchema.nullable().optional(),
    /**
     * «ПР-3»: the premium's lines under the balance — the last receipt and the
     * open period, the server's own sentences. Null while the premium is off
     * and on a session opened at a table.
     */
    premium: z
        .object({ lines: z.array(z.string()) })
        .nullable()
        .optional(),
});
export type MyProduction = z.infer<typeof MyProductionSchema>;

const ProfileEnvelope = z.object({ status: z.string(), profile: ProfileSchema });
const MyPayEnvelope = z.object({ status: z.string(), data: MyPaySchema });
const MyTableEnvelope = z.object({ status: z.string(), data: MyTableSchema });
const MyTablesEnvelope = z.object({ status: z.string(), data: MyTablesSchema });
const MyProductionEnvelope = z.object({ status: z.string(), data: MyProductionSchema });
const MyScanDaysEnvelope = z.object({ status: z.string(), data: ScanDaysSchema });
const MyLabelDiscardEnvelope = z.object({ status: z.string(), data: LabelSweepResultSchema });
const MyRequestsEnvelope = z.object({
    status: z.string(),
    requests: z.array(WorkerRequestSchema),
});
const OneRequestEnvelope = z.object({ status: z.string(), request: WorkerRequestSchema });
/**
 * Five minutes for one file of «Звернення»: 50 MB over a 2 Mbit/s corner of the
 * hall is about 200 s. nginx's location for the path reads a body for as long.
 */
const REQUEST_FILE_DEADLINE_MS = 300_000;

/** Where the author's own file is read back from (D7): the cookie travels with an <img>. */
export const myRequestFileUrl = (fileId: number): string =>
    `${API_BASE_URL}/api/v1/auth/profile/requests/files/${fileId}`;

const MyAppealsEnvelope = z.object({
    status: z.string(),
    requests: z.array(WorkerRequestSchema),
    readers: RequestReadersSchema.optional(),
});
const OneFileEnvelope = z.object({ status: z.string(), file: WorkerRequestFileSchema });
const SelfAttendanceEnvelope = z.object({
    status: z.string(),
    attendance: SelfAttendanceSchema,
});
const DevicesEnvelope = z.object({ status: z.string(), sessions: z.array(DeviceSchema) });
// The same schema the session check parses — one definition, so the switch a
// save answers with and the switch the panel started from cannot disagree.
const UiSettingsEnvelope = z.object({ status: z.string(), ui_settings: UiSettingsSchema });

/**
 * The table PIN as a screen may know it («З-5b»): whether there is one and
 * since when. Never the digits, and never the hash — the server has neither
 * to give.
 */
export const StationPinStateSchema = z.object({
    is_set: z.boolean(),
    set_at: z.string().nullable(),
});
export type StationPinState = z.infer<typeof StationPinStateSchema>;
const StationPinEnvelope = z.object({ status: z.string(), data: StationPinStateSchema });
// The login answers with /production/bind's own result, so the station reads
// «bound» and «occupied» exactly as the phone does.
const StationLoginEnvelope = z.object({ status: z.string(), data: BindResultSchema });

/**
 * A badge at a station answers two more ways than the PIN («КЯ-7»): `held`
 * — the holder's own badge at their own table, which opens the 15-second
 * window for a second scan — and `released`, that second scan sent with
 * `release`. `message` is the server's sentence for both.
 */
export const StationBadgeResultSchema = BindResultSchema.extend({
    result: z.enum(['bound', 'occupied', 'held', 'released']),
    release_hint: z.boolean().optional(),
    message: z.string().optional(),
});
export type StationBadgeResult = z.infer<typeof StationBadgeResultSchema>;

const StationBadgeEnvelope = z.object({ status: z.string(), data: StationBadgeResultSchema });
const MyBadgeEnvelope = z.object({ status: z.string(), data: MyBadgeSchema });

export interface StationLoginPayload {
    payroll_number: string;
    pin: string;
    workplace_code: string;
    /** Sent only after the person was shown who holds the table, with that sitting. */
    displace?: boolean;
    expected_seat_id?: number;
}

/** A scanned badge at a station («Т-1»): the code as the wedge typed it. */
export interface StationBadgePayload {
    code: string;
    workplace_code: string;
    /** Sent only after the person was shown who holds the table, with that sitting. */
    displace?: boolean;
    expected_seat_id?: number;
    /** «КЯ-7»: the second scan of the holder's own badge — free the table. */
    release?: boolean;
}

export const authApi = {
    checkSession: async (sessionId: string | null, position?: Position): Promise<AuthResponse> => {
        // Encoded even though today's session ids are uuid-safe: this value
        // arrives from a scanned QR code, i.e. from outside the app.
        //
        // Asked without one too, and the parameter is then left off entirely:
        // the route answers from the cookie alone, which is the only way a
        // phone opened from its home-screen icon (start_url carries no
        // `?session=`) can find out it is still signed in.
        //
        // «СК-25», «СК-33»: the position rides with a scanned code only, in the
        // header `lib/position.ts` writes, because a query string lands in the
        // access logs.
        const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
        const data = await api.get<unknown>(
            `/api/v1/auth/check${query}`,
            sessionId && position ? { headers: positionHeader(position) } : {},
        );
        return validate(AuthResponseSchema, data, 'auth/check');
    },

    /**
     * Ask the server which door this contact opens, before asking for anything
     * else. The scanned code rides along because a worker's bot link is only
     * handed out to somebody standing at a tablet — it is not a credential
     * here, and /auth/login still checks it properly.
     */
    identify: async (payload: {
        contact: string;
        session_id: string | null;
    }): Promise<IdentifyResult> => {
        const data = await api.post<unknown>('/api/v1/auth/identify', payload);
        return validate(IdentifySchema, data, 'auth/identify');
    },

    login: async (payload: {
        session_id: string;
        contact_info: string;
        position?: Position;
    }): Promise<AuthResponse> => {
        const { position, ...body } = payload;
        const data = await api.post<unknown>('/api/v1/auth/login', {
            ...body,
            ...(position ? positionBody(position) : {}),
        });
        return validate(AuthResponseSchema, data, 'auth/login');
    },

    /** Has somebody vouched for this phone? The phone's own cookie is the gate. */
    deviceStatus: async (requestId: string): Promise<DeviceStatus> => {
        const data = await api.get<unknown>(
            `/api/v1/auth/device-status/${encodeURIComponent(requestId)}`,
        );
        return validate(DeviceStatusSchema, data, 'auth/device-status');
    },

    /**
     * The password a promoted manager chooses for themselves.
     *
     * No cookie: the account is not signed in until its Telegram chat is
     * bound. Until 04.09.2026 the binding link came back here, so the person
     * went password → Telegram → in without ever being told to find their
     * director. The trouble was who «the person» is: the only thing that route
     * knows about the caller is that they held a ticket minted for a phone
     * number, and handing the binding link straight back would give a stranger
     * who guessed the number the second factor in the same breath as the
     * password. So the screen sends them to the bot the ordinary way, with
     * their payroll number — a thing the account's owner knows.
     */
    setFirstPassword: (payload: { ticket: string; password: string; code: string }) =>
        api.post<{ status: string }>('/api/v1/auth/set-first-password', payload),

    // No `register` here on purpose: a phone cannot create an account. New
    // hires are entered from «Штат» (staffApi.createWorker), where the payroll
    // number is assigned by the system and REGISTER_WORKERS says who may do it.
    // The phone-side form was also what spent QR codes without signing anybody
    // in — the «QR-код недійсний» the shop reported on 19.08.2026.

    logout: async () => {
        return api.post<{ status: string }>('/api/v1/auth/logout');
    },

    /**
     * Whether anything is waiting to be told to whoever holds this cookie.
     * One route for both doors: a promotion is read by somebody who now signs
     * in with a password, a demotion by somebody back on the QR code.
     */
    getRoleNotice: async (): Promise<RoleNotice> => {
        const data = await api.get<unknown>('/api/v1/auth/role-notice');
        return validate(RoleNoticeSchema, data, 'auth/role-notice').notice;
    },

    ackRoleNotice: async () => {
        return api.post<{ status: string }>('/api/v1/auth/role-notice/ack');
    },

    /** The promotion screen's own read — open while every other route is held. */
    getPromotion: async (): Promise<PromotionState> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/promotion');
        return validate(PromotionStateSchema, data, 'auth/profile/promotion');
    },

    /**
     * The promoted person's first password, set by the cookie they are signed
     * in with, and since «СК-54» (P-187.4, D20) with the code from the keeper:
     * the session was minted by the worker's credential and proves no more
     * than a phone number does.
     */
    setPromotionPassword: async (
        newPassword: string,
        code: string,
    ): Promise<PromotionPasswordAnswer> => {
        const data = await api.post<unknown>('/api/v1/auth/profile/promotion/password', {
            new_password: newPassword,
            code,
        });
        return validate(PromotionPasswordSchema, data, 'auth/profile/promotion/password');
    },

    /**
     * The worker's bot link («СК-32»): a session proved today asks for it in
     * the cabinet, and redeeming it binds the chat that followed it.
     */
    getTelegramLink: async (): Promise<TelegramLink> => {
        const data = await api.post<unknown>('/api/v1/auth/profile/telegram-link', {});
        return validate(TelegramLinkSchema, data, 'auth/profile/telegram-link');
    },

    /** The caller's own card: name, payroll number, post, phone, email. */
    getProfile: async (): Promise<MyProfile> => {
        const data = await api.get<unknown>('/api/v1/auth/profile');
        return validate(ProfileEnvelope, data, 'auth/profile').profile;
    },

    /**
     * Change your own phone or email.
     *
     * Only the keys present are sent, and `null` clears — the server tells an
     * omitted field from one sent as null and treats them differently, so the
     * caller must never pad the payload out with the fields it did not touch.
     */
    updateProfile: async (patch: { phone?: string | null; email?: string | null }) => {
        const data = await api.patch<unknown>('/api/v1/auth/profile', patch);
        return validate(ProfileEnvelope, data, 'auth/profile PATCH').profile;
    },

    /** Today's own mark, and whether it is this person's to write. */
    getMyAttendance: async (): Promise<SelfAttendance> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/attendance');
        return validate(SelfAttendanceEnvelope, data, 'auth/profile/attendance').attendance;
    },

    /**
     * Record how long you were here today.
     *
     * No worker id and no date in the payload, and that is deliberate on both
     * sides: the route writes about the cookie's owner, for today, and nothing
     * on the wire could ask it for anything else.
     */
    markMyAttendance: async (payload: {
        is_present: boolean;
        hours: number;
        minutes: number;
    }): Promise<SelfAttendance> => {
        const data = await api.put<unknown>('/api/v1/auth/profile/attendance', payload);
        return validate(SelfAttendanceEnvelope, data, 'auth/profile/attendance PUT').attendance;
    },

    /**
     * The caller's own money for one month, plus the whole debt.
     *
     * Any day of the month works — the server takes the month it falls in —
     * and the month is sent as a full ISO date because that is what the route
     * parses. No worker id, like everything else under `/profile`: the cookie
     * is the identity, and nothing on the wire could ask for somebody else's.
     */
    getMyPay: async (month: string): Promise<MyPay> => {
        const data = await api.get<unknown>(
            `/api/v1/auth/profile/pay?month=${encodeURIComponent(month)}`,
        );
        return validate(MyPayEnvelope, data, 'auth/profile/pay').data;
    },

    /**
     * The table the caller holds, its printer, and what the plant is making.
     *
     * Asked on every load of the cabinet, which is why it answers instead of
     * refusing when the person holds no table. No worker id, like everything
     * else under `/profile`.
     */
    getMyTable: async (): Promise<MyTable> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/table');
        return validate(MyTableEnvelope, data, 'auth/profile/table').data;
    },

    /**
     * Every table and the hall plan, for the three doors of the unbound «Стіл»
     * tab («П-10»). Behind the BIND gate: off the plant network it answers
     * 403 with the same sentence the bind does.
     */
    getMyTables: async (): Promise<MyTables> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/tables');
        return validate(MyTablesEnvelope, data, 'auth/profile/tables').data;
    },

    /**
     * The caller's own scanned day. The date is the one the cabinet's picker
     * is showing, so «Дані за день» governs this block like it governs the
     * counters above it.
     */
    /** «КЯ-15»: your own days with scans in `[from, to]` — «Мій день»'s ‹ and ›. */
    getMyScanDays: async (from: string, to: string): Promise<ScanDays> => {
        const data = await api.get<unknown>(
            `/api/v1/auth/profile/production/days?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
        );
        return validate(MyScanDaysEnvelope, data, 'auth/profile/production/days').data;
    },

    getMyProduction: async (day: string): Promise<MyProduction> => {
        const data = await api.get<unknown>(
            `/api/v1/auth/profile/production?date=${encodeURIComponent(day)}`,
        );
        return validate(MyProductionEnvelope, data, 'auth/profile/production').data;
    },

    /**
     * Bin your own labels of a day no bench has read («П-8», 20.09.2026).
     *
     * The serials travel, not a count: the phone sends back exactly the
     * numbers it had on screen, so a label scanned onto a holder between
     * the look and the thumb is answered rather than swept. Today and
     * yesterday only — anything older is the brigadier's question, and the
     * server says so in its own sentence.
     */
    discardMyLabels: async (day: string, serials: string[]): Promise<LabelSweepResult> => {
        const data = await api.post<unknown>('/api/v1/auth/profile/labels/discard', {
            day,
            serials,
        });
        return validate(MyLabelDiscardEnvelope, data, 'auth/profile/labels/discard').data;
    },

    /** The caller's own asks, newest first, each with the office's answer on it. */
    getMyRequests: async (): Promise<WorkerRequest[]> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/requests');
        return validate(MyRequestsEnvelope, data, 'auth/profile/requests').requests;
    },

    /**
     * Ask the office for a payout, a raise, or that a day be looked at again.
     *
     * `work_date` and `message` belong to a dispute and are refused on the
     * other two — the CHECK behind the column says so, not just this client.
     * A second open ask of the same kind is refused by name as well, which is
     * why nothing here checks first: the answer to an impatient second tap has
     * to be a sentence, not a silent no-op.
     */
    createRequest: async (payload: {
        kind: WorkerRequestKind;
        work_date?: string;
        message?: string;
        /** A bug's own description of where it was written (D10). */
        context?: Record<string, string | boolean>;
        /** The files that will follow, for the Telegram line (D9). */
        photos?: number;
        videos?: number;
    }): Promise<WorkerRequest> => {
        const data = await api.post<unknown>('/api/v1/auth/profile/requests', payload);
        return validate(OneRequestEnvelope, data, 'auth/profile/requests POST').request;
    },

    /**
     * «Мої звернення» («ЗК-2»): the same rows as `getMyRequests`, plus who
     * reads each written kind (D2a). A key of its own — the two answers have
     * different shapes and must never meet in one cache entry.
     */
    getMyAppeals: async (): Promise<{ requests: WorkerRequest[]; readers: RequestReaders }> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/requests');
        const parsed = validate(MyAppealsEnvelope, data, 'auth/profile/requests');
        return { requests: parsed.requests, readers: parsed.readers ?? {} };
    },

    /**
     * One photo or video onto one's own open request (D6): a raw body with its
     * progress, the phone's own name for it in the query. A refusal is the
     * server's sentence (`ApiError`), word for word.
     */
    uploadRequestFile: async (
        requestId: number,
        file: File,
        options: { onProgress?: (progress: UploadProgress) => void; signal?: AbortSignal } = {},
    ): Promise<WorkerRequestFile> => {
        const data = await xhrUpload<unknown>(
            `/api/v1/auth/profile/requests/${requestId}/files?name=${encodeURIComponent(file.name)}`,
            file,
            {
                method: 'POST',
                contentType: file.type || 'application/octet-stream',
                onProgress: options.onProgress,
                signal: options.signal,
                timeoutMs: REQUEST_FILE_DEADLINE_MS,
            },
        );
        return validate(OneFileEnvelope, data, 'auth/profile/requests/files').file;
    },

    /** Every device this account has signed in on, the current one first. */
    getDevices: async (): Promise<Device[]> => {
        const data = await api.get<unknown>('/api/v1/auth/sessions');
        return validate(DevicesEnvelope, data, 'auth/sessions').sessions;
    },

    /**
     * Sign one device out. `ended_self` means it was this browser, and the
     * cookie is already gone from the same response — the screen has to leave
     * rather than re-render a list it can no longer read.
     */
    endDevice: async (id: number) => {
        return api.delete<{ status: string; ended_self: boolean }>(`/api/v1/auth/sessions/${id}`);
    },

    /** «Вийти з усіх інших пристроїв». This browser is re-minted in the answer. */
    endOtherDevices: async () => {
        return api.delete<{ status: string; ended: number }>('/api/v1/auth/sessions');
    },

    /**
     * The person's known phones («СК-30»), not their sessions: a phone outlives
     * every session opened on it. Refused 403 on a table's session.
     */
    getPhones: async (): Promise<MyPhones> => {
        const data = await api.get<unknown>('/api/v1/auth/devices');
        return validate(MyPhonesSchema, data, 'auth/devices');
    },

    /** The old phone answers «Новий телефон просить доступ». */
    answerPhoneRequest: async (
        requestId: string,
        answer: PhoneAnswer,
    ): Promise<OwnPhoneAnswerResult> => {
        const data = await api.post<unknown>(
            `/api/v1/auth/devices/requests/${encodeURIComponent(requestId)}`,
            { answer },
        );
        return validate(OwnPhoneAnswerResultSchema, data, 'auth/devices/requests');
    },

    /**
     * «Забути пристрій». `ended_self`: the cookie is gone from this same response.
     * `chat_gone`: the person's chat went with the phone it stood on («СК-39»).
     */
    forgetPhone: async (id: number) => {
        return api.delete<{ status: string; ended_self: boolean; chat_gone?: boolean }>(
            `/api/v1/auth/devices/${id}`,
        );
    },

    /**
     * What this account has asked to be told about, with the switches to draw.
     *
     * A GET of its own, unlike the screen settings above, and for the opposite
     * reason: the catalogue is twenty-odd rows cut to this person's rights, it
     * is read by one tab of one modal, and nothing outside that tab changes
     * shape when it arrives. Putting it on the session check would carry it to
     * every panel in the plant every two minutes to be thrown away.
     */
    getNotificationPrefs: async (): Promise<NotificationPrefsAnswer> => {
        const data = await api.get<unknown>('/api/v1/auth/notification-prefs');
        return validate(NotificationPrefsEnvelope, data, 'auth/notification-prefs');
    },

    /**
     * Save the mode, the muted list, or one of them alone.
     *
     * A partial patch like the settings below: the segmented choice sends the
     * mode and a switch sends the list, and neither may reset the other on the
     * way past. The answer carries both back, so the screen redraws from what
     * the server actually stored (invariant 29) rather than from the click.
     */
    updateNotificationPrefs: async (patch: {
        mode?: NotificationMode;
        muted_kinds?: string[];
    }): Promise<NotificationPrefsAnswer> => {
        const data = await api.put<unknown>('/api/v1/auth/notification-prefs', patch);
        return validate(NotificationPrefsEnvelope, data, 'auth/notification-prefs PUT');
    },

    /**
     * Save one of this account's own screen settings.
     *
     * A partial patch like `updateProfile` above and for the same reason: the
     * server treats an absent key as «не чіпати», so a card that draws one
     * switch must send only that switch.
     *
     * There is no matching getter — the settings ride the session check every
     * panel already reads on mount, so the roster never paints once without
     * them and then again with them.
     */
    updateUiSettings: async (patch: {
        show_employment_tint?: boolean;
        show_present?: boolean;
        show_absent?: boolean;
    }): Promise<UiSettings> => {
        const data = await api.put<unknown>('/api/v1/auth/ui-settings', patch);
        return validate(UiSettingsEnvelope, data, 'auth/ui-settings PUT').ui_settings;
    },

    /**
     * Turn the wall tablet into a kiosk: the password buys a year-long
     * `kiosk_token` cookie, and only a socket that carries it gets a QR code.
     * Entered once per tablet by the owner, never by a worker.
     *
     * «СК-28»: a station's lock card sends its table's code, and the server
     * binds the cookie to that table — the bond a backdated bench time is
     * believed by. The wall tablet sends none.
     */
    unlockKiosk: async (password: string, code?: string) => {
        return api.post<{ status: string }>('/api/v1/auth/kiosk-unlock', {
            password,
            ...(code ? { code } : {}),
        });
    },

    /**
     * «Увійти паролем» at a station: a payroll number and the table PIN take
     * this table. `occupied` is an answer, not a refusal — nothing was taken
     * and no session opened, and the caller shows who holds the table before
     * sending the same credentials again with `displace`.
     */
    stationLogin: async (payload: StationLoginPayload): Promise<BindResult> => {
        const data = await api.post<unknown>('/api/v1/auth/station-login', payload);
        return validate(StationLoginEnvelope, data, 'auth/station-login').data;
    },

    /**
     * A badge scanned at a station («Т-1»): the same seat and the same
     * 12-hour table session as the PIN, minus the typing. `occupied` is an
     * answer, as for the PIN; every miss — unknown, lost, archived — is one
     * refusal sentence from the server.
     */
    stationBadge: async (payload: StationBadgePayload): Promise<StationBadgeResult> => {
        const data = await api.post<unknown>('/api/v1/auth/station-badge', payload);
        return validate(StationBadgeEnvelope, data, 'auth/station-badge').data;
    },

    /** A new one-time badge code for this phone: every call mints one («Т-7»). */
    getMyBadge: async (): Promise<MyBadgeCode> => {
        const data = await api.get<unknown>('/api/v1/auth/my-badge');
        return validate(MyBadgeEnvelope, data, 'auth/my-badge').data;
    },

    /** Whether this account has a table PIN, and since when. */
    getMyStationPin: async (): Promise<StationPinState> => {
        const data = await api.get<unknown>('/api/v1/auth/station-pin');
        return validate(StationPinEnvelope, data, 'auth/station-pin').data;
    },

    /** Set this account's own table PIN, or clear it with `null`. */
    setMyStationPin: async (pin: string | null): Promise<StationPinState> => {
        const data = await api.put<unknown>('/api/v1/auth/station-pin', { pin });
        return validate(StationPinEnvelope, data, 'auth/station-pin PUT').data;
    },
};
