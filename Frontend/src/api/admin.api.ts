import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';
import { PermissionGroupSchema, PermissionInfoSchema } from '@/api/permissions.schema';

/**
 * Staff roster and admin-side reports.
 *
 * `/admin/leaderboard` is the single busiest endpoint on the frontend — the
 * mobile admin panel, the director dashboard, the warehouse screen and the
 * warehouse tab each called it with their own hand-written `fetch`, their own
 * error handling, and (in two cases) their own copy of the same
 * "keep only the foremen" filter.
 */

/**
 * The «Прохід» line's facts («ХК-3»): one person's record in the Hik-Connect
 * portal, folded by `services/hik_card.doors`. Carried by the roster and by
 * the archive list (a leaver's door is exactly what somebody asks about).
 */
export const DoorSchema = z.object({
    // A string, not an enum: a state a newer server adds must not fail
    // the whole roster — `doorLine` draws nothing for it.
    status: z.string(),
    since: z.string().nullable(),
    face: z.boolean().nullable(),
    error: z.string().nullable(),
});

const EmploymentKindSchema = z.enum(['official', 'unofficial', 'trainee']);

/**
 * «Ж-9» (P-154 B3): the run before the current «Оформлення» — its kind and
 * its first day; `since` null when it is before the records. Null for a first
 * run, absent for a viewer without export_salary.
 */
const EmploymentPreviousSchema = z.object({
    kind: EmploymentKindSchema.nullable(),
    since: z.string().nullable(),
});

/** The card's «Оформлення» block as the save and «Скасувати останню зміну» answer it. */
export const EmploymentBlockSchema = z.object({
    employment_kind: EmploymentKindSchema.nullable(),
    employment_kind_since: z.string().nullable(),
    employment_previous: EmploymentPreviousSchema.nullable(),
    // «Ж-11b»: optional, so an older server's answer still reads.
    employment_earliest_since: z.string().nullable().optional(),
    employment_locked_reason: z.string().nullable().optional(),
});
export type EmploymentBlock = z.infer<typeof EmploymentBlockSchema>;

export const StaffMemberSchema = z.object({
    id: z.number(),
    unique_code: z.string(),
    full_name: z.string(),
    // The backend sends "" rather than null for an unassigned post.
    specialization: z.string(),
    system_role: z.string(),
    // The rank of that bundle, computed by the server («Л-2d», fix 8).
    //
    // `SYSTEM_ROLE_RANK` below knows the seven builtin codes and nothing else,
    // and `GET /admin/roles` leaves post bundles out — so every rank gate on a
    // management screen read a foreman or a senior, who wears their post's own
    // bundle, as a line worker and offered buttons the server refused. Optional
    // because a phone may be running yesterday's bundle: absent falls back to
    // the local table, which is what every one of these sites used to do.
    role_rank: z.number().optional(),
    // Whether this person runs a brigade — the issue-to list of
    // «Видача матеріалу» (owner decision 28, amended 14.09.2026): whoever files
    // shifts for other people and does not hold the control panel, which is
    // foremen and seniors. It replaces `FOREMAN_ROLES`, a set holding the one
    // literal `'sub_admin'`, which was blind to every post bundle.
    //
    // Computed on the BUNDLE, never on the person's effective rights: the panel
    // is ticked per person, and the plant's one foreman carries exactly such a
    // tick — through the effective set she would vanish from the warehouse list
    // because of a right that has nothing to do with materials.
    runs_a_brigade: z.boolean().optional(),
    is_hidden: z.boolean(),
    // Stealth level 1: hidden only from the «Статуси бригадирів» board.
    // is_hidden above is level 3 — hidden everywhere and unmarkable.
    // The numbers climb with how much is hidden; batch 10 swapped 2 and 3 so
    // they finally do. Nothing was stored, so nothing had to be migrated.
    is_hidden_from_status: z.boolean().optional(),
    // Stealth level 2 = is_hidden plus this: visible ONLY on that board.
    show_in_status_when_hidden: z.boolean().optional(),
    // «Поза рейтингом» (`is_hidden_from_rating`) is no longer sent: its one
    // reader, the shop-floor TV board, went with the TV («M2-31»). The column
    // stays on the server so nothing anybody set is deleted.
    // An outside partner, not staff («У-1»): the order manager from Dnipro.
    // On no floor list; HR «Люди» names him last, under his own heading.
    is_external: z.boolean().optional(),
    // ISO date; null means «безстроково». A passed date is cleared by the 03:00
    // job, not by this client — the flags are the only thing anything reads.
    stealth_until: z.string().nullable().optional(),
    stealth_reason: z.string().nullable().optional(),
    // ISO date, null meaning «вже працює». A hire entered before their first
    // day is off every foreman's roster until it arrives — the backend keeps
    // them out of get_allowed_workers, and the screens that show a roster for
    // a chosen DATE compare against that date, not against today.
    starts_on: z.string().nullable().optional(),
    // «Офіційно» / «неофіційно» / «стажер», or absent. Absent has two causes
    // that look identical here and must not be conflated on screen: the card
    // really has no answer yet, or this viewer is not allowed one. The server
    // ships the pair only to holders of export_salary — the same line that
    // keeps a foreman out of the payroll workbook — so the tint and the
    // filters are drawn only where `employment_kind` can be present at all.
    //
    // «Стажер» is the paper status, unrelated to the trainee POSTS in
    // «Довідник посад»: the post says what somebody does, this says how the
    // office carries them. They routinely disagree, and nothing joins them.
    employment_kind: z.enum(['official', 'unofficial', 'trainee']).nullable().optional(),
    // The first working day, as a fact. `starts_on` above is the plan and is
    // cleared once it arrives, so it cannot answer «відколи ця людина працює».
    employed_since: z.string().nullable().optional(),
    // Since when the card carries THAT `employment_kind` («Е6»). Re-stamped
    // every time the office changes the filing, cleared when it is cleared:
    // «офіційно» without a date cannot answer the question payroll asks.
    employment_kind_since: z.string().nullable().optional(),
    // «Ж-9» (P-154 B3): the card's line about the run before, and its cancel
    // button, read it; on the same office gate as the pair above.
    employment_previous: EmploymentPreviousSchema.nullable().optional(),
    // «Ж-11b», on the same office gate, read for the viewer: the earliest day
    // a date of «Оформлення» may take (null at full authority, which has no
    // floor), and the sentence that locks «Оформлення» on the viewer's own
    // card (null on everybody else's).
    employment_earliest_since: z.string().nullable().optional(),
    employment_locked_reason: z.string().nullable().optional(),
    // The trainee POST — the other axis entirely, and unrelated to the paper
    // «стажер» in `employment_kind` above. Started when somebody goes onto a
    // post flagged `is_trainee`, ended when they come off it, whether by the
    // answer on a tablet or by the dossier assigning a real post.
    //
    // Both ride on EXPORT_SALARY with the pair above and are absent, not null,
    // for a viewer the columns never reached.
    internship_started_on: z.string().nullable().optional(),
    internship_ended_on: z.string().nullable().optional(),
    // «Э-4»: where the trial stands — «день 3 з 5», the marked dates, the
    // extension that set its length. Counted by the server with the night's
    // own query; null off a trainee post, absent from an older server. Not
    // behind EXPORT_SALARY: it is a count of attendance marks.
    trial: z
        .object({
            days: z.number(),
            required: z.number(),
            dates: z.array(z.string()),
            since: z.string().nullable(),
            extended_on: z.string().nullable(),
            reason: z.string().nullable(),
            waiting: z.boolean(),
        })
        .nullable()
        .optional(),
    // The author as an id, not a name: they are in this very roster, so the
    // card resolves them locally instead of the server joining for it.
    stealth_set_by_id: z.number().nullable().optional(),
    stealth_set_at: z.string().nullable().optional(),
    // No is_elite since D1: the per-person Control Panel override became an
    // ordinary access_control_panel row in the dossier's rights matrix.
    // No pay rates: the four columns were edited on three screens and read by
    // no calculation anywhere, so the server stopped sending them and the
    // screens stopped offering them (audit 26.08.2026, M-6).
    // Labels PRINTED today. The live figure: a label is printed before the
    // battery is built, so this is what moves during a shift.
    today_total: z.number(),
    // Work RECORDED today, net of scrap — the figure payroll is computed from,
    // merged by the same core/output.py the export uses. It stays at zero for
    // most of the day and that is the truth, not a gap: nothing is recorded
    // until a foreman writes the shift up. Every roster shows both, each
    // named (owner decision, 22.08.2026).
    today_output: z.number(),
    // Roster sort rank from the director's drag-order of «Довідник посад» —
    // replaces the retired frontend ROLE_PRIORITY copy. Missing → sort last.
    spec_order: z.number().optional(),
    // Management by bundle or by post, decided on the server
    // (services/role_service.is_management_worker). Nobody ticks the director
    // in, so an empty attendance row for one of these is the normal state
    // rather than something to warn about.
    is_management: z.boolean().optional(),
    // «Може відмічати себе» — does this person appear in their OWN attendance
    // list? False for everybody by default, which is the rule the plant already
    // runs on: the mark is written when the shift is submitted, so a row for
    // yourself is a row nobody ever taps.
    can_mark_self: z.boolean().optional(),
    // Whether that switch means anything for this person: the rank floor and
    // the one excluded bundle, answered by `self_attendance` («Л-2d», fix 4).
    // The dossier used to decide it by role name — «not `worker` and not `hr`»
    // — which calls every post bundle management, so a welder on his post's own
    // bundle was shown a switch that saves and then changes nothing.
    marks_own_hours: z.boolean().optional(),
    // Where that switch starts on this person's post («Ч-1»): on for the two
    // seniors and the group leader, off for everybody else. The dossier writes
    // «За посадою: увімкнено / вимкнено» beside the switch from it.
    self_mark_default: z.boolean().optional(),
    // Which photograph is current, or null when the person has none. The
    // number, never the image: this roster is refetched every two minutes on
    // every management screen. It goes into the <img> URL, and that is what
    // makes a replaced photograph win against a month-long immutable cache.
    photo_version: z.number().nullable().optional(),
    // The «Прохід» line («ХК-3»). Null for an outside partner and for a
    // person the mirror has no row for — then the card draws no line at all.
    door: DoorSchema.nullable().optional(),
});
export type StaffMember = z.infer<typeof StaffMemberSchema>;

/**
 * A person the plant has parted with, whose payroll number is still theirs.
 *
 * Deliberately not a `StaffMember`: none of the pay rates, today's output or
 * the stealth flags mean anything for somebody who no longer works here, and
 * the one field the roster cannot supply — who archived them, and when — is
 * resolved by the server, because this list is precisely what the roster omits.
 */
export const ArchivedWorkerSchema = z.object({
    id: z.number(),
    unique_code: z.string(),
    full_name: z.string(),
    specialization: z.string(),
    system_role: z.string(),
    archived_at: z.string().nullable(),
    archived_by: z.string(),
    // Why they are in the archive: 'dismissed', 'internship_failed', or null
    // for everybody archived before the column existed («К-N16»). Read only
    // through `lib/workerStatus.ts`, which holds the same rule the server
    // holds in `core/worker_status.py` — nothing on screen reads the raw code.
    archive_reason: z.string().nullable(),
    // The «Прохід» line for somebody who left («ХК-3b»): taken, still waiting
    // for a way, or none. Absent on the one-person card's answer.
    door: DoorSchema.nullable().optional(),
});
export type ArchivedWorker = z.infer<typeof ArchivedWorkerSchema>;

/**
 * One archived person, everything the plant still holds on them.
 *
 * The extra fields over `ArchivedWorkerSchema` are the reason this is a
 * separate request and not a wider list: a phone number, an email and how the
 * person was employed, for everybody who has ever left, would otherwise be
 * shipped to a browser every time «Архів» is opened.
 */
export const ArchivedCardSchema = ArchivedWorkerSchema.extend({
    archived_at: z.string(),
    phone: z.string().nullable(),
    email: z.string().nullable(),
    photo_version: z.number().nullable(),
    /** Both absent unless the viewer holds `export_salary` («M2-21a»). */
    employment_kind: z.string().nullable().optional(),
    employed_since: z.string().nullable().optional(),
});
export type ArchivedCard = z.infer<typeof ArchivedCardSchema>;

/**
 * The full profile payload.
 *
 * The stealth flags are optional AND the backend now treats an omitted field
 * as "leave it alone" (it used to default to `false`, so a partial payload
 * silently un-hid a worker — the mobile admin panel did exactly that). Only
 * «Директор» may send them; anyone else gets a 403.
 */
export interface WorkerProfileUpdate {
    specialization: string;
    /**
     * The person's name. Follows the FLAGS' rule, not the contacts' — absent
     * means «не чіпати» and there is no null: a card with no name is not a
     * state, so «стерти» is not one of the answers.
     */
    full_name?: string;
    // The four pay rates are gone from this payload, and from the server's
    // (audit M-6): nothing calculated from them. The columns keep what was
    // already typed into them, and no screen offers to change it.
    is_hidden?: boolean;
    is_hidden_from_status?: boolean;
    show_in_status_when_hidden?: boolean;
    /** Follows the flags' rule: an absent key means «не чіпати». */
    can_mark_self?: boolean;
    // These two break the "omitted means unchanged" rule the flags follow,
    // because null is a real value here («безстроково», «без причини»). The
    // backend reads pydantic's model_fields_set to tell the two apart, so the
    // key must be ABSENT to leave the stored value alone — never sent as null.
    stealth_until?: string | null;
    stealth_reason?: string | null;
    unique_code?: string;
    /**
     * Contacts follow the stealth pair's rule, not the flags': the key must be
     * ABSENT to leave the stored value alone, and `null` CLEARS it. A worker
     * card that always sent them would wipe a phone on a post-only save.
     */
    phone?: string | null;
    email?: string | null;
    /** Same absent-vs-null contract once more: null means «вже працює». */
    starts_on?: string | null;
    /**
     * And once more for the two office columns: null is «не вказано», which HR
     * reaches deliberately when a card was filled in wrongly, so a save from a
     * form that does not show them must leave the keys out entirely.
     */
    employment_kind?: 'official' | 'unofficial' | 'trainee' | null;
    /**
     * «Діє з» («Ж-9b»): the day the kind counts from. Absent with a changed
     * kind is today; alone, it corrects the date of the kind already filed.
     */
    employment_kind_since?: string;
    employed_since?: string | null;
    /**
     * The answer to «Змінити посаду?» («К-N6»). Sent only as `true` —
     * «Залишити персональні винятки»; an absent key is the default answer,
     * «Застосувати права посади», which wipes the exceptions.
     */
    keep_overrides?: boolean;
    /**
     * «Це інша людина» for a rename that resembles another card («ДЛ-1a»,
     * P-159 D4). Sent only as `true`, only beside a changed `full_name`, and
     * only once the card showed the similar cards and the tick was set.
     */
    allow_duplicate_name?: boolean;
}

/**
 * What a post change did to the person's rights — a report, not a question.
 *
 * Since D1 moving somebody onto a post APPLIES that post's base; since «К-N6»
 * the card asks BEFORE sending whether the personal exceptions go with the
 * old post (the default) or stay, and the server answers with what actually
 * happened. Null when the post did not change, or the move landed on the
 * bundle already worn.
 */
export interface RightsReset {
    old_role: string;
    new_role: string;
    new_role_label: string;
    removed_overrides: number;
    /** How many exceptions rode across the move; absent from an older server. */
    kept_overrides?: number;
    /**
     * «СК-54»: the hour and the six digits a keeper's promotion opened, shown
     * once on the card; null for anybody else's move, absent from an older server.
     */
    first_password?: FirstPasswordHour | null;
}

/**
 * The keeper's hour and its code («СК-54», P-187.4): what a reset, a keeper's
 * promotion and «Відкрити вікно для пароля» answer, once. The card shows the
 * code to this keeper and nobody else; only its digest stays on the server.
 */
export interface FirstPasswordHour {
    open_until: string;
    code: string;
}

/**
 * One person's rights, as the dossier's «Права» tab draws them: the post's
 * base, the two arrays of personal deviations, the effective set, and what
 * THIS viewer may touch — `editable`/`refusal`/`locked` are data, so the
 * panel greys a checkbox out instead of letting the save come back 403.
 */
export const WorkerRightsSchema = z.object({
    worker_id: z.number(),
    full_name: z.string(),
    /** The bundle's name — for a post wearer, the post's own name. */
    role_label: z.string(),
    /** Whether this person signs in with a password rather than the tablet QR. */
    long_session: z.boolean(),
    /**
     * Whether the account holds a credential of any kind today.
     *
     * The «Відкрити вікно для пароля» button is drawn from this and the stamp
     * below, and from nothing the browser works out for itself: a promotion
     * made in another tab five minutes ago is a fact only the server has.
     * Optional so that a rolled-back server, which answers without either
     * field, hides the button rather than failing the whole tab's validation
     * and leaving a director with no rights screen at all.
     */
    has_password: z.boolean().optional(),
    /**
     * Whether the bundle is an outside partner's («У-1»). Since «СК-54» it
     * no longer changes the road to a password: one set of tools for both.
     * Optional: absent reads as a plant account.
     */
    is_external: z.boolean().optional(),
    /** Whether a Telegram chat is bound. Optional: absent reads as no chat. */
    has_telegram: z.boolean().optional(),
    /**
     * «СК-53»: an old chat still has its say (seven days after a new password
     * or a promotion took it off). «Відключити Telegram» is drawn on this too.
     */
    old_telegram_has_say: z.boolean().optional(),
    /** When the hour to invent a first password runs out; null means shut. */
    first_password_open_until: z.string().nullable().optional(),
    /**
     * Whether that hour is still running, as the SERVER's clock sees it.
     *
     * A boolean rather than a comparison done here, for the reason `is_live`
     * exists on a device row: a tab left open since the morning would go on
     * drawing a window that shut before lunch. The date above is only for the
     * sentence «до 14:35».
     */
    first_password_open: z.boolean().optional(),
    /**
     * The sign-in standing («СК-52»), as far as the card reads it today: the
     * road to a first password. `code_live` makes the hour's button
     * «Дати новий код» («СК-54»). Optional and loose, so a rolled-back
     * server, or a standing with more fields than this, still parses.
     */
    sign_in: z.looseObject({ road: z.string().nullable().optional() }).nullable().optional(),
    base: z.array(z.string()),
    granted: z.array(z.string()),
    revoked: z.array(z.string()),
    effective: z.array(z.string()),
    /**
     * «БХ-2c»: rights the stored state switches on that a hard pair holds back
     * (`manage_pay_rates` beside a revoked `export_salary`). The row is drawn
     * on and its hint says what it waits for; `effective` stays what acts.
     * Optional, so an older cached answer still parses.
     */
    not_acting: z.array(z.string()).optional(),
    /**
     * Whether the person differs from their post's base at all («К-N6») — the
     * server's answer, because the two arrays above carry known codes only and
     * a leftover unknown one is still something to give back. Optional, so a
     * rolled-back server falls back to counting the arrays.
     */
    has_custom_rights: z.boolean().optional(),
    /**
     * The stored codes this release has no right for — `granted`/`revoked`
     * above are the known ones, because the matrix cannot draw a badge on a
     * row it has not got. A wipe takes these away too and the journal counts
     * them, so the dialog that names what would go has to see them.
     */
    unknown_overrides: z
        .object({ granted: z.array(z.string()), revoked: z.array(z.string()) })
        .optional(),
    /**
     * What «Повернути права посади» would do, answered by the side that knows.
     *
     * The panel never sees bundle CODES, and whether a repoint ends sessions
     * is a comparison of two bundles' rights — so both sentences under that
     * button are written from here («К-N8» review, 11.09.2026). `label` is the
     * post's own base; `moves_bundle` says the person would leave the bundle
     * named by `role_label` above; `ends_sessions` is the logout warning, true
     * for a real bundle move even when both arrays are empty and false when a
     * bundle differs by name alone. Optional: a rolled-back server leaves the
     * panel on its old sentence rather than on none.
     */
    post_base: z
        .object({
            label: z.string(),
            moves_bundle: z.boolean(),
            ends_sessions: z.boolean(),
            /**
             * «Л-0» (12.09.2026): what the press takes, named by the server.
             * `losing` is every right held today that the post's base lacks,
             * in matrix order; `loses_password_login` says the person would be
             * back to the QR; `post_in_dictionary` false means the post has no
             * row in «Довідник посад», so «the post's base» is «Працівник» by
             * fallback — the foreman's case, and the reason a dialog naming
             * only the move read as «Бригадир» → «Бригадир». All optional: a
             * rolled-back server leaves the dialog on the move sentence.
             */
            post_label: z.string().optional(),
            post_in_dictionary: z.boolean().optional(),
            losing: z.array(z.object({ code: z.string(), label_uk: z.string() })).optional(),
            loses_password_login: z.boolean().optional(),
        })
        .optional(),
    /**
     * The panel sections this person's bundle is narrowed to, or null for
     * every one the rights open («Р-16») — what the panel row names.
     */
    panel_sections: z.array(z.string()).nullable().optional(),
    /** The break-glass pair on a «Директор» wearer — not strippable by anybody. */
    locked: z.array(z.string()),
    editable: z.boolean(),
    refusal: z.string().nullable(),
    /** Every right in group order, with what it needs («Ч-2», «Ч-3»). */
    all_permissions: z.array(PermissionInfoSchema),
    /** The headings the matrix draws them under; absent on an older server. */
    permission_groups: z.array(PermissionGroupSchema).optional(),
    /** The person's own bundle step — the rank-5 rows read it. */
    rank: z.number().optional(),
    /**
     * The grants this person's card refuses whoever asks, with the server's
     * own sentence: a rank-5 key below rank 5, a programmer's key on anybody
     * else. The row is grey with the reason instead of answering 403.
     */
    blocked: z.record(z.string(), z.string()).optional(),
    viewer_permissions: z.array(z.string()),
});
export type WorkerRights = z.infer<typeof WorkerRightsSchema>;

/**
 * One line of the dossier's «Журнал» tab.
 *
 * Two tables behind one list, and `kind` is which: `journal` rows come from
 * the per-person journal written beside every plant-wide log line, `attendance`
 * rows from the attendance-change history and carry the day they are about.
 * The server merges and orders them; nothing here re-sorts.
 *
 * `action_type` is left as a plain string rather than an enum on purpose — the
 * database's vocabulary can grow a code before this file hears about it, and a
 * zod enum would turn that into a blank tab instead of one unlabelled row.
 * `details` is the finished Ukrainian sentence, composed at write time.
 */
export const WorkerJournalRowSchema = z.object({
    kind: z.enum(['journal', 'attendance']),
    action_type: z.string(),
    actor_name: z.string(),
    details: z.string(),
    /** Attendance rows only: the working day the correction was about. */
    work_date: z.string().optional(),
    created_at: z.string().nullable(),
});
export type WorkerJournalRow = z.infer<typeof WorkerJournalRowSchema>;

/**
 * One line of «Люди › Журнал» («Ж-14»): an act with a person, across people.
 *
 * `kind` stays a plain string for the reason the card's row above gives.
 * `worker_id` and `worker_name` are null for a card deleted since: the line
 * keeps its words, and nobody is left to link to.
 */
export const PeopleJournalRowSchema = z.object({
    id: z.number(),
    at: z.string(),
    kind: z.string(),
    actor: z.string(),
    worker_id: z.number().nullable(),
    worker_name: z.string().nullable(),
    worker_archived: z.boolean(),
    details: z.string(),
});
export type PeopleJournalRow = z.infer<typeof PeopleJournalRowSchema>;

/** One page of «Люди › Журнал»: the lines, the cursor of the next page, the period read. */
export const PeopleJournalPageSchema = z.object({
    data: z.array(PeopleJournalRowSchema),
    next: z.string().nullable(),
    from: z.string(),
    to: z.string(),
    /** The kinds this reader receives, in the server's order: the chips drawn. */
    kinds: z.array(z.string()),
});
export type PeopleJournalPage = z.infer<typeof PeopleJournalPageSchema>;

/** What «Люди › Журнал» asks for; an absent field is «не обмежувати». */
export interface PeopleJournalQuery {
    from: string;
    to: string;
    kind: string | null;
    actor: string;
}

/** What the worker card reads before it can offer the two fields for editing. */
export const WorkerContactsSchema = z.object({
    phone: z.string().nullable(),
    email: z.string().nullable(),
});
export type WorkerContacts = z.infer<typeof WorkerContactsSchema>;

/**
 * What the server says after it has stored a photograph.
 *
 * `bg_removed` false is not a failure — the upload succeeded and the picture
 * is on the card with whatever was behind the person still behind them (owner
 * decision, 25.08.2026). The screens say so quietly rather than as an error.
 */
export const PhotoCropSchema = z.object({
    x: z.number(),
    y: z.number(),
    size: z.number(),
});
export type PhotoCrop = z.infer<typeof PhotoCropSchema>;

export const WorkerPhotoResultSchema = z.object({
    version: z.number(),
    bg_removed: z.boolean(),
    /**
     * The square the server cut, in the source frame's own pixels. What the
     * editor opens on when «Змінити кадрування» is pressed — without it the
     * editor would reset to the middle of the picture and undo the automatic
     * centring the person is being asked to approve.
     */
    crop: PhotoCropSchema,
});
export type WorkerPhotoResult = z.infer<typeof WorkerPhotoResultSchema>;

export const PhotoRecropResultSchema = z.object({
    version: z.number(),
    crop: PhotoCropSchema,
});
export type PhotoRecropResult = z.infer<typeof PhotoRecropResultSchema>;

/**
 * One person's table PIN as the dossier sees it («З-5b»): whether there is one,
 * since when, and whether this reader may change it — the rank ladder, decided
 * by the server so the card never offers a button the PUT would refuse.
 */
export const WorkerStationPinSchema = z.object({
    is_set: z.boolean(),
    set_at: z.string().nullable(),
    editable: z.boolean(),
});
export type WorkerStationPin = z.infer<typeof WorkerStationPinSchema>;

/**
 * One person's badge as the dossier sees it («Т-1»): whether one is in force,
 * since when and from whom — never the code, which exists on paper and as a
 * hash — and whether this reader may print a new one or switch it off.
 * `printer` names the machine the sticker came out of, on an issue only.
 */
export const WorkerBadgeSchema = z.object({
    issued: z.boolean(),
    issued_at: z.string().nullable(),
    issued_by_name: z.string().nullable(),
    editable: z.boolean(),
    printer: z.string().optional(),
});
export type WorkerBadge = z.infer<typeof WorkerBadgeSchema>;

/**
 * Whom «Бейджі на A4…» may pick («Т-8»): not archived, within the reader's
 * rank ladder — the server's own answer, so the picker never offers a person
 * the print would refuse. `has_badge` is whether one is in force; never a code.
 */
export const BadgeSheetPersonSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    post: z.string(),
    post_label: z.string(),
    has_badge: z.boolean(),
});
export type BadgeSheetPerson = z.infer<typeof BadgeSheetPersonSchema>;

/**
 * An issued A4 sheet: the ONLY place the plain codes ever exist. Held in the
 * sheet view's own state and dropped when it closes — never a query key,
 * storage or the address.
 */
export const BadgeSheetSchema = z.object({
    sheet_no: z.number(),
    items: z.array(
        z.object({
            worker_id: z.number(),
            full_name: z.string(),
            post_label: z.string(),
            code: z.string(),
        }),
    ),
});
export type BadgeSheet = z.infer<typeof BadgeSheetSchema>;

export const adminApi = {
    getStaff: async (): Promise<StaffMember[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/admin/leaderboard');
        return validateList(StaffMemberSchema, res.data ?? [], 'admin/leaderboard');
    },

    /**
     * Saves the card. A post change RESETS the person's rights to the new
     * post's base (owner decision, 29.08.2026) — the caller confirms BEFORE
     * sending, and `rights_reset` reports what happened. A refusal of the
     * reset aborts the whole save with the card untouched. `employment` is the
     * office's block as the base now holds it, sent only to export_salary;
     * a block that does not read is dropped rather than drawn.
     */
    updateWorkerProfile: async (
        workerId: number,
        payload: WorkerProfileUpdate,
    ): Promise<{
        status: string;
        data?: { rights_reset: RightsReset | null; employment?: EmploymentBlock };
    }> => {
        const res = await api.put<{
            status: string;
            data?: { rights_reset: RightsReset | null; employment?: unknown };
        }>(`/api/v1/admin/worker/${workerId}/specialization`, payload);
        if (!res.data) return { status: res.status };
        const held = EmploymentBlockSchema.safeParse(res.data.employment);
        return {
            status: res.status,
            data: {
                rights_reset: res.data.rights_reset,
                ...(held.success && { employment: held.data }),
            },
        };
    },

    /**
     * «Скасувати останню зміну» (P-154 B2, act 3): the current «Оформлення»
     * run goes back to the one before; answers the card's block. A first kind
     * is a 409 in the server's words.
     */
    undoEmploymentChange: async (workerId: number): Promise<EmploymentBlock> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${workerId}/employment-kind/undo`,
        );
        return validate(EmploymentBlockSchema, res.data, 'admin/workers/employment-kind/undo');
    },

    /** Phone and mail for one person — deliberately not part of the roster. */
    getWorkerContacts: async (workerId: number): Promise<WorkerContacts> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/contacts`,
        );
        return validate(WorkerContactsSchema, res.data, 'admin/worker/contacts');
    },

    /**
     * Puts a photograph on somebody's card, replacing whatever was there.
     *
     * The `photo` field name is the route's, and the browser writes the
     * multipart header itself — see `api.upload`. The returned version is what
     * the caller stitches into the `<img>` URL so the new face appears without
     * waiting for a roster refetch.
     */
    uploadWorkerPhoto: async (workerId: number, file: File): Promise<WorkerPhotoResult> => {
        const res = await api.upload<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${workerId}/photo`,
            file,
            { field: 'photo' },
        );
        return validate(WorkerPhotoResultSchema, res.data, 'admin/worker/photo');
    },

    /**
     * Re-cuts a stored photograph at the window somebody dragged out.
     *
     * Coordinates are in the source frame's own pixels, not the editor's — the
     * editor draws the frame at whatever width fits on the screen, and sending
     * screen pixels would crop a different square on a phone than on a desktop.
     *
     * `version` is the photograph the window was drawn on («Ж-16d»): when
     * somebody has replaced or removed it since, the server answers 409 and
     * writes nothing.
     */
    recropWorkerPhoto: async (
        workerId: number,
        crop: PhotoCrop,
        version: number,
    ): Promise<PhotoRecropResult> => {
        const res = await api.patch<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${workerId}/photo/crop`,
            { ...crop, version },
        );
        return validate(PhotoRecropResultSchema, res.data, 'admin/worker/photo/crop');
    },

    /** Takes the photograph off a card; the initials come back in its place. */
    deleteWorkerPhoto: (workerId: number) =>
        api.delete<{ status: string }>(`/api/v1/admin/workers/${workerId}/photo`),

    /** The dossier's «Права» tab: base, deviations, effective, viewer limits. */
    getWorkerRights: async (workerId: number): Promise<WorkerRights> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/permissions`,
        );
        return validate(WorkerRightsSchema, res.data, 'admin/worker/permissions');
    },

    /**
     * The dossier's «Журнал» tab: what was done to this person, newest first.
     *
     * One request per person instead of the plant-wide log filtered by
     * surname in the browser. The two months the server keeps are the whole
     * answer — there is no paging, and an empty array is «нічого не робили»,
     * not a missing card.
     */
    getWorkerJournal: async (
        workerId: number,
        day: string | null = null,
    ): Promise<WorkerJournalRow[]> => {
        // «Р-27m»: with `day`, the lines written within that Kyiv day.
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/journal`,
            day ? { params: { day } } : undefined,
        );
        return validateList(WorkerJournalRowSchema, res.data ?? [], 'admin/worker/journal');
    },

    /**
     * «Люди › Журнал» («Ж-14»): the acts with people over a period, newest
     * first, 200 a page. `cursor` is the previous page's `next`. The server
     * decides which kinds this reader receives; a refusal arrives in its words.
     */
    getPeopleJournal: async (
        query: PeopleJournalQuery,
        cursor: string | null = null,
    ): Promise<PeopleJournalPage> => {
        const params: Record<string, string> = { date_from: query.from, date_to: query.to };
        if (query.kind) params.kind = query.kind;
        const actor = query.actor.trim();
        if (actor) params.actor = actor;
        if (cursor) params.cursor = cursor;
        const res = await api.get<unknown>('/api/v1/admin/people-journal', { params });
        return validate(PeopleJournalPageSchema, res, 'admin/people-journal');
    },

    /**
     * One checkbox of one person's rights («окремо від посади»).
     *
     * A single cell rather than the whole list: two open dossiers must not
     * silently undo each other, and the journal names the right that changed.
     * Taking a right away ends the person's sessions — `sessions_ended` says
     * how many; handing one out ends none. `changed: false` means the cell
     * was already in the asked-for state (a double click, or a second panel
     * got there first) and the arrays did not travel back.
     */
    setWorkerPermission: (workerId: number, permission: string, enabled: boolean) =>
        api.put<{
            status: string;
            data: {
                changed: boolean;
                sessions_ended: number;
                granted?: string[];
                revoked?: string[];
                effective?: string[];
                not_acting?: string[];
            };
        }>(`/api/v1/admin/worker/${workerId}/permissions`, { permission, enabled }),

    /**
     * «Повернути права посади» («К-N6»): every personal exception goes and the
     * person is put back on their CURRENT post's base — the wipe a post change
     * makes by default, without changing the post. `assign_roles` and the rank
     * ladder, as for a checkbox. `sessions_ended` is non-zero only when
     * something was taken away; giving back a revoked right ends nothing.
     */
    applyPostBaseRights: (workerId: number) =>
        api.post<{
            status: string;
            data: {
                changed: boolean;
                removed_overrides: number;
                sessions_ended: number;
            };
        }>(`/api/v1/admin/worker/${workerId}/rights/apply-post-base`),

    /**
     * Sets somebody else's password, having been shown their current one.
     *
     * The current password is what makes this a change and not a seizure: the
     * two of them are standing at the same screen. The person's session
     * survives it, for the same reason.
     */
    changeWorkerPassword: (workerId: number, currentPassword: string, newPassword: string) =>
        api.post<{ status: string }>(`/api/v1/admin/worker/${workerId}/change-password`, {
            current_password: currentPassword,
            new_password: newPassword,
        }),

    /**
     * The emergency door: takes the password away without knowing it.
     *
     * Rank 5 and up with «Права доступу»; the server checks it, not this
     * file. Every session of theirs dies. Since «СК-54» the same press opens
     * the hour and answers its six digits once: the card shows them to this
     * keeper, who reads them to the person.
     */
    resetWorkerPassword: (workerId: number) =>
        api.post<{ status: string; data: FirstPasswordHour }>(
            `/api/v1/admin/worker/${workerId}/reset-password`,
            {},
        ),

    /** Whether this person has a table PIN, and whether the reader may change it. */
    getWorkerStationPin: async (workerId: number): Promise<WorkerStationPin> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/station-pin`,
        );
        return validate(WorkerStationPinSchema, res.data, 'admin/worker/station-pin');
    },

    /** Set this person's table PIN, or clear it with `null`. Journalled without the digits. */
    setWorkerStationPin: async (
        workerId: number,
        pin: string | null,
    ): Promise<WorkerStationPin> => {
        const res = await api.put<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/station-pin`,
            { pin },
        );
        return validate(WorkerStationPinSchema, res.data, 'admin/worker/station-pin PUT');
    },

    /** Whether this person has a badge in force, and whether the reader may change it. */
    getWorkerBadge: async (workerId: number): Promise<WorkerBadge> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/badge`,
        );
        return validate(WorkerBadgeSchema, res.data, 'admin/worker/badge');
    },

    /**
     * Print a badge; one already in force stops working. Answers once the
     * sticker has left the printer — nothing is written if it did not.
     */
    issueWorkerBadge: async (workerId: number): Promise<WorkerBadge> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/badge`,
            {},
        );
        return validate(WorkerBadgeSchema, res.data, 'admin/worker/badge POST');
    },

    /** The people «Бейджі на A4…» may pick («Т-8»). */
    getBadgeSheetPeople: async (): Promise<BadgeSheetPerson[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/badges/sheet/people',
        );
        return validateList(BadgeSheetPersonSchema, res.data ?? [], 'admin/badges/sheet/people');
    },

    /**
     * A new badge for each person, for the office printer («Т-8»). Every
     * badge in force for them stops working at once; one id the server
     * refuses refuses the whole sheet.
     */
    issueBadgeSheet: async (workerIds: number[]): Promise<BadgeSheet> => {
        const res = await api.post<{ status: string; data: unknown }>(
            '/api/v1/admin/badges/sheet',
            { worker_ids: workerIds },
        );
        return validate(BadgeSheetSchema, res.data, 'admin/badges/sheet POST');
    },

    /** «Бейдж загублено»: the badge in force stops working, nothing is printed. */
    revokeWorkerBadge: async (workerId: number): Promise<WorkerBadge> => {
        const res = await api.delete<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/badge`,
        );
        return validate(WorkerBadgeSchema, res.data, 'admin/worker/badge DELETE');
    },

    /**
     * «Відкрити вікно для пароля» («СК-54», P-187.4): the hour and its code
     * for an account with no password and no live code, the same act as the
     * reset's second half. The keeper's (rank 5 and up with «Права доступу»),
     * for a partner and a plant account alike; `code` comes down once.
     */
    reopenFirstPassword: (workerId: number) =>
        api.post<{ status: string; data: FirstPasswordHour }>(
            `/api/v1/admin/worker/${workerId}/reopen-first-password`,
            {},
        ),

    /** The lost phone («СК-32»): the person binds a new chat themselves. */
    clearTelegram: (workerId: number) =>
        api.post<{ status: string }>(`/api/v1/admin/worker/${workerId}/clear-telegram`, {}),

    /**
     * Everyone in the archive, newest first. Their numbers are still reserved,
     * which is why the list has to exist: the refusal a director meets when
     * reusing a number names a person no roster shows.
     */
    getArchivedWorkers: async (): Promise<ArchivedWorker[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/workers/archived',
        );
        return validateList(ArchivedWorkerSchema, res.data ?? [], 'admin/workers/archived');
    },

    /**
     * Everyone whose trial period ended badly, newest first («К-N16b»).
     *
     * The same row shape as the archive and deliberately a different route:
     * these people are not in «Архів» and the word is never written about
     * them, so the two lists cannot be one request narrowed in the browser.
     */
    getFailedTrainees: async (): Promise<ArchivedWorker[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/workers/failed-trainees',
        );
        return validateList(ArchivedWorkerSchema, res.data ?? [], 'admin/workers/failed-trainees');
    },

    /**
     * One archived person's whole card, fetched when a row is opened.
     *
     * 404 for anybody who is not in the archive — the dossier is what reads a
     * person who still works here.
     */
    getArchivedCard: async (workerId: number): Promise<ArchivedCard> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/archived-card`,
        );
        return validate(ArchivedCardSchema, res.data, 'admin/worker/archived-card');
    },

    /**
     * Puts somebody back on the roster under the number that stayed theirs.
     *
     * One door for both endings: the stored reason decides which restore this
     * is, and the answer says which one happened («К-N16b»). A failed trainee
     * comes back ONTO the trial — `restored_to: 'internship'` — unless the
     * director has since made that post an ordinary one, which is the whole
     * reason `is_trial_post` travels: the screen must not promise a question
     * that will never be asked again.
     */
    restoreWorker: (workerId: number) =>
        api.post<{
            status: string;
            data: {
                full_name: string;
                unique_code: string;
                restored_to: 'internship' | 'staff';
                post_label: string;
                is_trial_post: boolean;
            };
        }>(`/api/v1/admin/worker/${workerId}/restore`, {}),

    exportDailyShift: (targetDate: string) =>
        api.download('/api/v1/admin/export/daily_shift', `Звіт_виробництва_${targetDate}.xlsx`, {
            params: { target_date: targetDate },
        }),
};

/**
 * Who material may be issued to — shared by the warehouse screen and the
 * director's warehouse tab.
 *
 * The server answers it per row («Л-2d», fix 7ii): whoever files shifts for
 * other people and does not hold the control panel in their bundle, which is
 * the foremen and the seniors. This used to be `FOREMAN_ROLES`, a set holding
 * the single literal `'sub_admin'` — blind to every post bundle, so a senior
 * on his post's own base was invisible to the warehouse, and the day the
 * plant's one foreman moves onto hers («Л-2c») the list would have emptied.
 *
 * A row from an older server carries no answer; it is left off rather than
 * guessed at, because the old guess is the thing being replaced.
 */
export const selectForemen = (staff: StaffMember[]): StaffMember[] =>
    staff.filter((w) => w.runs_a_brigade === true);
