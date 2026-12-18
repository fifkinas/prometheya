import { z } from 'zod';

import { api } from '@/api/client';
import {
    ForemanPhoneRequestsSchema,
    PhoneAnswerResultSchema,
    type PhoneAnswer,
    type PhoneAnswerResult,
    type PhoneRequest,
} from '@/api/phones.schema';
import { UiSettingsSchema } from '@/api/uiSettings.schema';
import { validate, validateList } from '@/api/validate';
import { BatteryColorSchema } from '@/lib/batteryColor';
import type { TraineeAnswer } from '@/lib/traineePick';
import type { TrialExtension } from '@/lib/trialProgress';
import type {
    BatteryOption,
    CurrentShift,
    DefectOptions,
    OrderInfo,
    SyncShiftPayload,
    TaskType,
    WorkerInfo,
} from '@/types';

// --- Read-path schemas (report-only, see api/validate.ts) ------------------
// These state what the server actually sends, not what the UI wishes for:
// `specialization`/`description`/`weight` arrive as null, never absent, and
// `task_type` is an open string column by design — an unrecognised value
// renders as its own report column, visibly and harmlessly.

export const WorkerInfoSchema = z.object({
    id: z.number(),
    unique_code: z.string(),
    full_name: z.string(),
    system_role: z.string(),
    specialization: z.string().nullable(),
    is_hidden: z.boolean(),
    /**
     * The director's drag-order of «Довідник посад», and whether the post is a
     * management one — both computed per person by `/foreman/workers`.
     *
     * Declared here or they never arrive. `WorkerInfo` types both as optional,
     * so nothing on the tablet failed to compile while zod quietly dropped
     * them off every roster it parsed, and three things went wrong at once:
     * the «Керівництво» chip was permanently empty and could not be tapped
     * (owner, 28.08.2026); the post chips ignored the dictionary's order and
     * came out in whatever order the roster happened to arrive; and every
     * manager was labelled «Не відмічено» in warning colours rather than
     * «Не потребує відмітки» — the warning that is always on, and so never
     * read by anybody.
     */
    spec_order: z.number().optional(),
    is_management: z.boolean().optional(),
    // Which photograph is current, null for the people who have none. Declared
    // here or it never arrives: zod drops what a schema does not name, so an
    // undeclared key is a face the attendance list would never draw.
    photo_version: z.number().nullable().optional(),
    // Which of the two sticker series this person's post suggests, null when
    // it suggests none («Л-1»). Declared for the same reason as the line
    // above, and forgetting it would fail the same silent way: the print
    // picker back to starting blank, with nothing refusing to compile.
    print_role: z.string().nullable().optional(),
    // The post's group on its dictionary card and the trade it is part of
    // («Л-2a», 07.10.2026) — the trade headings read `trade_group` before
    // their own post lists, so a post a director creates in the welders'
    // group lands under «Зварники» without a deploy. Absent is an older
    // server, and the post lists answer as they did.
    group_code: z.string().nullable().optional(),
    trade_group: z.string().nullable().optional(),
    // Whether the person reading this roster may print for this person
    // («Р-2»). The roster is the attendance list and carries management, so
    // that the director's day can be marked; the print picker offers a
    // narrower list, and the server says per row which rows those are.
    // Absent is an older server, and reads as «leave the row where it is».
    can_print_for: z.boolean().nullable().optional(),
    // «Э-4»: «3 з 5» beside a trainee — the counted days of the stage and its
    // length, by the night's own count. Null off a trainee post; absent is an
    // older server.
    trial_days: z.number().nullable().optional(),
    trial_required: z.number().nullable().optional(),
});

export const OrderInfoSchema = z.object({
    id: z.number(),
    order_number: z.string(),
    description: z.string().nullable(),
});

/**
 * One battery a foreman may record output against.
 *
 * `manufacturer` and `cell_code` are «Ж-1». The picker used to filter this list
 * with three brand strings compiled into the tablet, one of which matched no
 * card at all — so a chip that looked like a filter emptied the list instead.
 * The maker now travels with the row and the chips are derived from the cards
 * the plant actually has.
 *
 * **Null is a real value in both**, not a load that failed: a card named by
 * hand has no cell, and a cell can have no maker — the three prismatic cards,
 * whose factory nobody here has written down, and every code the migration
 * lifted out of a legacy article. Those rows are one group and the tablet names
 * it «Інші» rather than inventing a manufacturer for them.
 */
export const BatteryOptionSchema = z.object({
    id: z.string(),
    name: z.string(),
    norm: z.number(),
    weight: z.string().nullable(),
    manufacturer: z.string().nullable(),
    cell_code: z.string().nullable(),
    /** «Ж-8»: the colour the card is drawn in; null is neutral, absent is an older server. */
    color: BatteryColorSchema.nullable().optional(),
});

/**
 * A trial period that has ended and is waiting for somebody to say what next.
 *
 * `choices` is what the server is prepared to accept, computed against the
 * live dictionary. One entry is still a question — the night stopped applying
 * single-ended trials on 03.09.2026 («день 6 всегда спрашивает», the owner) —
 * so the foreman picks either way. The screen offers exactly this list and
 * nothing it composes itself: a post that has since been retired is not in it,
 * and neither is one that hands out authority.
 */
export const TraineePromotionSchema = z.object({
    id: z.number(),
    worker_id: z.number().nullable(),
    worker_name: z.string(),
    spec_code: z.string(),
    spec_label: z.string(),
    qualifying_days: z.number(),
    ended_on: z.string(),
    choices: z.array(
        z.object({
            code: z.string(),
            label: z.string(),
            // «Р-20»: the post's group, and whether it is that group's
            // «типова посада». Optional so yesterday's server still parses.
            group_code: z.string().nullable().optional(),
            is_group_default: z.boolean().optional(),
        }),
    ),
    // The first step of the pick («Р-20»), in the order the screen asks it:
    // the groups on offer, each with the post an empty pick ends on.
    groups: z
        .array(
            z.object({
                code: z.string().nullable(),
                label: z.string(),
                default_code: z.string().nullable(),
            }),
        )
        .optional(),
    // «Э-2»: the starting value of the extension's days field — the post's
    // own length, held to the field's 1…30.
    // Optional so yesterday's server still parses.
    extension_default_days: z.number().optional(),
});

export type TraineePromotion = z.infer<typeof TraineePromotionSchema>;

const ServerAttendanceSchema = z.object({
    id: z.number(),
    worker_id: z.number(),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    absence_reason: z.string().nullable(),
    // The foreman's own note. Undeclared here until batch 12 — and zod drops
    // what a schema does not name, so the server sent the note, the panel
    // never saw it, and every comment came back empty on the next reload.
    comment: z.string().nullable().optional(),
    // Set by the director's «Перезаписати явку»: this mark is settled, the
    // tablet's autosave can no longer overwrite it, and the row says so
    // instead of letting the foreman fight a WHERE clause he cannot see.
    locked_at: z.string().nullable().optional(),
});

/** Another foreman's note on the same person today — read-only here. */
const OtherForemanCommentSchema = z.object({
    worker_id: z.number(),
    foreman_name: z.string(),
    comment: z.string(),
});

/** Another foreman's handed-in mark on the same person today («Р-23»). */
const OtherForemanMarkSchema = z.object({
    worker_id: z.number(),
    foreman_name: z.string(),
    shift_status: z.enum(['closed', 'exported']),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    absence_reason: z.string().nullable(),
});

const ServerWorkLogSchema = z.object({
    id: z.number(),
    worker_id: z.number(),
    order_id: z.number().nullable(),
    battery_name: z.string(),
    task_type: z.string(),
    amount: z.number(),
    time_period: z.string(),
    is_defect: z.boolean(),
    // Nullable, never absent — the columns are new and most rows predate them.
    defect_reason: z.string().nullable(),
    defect_stage: z.string().nullable(),
});

export const DefectOptionsSchema = z.object({
    reasons: z.array(z.object({ id: z.number(), code: z.string() })),
    // An open list of strings, not an enum: the stages are derived from the
    // production phases on the server, so pinning them here would mean a
    // renamed phase failing validation on the tablet rather than merely
    // reading differently.
    stages: z.array(z.string()),
});

export const CurrentShiftSchema = z.object({
    status: z.string(),
    shift_id: z.number().nullable(),
    shift_status: z.enum(['draft', 'closed', 'exported']),
    // Optional so a tablet running an older bundle against a newer server —
    // and the offline drafts already sitting in IndexedDB — keep parsing.
    submitted_at: z.string().nullable().optional(),
    attendances: z.array(ServerAttendanceSchema),
    // Same omission as `comment` above: the panel reads this list to show what
    // other foremen wrote today, and it arrived stripped to undefined.
    others_comments: z.array(OtherForemanCommentSchema).optional(),
    // Optional for the same reason as the line above: an older server, and the
    // drafts already sitting in IndexedDB, carry no such list.
    others_marks: z.array(OtherForemanMarkSchema).optional(),
    work_logs: z.array(ServerWorkLogSchema),
    // «ДФ-3» C2: only a supervisor's book carries these — it hands in only the
    // people somebody marked, and `undecided_count` is how many untouched
    // prefills the hand-in would leave out. A foreman's book has neither.
    decided_only: z.boolean().optional(),
    undecided_count: z.number().int().optional(),
});

/** One row of `assignable_posts` — a post code under its Ukrainian name. */
export interface AssignablePost {
    code: string;
    label_uk: string;
}

export const SessionCheckSchema = z.object({
    status: z.string(),
    // Present only on success; the error answer carries `detail` instead.
    worker_id: z.string().optional(),
    /** The card's own id («И-6h»), what a table's occupant is compared to. */
    worker_pk: z.number().int().optional(),
    full_name: z.string().optional(),
    /**
     * The sticker series the person's own post suggests («Ч-4») — the same
     * value `print_role` carries on a roster row. The «Друк» tab prefills
     * «Роль» from it when the holder picks his own «Я — …» row. Absent or null:
     * the post is silent, and the person chooses.
     */
    print_role: z.enum(['solderer', 'welder']).nullable().optional(),
    role: z.string().optional(),
    permissions: z.array(z.string()).optional(),
    detail: z.string().optional(),
    // A password a director issued and spoke aloud. While it is true every
    // panel stays shut behind the change form — see PasswordChangeGate.
    must_change_password: z.boolean().optional(),
    // Optional for the same reason as the two above: this answer is also the
    // error answer, and it is read by a tablet that may be running yesterday's
    // bundle against today's server. `useUiSettings` supplies the defaults.
    ui_settings: UiSettingsSchema.optional(),
    /**
     * The newest «Нововведення» entry this person has marked read («Р-24»);
     * null = never, so every entry shows once. Absent (an older server) means
     * the card cannot record a read, and is not drawn.
     */
    seen_changes_at: z.string().nullable().optional(),
    /**
     * The site's version on the server («Ю»): `1.02.07` on a release, `dev` on
     * a local build; and when that build was made. Optional like the rest:
     * an older server sends neither, and nothing is compared then.
     */
    version: z.string().optional(),
    built_at: z.string().nullable().optional(),
    /**
     * How far this person may print for somebody else — the whole plant, their
     * own trade, or nobody («Л-1»).
     *
     * The server works it out once, from the right plus the reach of the post
     * behind it, and this is the only thing either print screen reads to know
     * whether to offer a list of people at all. Both used to decide it from a
     * role code, which is how the same person came to be offered names on one
     * screen and nothing on the other.
     *
     * Optional like the three above: this is also the error answer, and a
     * tablet may be running yesterday's bundle against today's server. Absent
     * reads as «nobody» — offers nothing, refuses nothing.
     */
    print_for: z.enum(['plant', 'trade', 'nobody']).optional(),
    /**
     * The posts this person may put on somebody else's card («Р-15»).
     *
     * The cabinet's person list draws its «Посада» control from this and from
     * nothing else, so the list it offers and the list the save accepts are
     * one list. The server filters it twice — the caller's own trade, and a
     * post a line worker wears — and answers an empty array for everybody the
     * control is not drawn for, a `register_workers` holder included: he edits
     * the whole card from the panel, and four posts would understate that.
     *
     * Optional like the fields above: this is also the error answer, and a
     * phone may be running yesterday's bundle. Absent reads as «nothing», and
     * then the control is simply not there.
     */
    assignable_posts: z.array(z.object({ code: z.string(), label_uk: z.string() })).optional(),
    /**
     * The control-panel sections this bundle opens («Р-16», 24.09.2026) —
     * nav ids, or null for «every section its rights allow», the rule before
     * the column existed. A list only narrows: the nav still draws a section
     * for the right that section's routes check, and an id it does not know
     * is skipped.
     *
     * Optional like the fields above: absent reads as null, so yesterday's
     * server leaves every panel exactly as it was.
     */
    sections: z.array(z.string()).nullable().optional(),
    /**
     * Whether this person may answer «Не пройшов стажування» («К-N16b»).
     *
     * «Груп лідер» and above since 20.09.2026 («Р-17»; brigadier and above
     * from 12.09 until then). The server decides it once, in the service both
     * doors call, and ships the answer here — the panel's «Стажування» list
     * draws the button from it, so nobody is offered one the server refuses.
     *
     * Optional like the fields above: this is also the error answer, and a
     * browser may be running yesterday's bundle. Absent reads as «may not».
     */
    may_end_trial: z.boolean().optional(),
    /**
     * Whether the end of somebody's trial is put to this person at all
     * («Р-17», owner 20.09.2026): «Груп лідер» and «Керівник зміни» — not a
     * senior, a foreman, the director or the programmer. The tablet opens its
     * dialog on this, and the control panel counts the open questions on
     * «Люди» from it. Absent reads as «not asked».
     */
    asked_about_trials: z.boolean().optional(),
    /**
     * The rank of the bundle this person wears («Л-2d», fix 8).
     *
     * `SYSTEM_ROLE_RANK` in `lib/roles.ts` has a row for each of the seven
     * builtins and none for a post bundle — which is what every foreman and
     * senior on the plant wears — so a screen that read the rank from the code
     * saw a line worker and offered buttons the server then refused. The rank
     * is a fact about a bundle and is now answered where the bundles are.
     *
     * Optional like the fields above; absent falls back to the local table.
     */
    rank: z.number().optional(),
    /**
     * Whether this person is an outside partner rather than staff («У-1»,
     * 02.10.2026): the order manager from Dnipro. The panel offers him no
     * «Кабінет працівника» — there is no cabinet for somebody who is not on
     * the plant's books. Absent reads as staff.
     */
    is_external: z.boolean().optional(),
    /**
     * What that bundle is called («Л-2d», fix 8).
     *
     * The local map names the seven builtins; a post bundle it cannot name, and
     * `systemRoleLabel('post_12')` is deliberately the empty string — right
     * under a name in a roster, wrong in a header, where it reads as a broken
     * build. `bundleLabel` in `lib/roles.ts` pairs the two.
     */
    role_label: z.string().optional(),
    /**
     * Which screen the phone opens on: the desktop control panel, the HR
     * calendar, or the person's own cabinet («Л-2d», fix 7i).
     *
     * This was three literal comparisons against the role code `'sub_admin'`,
     * so the day somebody is moved onto their post's own bundle («Л-2c») their
     * phone would have opened a desktop panel. The server decides it from rank
     * and rights, which is what the literal was standing in for.
     *
     * Absent reads as «cabinet» — the screen everybody can open.
     */
    landing: z.enum(['control_panel', 'hr', 'cabinet']).optional(),
    /**
     * Whether the cabinet draws the whole-plant roster with a card per person
     * instead of the one-person dashboard («Л-2d», fix 7i). Same reach that
     * decides printing: a person who may print for anybody on the plant is the
     * person that list is for.
     */
    admin_view: z.boolean().optional(),
    /**
     * Rights this session does NOT hold, each with the sentence to show in
     * place of a control that would come back 403 («Л-2d», fix 4).
     *
     * `refusal` is the server's own wording — the same string the save route
     * refuses with — so the greyed switch and the error behind it cannot drift
     * into two different sentences.
     */
    guards: z
        .object({
            stealth: z.object({ editable: z.boolean(), refusal: z.string().nullable() }).optional(),
            /**
             * «Ж-11b»: the earliest day this session may date «Оформлення» to,
             * by the server's clock (the registration form's `min` and its
             * line); null at full authority, which has no floor.
             */
            employment: z.object({ earliest_since: z.string().nullable() }).optional(),
        })
        .optional(),
    /**
     * A promotion the person has not finished yet («Х-4», 08.10.2026): the
     * error answer carries `code: "promotion_pending"`, the step still
     * missing, the post's name and whether a reset (not a promotion) put the
     * person there. The panel opens the promotion screen on it instead of
     * sending the person away. Absent on every other answer.
     */
    code: z.string().optional(),
    step: z.enum(['password', 'telegram']).optional(),
    post: z.string().optional(),
    reset: z.boolean().optional(),
});
export type SessionCheck = z.infer<typeof SessionCheckSchema>;

// --- Read-only shift report ------------------------------------------------
// Opened from a Telegram link by a foreman checking someone else's numbers.

export const ReadonlyAttendanceSchema = z.object({
    id: z.number(),
    worker_name: z.string(),
    role: z.string(),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    absence_reason: z.string().nullable(),
});

export const ReadonlyWorkLogSchema = z.object({
    id: z.number(),
    worker_name: z.string(),
    // Not `order_number`: the foreman panel does not use production orders and
    // identifies work by battery. The screen printed `wl.order_number` for
    // months, which was always undefined.
    battery_name: z.string(),
    task_type: z.string(),
    amount: z.number(),
    time_period: z.string(),
    is_defect: z.boolean(),
});

export const ReadonlyShiftSchema = z.object({
    status: z.string(),
    foreman_name: z.string(),
    submitted_at: z.string().nullable(),
    attendances: z.array(ReadonlyAttendanceSchema),
    work_logs: z.array(ReadonlyWorkLogSchema),
});
export type ReadonlyShift = z.infer<typeof ReadonlyShiftSchema>;

// --- «Склад» on the foreman's phone («Ж-4b») --------------------------------

/** The picker: a name and a unit, and deliberately no number of stock. */
export const ForemanMaterialSchema = z.object({
    id: z.number(),
    name: z.string(),
    unit: z.string(),
});
export type ForemanMaterial = z.infer<typeof ForemanMaterialSchema>;

/** A switched-on warehouse; the server sends the default one first. */
export const ForemanWarehouseSchema = z.object({
    id: z.number(),
    name: z.string(),
    is_default: z.boolean(),
});
export type ForemanWarehouse = z.infer<typeof ForemanWarehouseSchema>;

/**
 * One line of «Мої рухи», and the answer to a take or a return.
 *
 * `amount` is signed as the ledger stores it (a take is negative) and arrives
 * as a JSON number. `confirmed` is the storekeeper's «Підтверджую» in
 * Telegram; `note` comes back without the bot's stamp.
 */
export const ForemanMoveSchema = z.object({
    id: z.number(),
    at: z.string().nullable(),
    tx_type: z.enum(['OUT', 'RETURN']),
    type_label: z.string(),
    material: z.object({ id: z.number().nullable(), name: z.string(), unit: z.string() }),
    amount: z.number(),
    warehouse: z.object({ id: z.number(), name: z.string() }),
    note: z.string().nullable(),
    confirmed: z.boolean(),
});
export type ForemanMove = z.infer<typeof ForemanMoveSchema>;

/** «Взяв зі складу» is `take`, «Повернув на склад» is `return`. */
export type ForemanMoveKind = 'take' | 'return';

export interface ForemanMoveBody {
    material_id: number;
    /** Positive; the server signs it from the kind. A plain number on the wire. */
    quantity: number;
    /** Omitted means the default warehouse. */
    warehouse_id?: number;
    note?: string;
}

/**
 * `/foreman/request-auth`: a confirmation sent to the bound chat, or, for the
 * right password of an account with no chat, the bot's link to bind one
 * («СК-53»). `expires_at` is the moment the screen says «до 15:47» about.
 */
export type AuthRequestResponse =
    | { status: 'pending'; poll_token: string; expires_at?: string }
    | { status: 'bind_telegram'; link: string; poll: string; expires_at?: string };

/**
 * The roster's day under each name on «Явка» («Р-27» pass 2), from
 * `GET /foreman/shift/current/day` — `Backend/services/forecast.py`.
 *
 * `today_output` is the person's main task today and its credited count;
 * `forecast` the hour the norm closes at their own tempo and with their
 * evening ratio (`ratio_days` says how many working days backed it, 1,15
 * until ten); `table` the table they stand at now; `mark` today's newest mark
 * and whether they made it themselves. Null when there is nothing to say,
 * never a zero.
 */
export const ShiftDayRowSchema = z.object({
    worker_id: z.number().int(),
    today_output: z
        .object({
            task: z.enum(['assembly', 'welding', 'soldering', 'testing']),
            count: z.number().int(),
        })
        .nullable(),
    forecast: z
        .object({
            at_tempo: z.string(),
            with_evening: z.string(),
            ratio_days: z.number().int(),
        })
        .nullable(),
    table: z.object({ label: z.string(), since: z.string() }).nullable(),
    mark: z.object({ at: z.string().nullable(), self: z.boolean() }).nullable(),
});
export type ShiftDayRow = z.infer<typeof ShiftDayRowSchema>;

export const ShiftDaySchema = z.object({
    date: z.string(),
    workers: z.array(ShiftDayRowSchema),
});
export type ShiftDay = z.infer<typeof ShiftDaySchema>;

export const foremanApi = {
    /** The roster's day line: output, the forecast, the table and the mark («Р-27»). */
    getShiftDay: async (): Promise<ShiftDay> => {
        const data = await api.get<unknown>('/api/v1/foreman/shift/current/day');
        return validate(ShiftDaySchema, data, 'foreman/shift/current/day');
    },

    getWorkers: async (): Promise<WorkerInfo[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/workers');
        return validateList(WorkerInfoSchema, data, 'foreman/workers');
    },

    getCurrentShift: async (): Promise<CurrentShift> => {
        const data = await api.get<unknown>(`/api/v1/foreman/shift/current?t=${Date.now()}`);
        // The schema states server truth (task_type is an open string); the
        // static WorkLogItem narrows it to the three types the UI can compose.
        return validate(CurrentShiftSchema, data, 'foreman/shift/current') as CurrentShift;
    },

    getActiveOrders: async (): Promise<OrderInfo[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/orders/active');
        return validateList(OrderInfoSchema, data, 'foreman/orders/active');
    },

    /** «Відкликати звіти»: closed → draft, so the day can be corrected and resubmitted. */
    reopenShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string }>(`/api/v1/foreman/shift/${shiftId}/reopen`),

    updateAttendance: (
        shiftId: number,
        workerId: number,
        isPresent: boolean,
        hours: number | string,
        minutes: number,
        absenceReason?: string | null,
        comment?: string,
    ) =>
        api.put(`/api/v1/foreman/shift/${shiftId}/attendance/${workerId}`, {
            is_present: isPresent,
            hours: Number(hours),
            minutes,
            absence_reason: absenceReason || null,
            // Backend convention: an absent field leaves the stored note
            // alone, "" clears it. Mark toggles omit it; only the comment
            // modal sends it.
            ...(comment !== undefined && { comment }),
        }),

    /**
     * «Скинути явку»: the whole roster present, nine hours («Р-6»).
     *
     * A reset, not a toggle — it overwrites what is on each row. Answers how
     * many rows it wrote, which is what the screen says afterwards.
     */
    markEverybodyPresent: (shiftId: number) =>
        api.post<{ status: string; marked: number }>(
            `/api/v1/foreman/shift/${shiftId}/attendance/all-present`,
        ),

    /**
     * Take the mark off entirely — the person goes back to «Не відмічено».
     *
     * Not the same as marking somebody absent, which is a decision payroll pays
     * out. Until «Р-5» (20.09.2026) there was no way back from a mark at all.
     */
    clearAttendance: (shiftId: number, workerId: number) =>
        api.delete<{ status: string }>(`/api/v1/foreman/shift/${shiftId}/attendance/${workerId}`),

    // battery_name and is_defect are part of the payload on purpose: the backend
    // stores both, and for months the client sent neither — every entry landed as
    // battery "Невідомо" with is_defect NULL, so reports lost the battery column
    // and the defect flow saved nothing (ledger A-23/A-24).
    addWorkLog: (params: {
        shiftId: number;
        workerId: number;
        orderId: number | null;
        batteryName: string;
        taskType: TaskType;
        amount: number;
        timePeriod: string;
        isDefect?: boolean;
        defectReason?: string | null;
        defectStage?: string | null;
    }) =>
        api.post<{ status: string; log_id: number }>(
            `/api/v1/foreman/shift/${params.shiftId}/log`,
            {
                worker_id: params.workerId,
                order_id: params.orderId,
                battery_name: params.batteryName,
                task_type: params.taskType,
                amount: params.amount,
                time_period: params.timePeriod,
                is_defect: params.isDefect ?? false,
                // Sent as null rather than omitted when empty: the server
                // refuses details on a good row, so «нічого не обрано» has to
                // travel as an explicit absence and not as a stale value.
                defect_reason: params.isDefect ? params.defectReason || null : null,
                defect_stage: params.isDefect ? params.defectStage || null : null,
            },
        ),

    deleteWorkLog: (logId: number) => api.delete(`/api/v1/foreman/shift/log/${logId}`),

    checkSession: async (): Promise<SessionCheck> => {
        // Kiosks sit behind an aggressive service worker cache; a stale answer
        // here would let a logged-out tablet look logged in.
        const data = await api.get<unknown>('/api/v1/foreman/check-session', {
            cache: 'no-store',
            params: { t: Date.now() },
        });
        return validate(SessionCheckSchema, data, 'foreman/check-session');
    },

    /**
     * Replaces your own password, proving you hold the current one. The only
     * way out of `must_change_password`, and the only self-service password
     * change in the system — everything else is a director issuing a temporary
     * one to somebody else.
     *
     * Two screens call it: the curtain that flag raises, and the password card
     * in the settings tab of «Мій профіль» («Р-10»). `ended` is how many OTHER
     * devices the change signed out; the one asking is re-minted in the same
     * response, so changing a password never signs anybody out of the screen
     * they are standing on.
     */
    changePin: (currentPin: string, newPin: string) =>
        api.post<{ status: string; message?: string; ended?: number }>(
            '/api/v1/foreman/change-pin',
            {
                current_pin: currentPin,
                new_pin: newPin,
            },
        ),

    // ADDED: shift sync/close (IDOR fixed)
    // `handed_in` / `left_out` come back for a supervisor's book only («ДФ-3»
    // C2): how many marks went into the report, and how many untouched
    // default rows did not.
    syncShift: (payload: SyncShiftPayload) =>
        api.post<{ status: string; detail?: string; handed_in?: number; left_out?: number }>(
            '/api/v1/foreman/sync-shift',
            payload,
        ),

    /**
     * Takes a person off the roster — into the archive, the only way left
     * («Ш-3», the owner, 16.10.2026: «ничего не удаляется»). `mode=archive` is
     * sent explicitly although it is the server's default now: until «Ш-3» the
     * default was the hard delete, and an old server behind a stale proxy must
     * not read silence as that. `reason` is «Звільнений» or «Дубль реєстрації».
     */
    archiveWorker: (workerId: number, reason: 'dismissed' | 'duplicate' = 'dismissed') =>
        api.delete<{
            status: string;
            detail?: string;
            data: { mode: string; full_name: string; unique_code: string };
        }>(`/api/v1/admin/worker/${workerId}`, { params: { mode: 'archive', reason } }),

    getActiveBatteries: async (): Promise<BatteryOption[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/batteries/active');
        return validateList(BatteryOptionSchema, data, 'foreman/batteries/active');
    },

    getDefectOptions: async (): Promise<DefectOptions> => {
        const data = await api.get<unknown>('/api/v1/foreman/defect-reasons');
        return validate(DefectOptionsSchema, data, 'foreman/defect-reasons');
    },

    // --- Management login: password, then Telegram approval ---------------
    // The two tokens are deliberately different values. `poll_token` only asks
    // "has it been approved yet"; the secret that actually approves the login
    // is sent to the Telegram DM and never touches this device.

    /**
     * Start a password login. Identity arrives one of two ways: a payroll
     * number typed at the wall tablet, or a `ticket` from /auth/identify when
     * the person gave a phone number instead — the browser is never told which
     * payroll number is behind it.
     */
    requestAuth: (identity: { foremanCode?: string; ticket?: string }, pinCode: string) =>
        api.post<AuthRequestResponse>('/api/v1/foreman/request-auth', {
            ...(identity.ticket
                ? { ticket: identity.ticket }
                : { foreman_code: identity.foremanCode ?? '' }),
            pin_code: pinCode,
        }),

    /**
     * The login poll — a POST, because the answer to it mints a cookie.
     *
     * It reads like a read and it is not: reaching this URL burns the session
     * and hands back the session cookie. A GET is the one verb everything on
     * the web feels free to repeat by itself — a prefetch, a link scanner, an
     * address-bar completion — and any of those spends a login nobody asked
     * for (M2-19-3). Bodyless, like `confirmAuth` and `denyAuth` beside it:
     * the token is in the path and there is nothing else to send.
     */
    /**
     * `telegram` names a chat bound on the way in («СК-53»), or, while the
     * status is `enter_code`, the chat the bot sent the four digits to, with
     * `expires_at` the moment the code dies (P-197.1). `old_chat_asked`: the
     * code was right and the account's old Telegram is deciding.
     */
    getAuthStatus: (pollToken: string) =>
        api.post<{ status: string; telegram?: string; expires_at?: string }>(
            `/api/v1/foreman/auth-status/${encodeURIComponent(pollToken)}`,
        ),

    /**
     * The four digits the bot sent, typed at the door (P-197.1). `approved`
     * or `accepted`: the poll's next answer carries the cookie; `old_chat_asked`:
     * the old Telegram has to say «Так». A miss is a 400 with the tries left,
     * the fifth a 410, an expired sign-in a 404, a chat taken meanwhile a 409.
     */
    submitBindCode: (poll: string, code: string) =>
        api.post<{ status: 'approved' | 'accepted' | 'old_chat_asked' }>(
            '/api/v1/foreman/bind-code',
            { poll, code },
        ),

    confirmAuth: (confirmToken: string) =>
        api.post<{ status: string; detail?: string }>(
            `/api/v1/foreman/confirm-auth/${encodeURIComponent(confirmToken)}`,
        ),

    // Burns the confirm token server-side. Before F-9 «Ні, заблокувати» only
    // painted a local error and the refused link could still approve the
    // login for the rest of its TTL.
    denyAuth: (confirmToken: string) =>
        api.post<{ status: string; detail?: string }>(
            `/api/v1/foreman/deny-auth/${encodeURIComponent(confirmToken)}`,
        ),

    // --- Shift report shared with other foremen ---------------------------

    getReadonlyShift: async (shiftId: string | number): Promise<ReadonlyShift> => {
        const data = await api.get<unknown>(`/api/v1/foreman/shift/${shiftId}/readonly`);
        return validate(ReadonlyShiftSchema, data, 'foreman/shift/readonly');
    },

    complain: (shiftId: string | number, text: string) =>
        api.post<{ status: string }>(`/api/v1/foreman/shift/${shiftId}/complain`, { text }),

    /**
     * «Повідомити про розбіжність» («Р-23»): tells the other foremen of the
     * date, now, that this draft says something else than what they handed
     * in. Answers the sentence the row shows in place of the button; a second
     * press inside ten minutes is a 429 that says how long ago the first went.
     */
    sendConflictNotice: (
        shiftId: number,
        mark: {
            worker_id: number;
            is_present: boolean;
            hours: number;
            minutes: number;
            absence_reason: string | null;
        },
    ) =>
        api.post<{ status: string; message: string }>(
            `/api/v1/foreman/shift/${String(shiftId)}/conflict-notice`,
            mark,
        ),

    // --- «Нові телефони» («СК-30») ------------------------------------------

    /** The holder's own people. The list of phones itself is `MANAGE_DEVICES`. */
    getDeviceRequests: async (): Promise<PhoneRequest[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/device-requests');
        return validate(ForemanPhoneRequestsSchema, data, 'foreman/device-requests').requests;
    },

    answerDeviceRequest: async (
        requestId: string,
        answer: PhoneAnswer,
    ): Promise<PhoneAnswerResult> => {
        const data = await api.post<unknown>(
            `/api/v1/foreman/device-requests/${encodeURIComponent(requestId)}`,
            { answer },
        );
        return validate(PhoneAnswerResultSchema, data, 'foreman/device-requests/answer');
    },

    // --- Trial periods that have ended ------------------------------------

    getTraineePromotions: async (): Promise<TraineePromotion[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/trainee-promotions');
        return validateList(TraineePromotionSchema, data, 'foreman/trainee-promotions');
    },

    /**
     * «Тепер він зварник» — the post changes and the question closes for everybody.
     *
     * A group alone ends the trial on that group's «типова посада» («Р-20»).
     */
    resolveTraineePromotion: (promotionId: number, answer: TraineeAnswer) =>
        api.post<{
            status: string;
            worker_name: string;
            chosen_spec: string;
            chosen_label: string;
        }>(`/api/v1/foreman/trainee-promotions/${promotionId}/resolve`, {
            ...(answer.chosenSpec !== undefined && { chosen_spec: answer.chosenSpec }),
            ...(answer.chosenGroup !== undefined && { chosen_group: answer.chosenGroup }),
        }),

    /**
     * The other ending: «Не пройшов стажування» («К-N16»).
     *
     * Its own function rather than an argument on the one above, because it is
     * a different act with a different consequence — the person is archived
     * and leaves every roster on every tablet.
     */
    failTraineePromotion: (promotionId: number) =>
        api.post<{
            status: string;
            worker_name: string;
            outcome: string;
        }>(`/api/v1/foreman/trainee-promotions/${promotionId}/resolve`, {
            outcome: 'failed',
        }),

    /**
     * The third ending: «Продовжити стажування» («Э-2») — the question closes,
     * the person stays a trainee, and the next stage is `days` marked days.
     */
    extendTraineePromotion: (promotionId: number, extension: TrialExtension) =>
        api.post<{
            status: string;
            worker_name: string;
            outcome: string;
            chosen_label: string;
            extended_days: number;
        }>(`/api/v1/foreman/trainee-promotions/${promotionId}/resolve`, {
            outcome: 'extended',
            extended_days: extension.days,
            extension_reason: extension.reason,
        }),

    // --- «Склад»: what the foreman took and brought back («Ж-4b») -----------

    getWarehouseMaterials: async (): Promise<ForemanMaterial[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/warehouse/materials');
        return validateList(ForemanMaterialSchema, data, 'foreman/warehouse/materials');
    },

    getWarehouseList: async (): Promise<ForemanWarehouse[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/warehouse/warehouses');
        return validateList(ForemanWarehouseSchema, data, 'foreman/warehouse/warehouses');
    },

    getMyMoves: async (): Promise<ForemanMove[]> => {
        const data = await api.get<unknown>('/api/v1/foreman/warehouse/my-moves');
        return validateList(ForemanMoveSchema, data, 'foreman/warehouse/my-moves');
    },

    /**
     * One take or one return. The same request again within a minute answers
     * the row already written, so a retry after a lost answer is harmless.
     */
    recordWarehouseMove: async (
        kind: ForemanMoveKind,
        body: ForemanMoveBody,
    ): Promise<ForemanMove> => {
        const data = await api.post<unknown>(`/api/v1/foreman/warehouse/${kind}`, body);
        return validate(ForemanMoveSchema, data, `foreman/warehouse/${kind}`);
    },
};
