import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';
import { PermissionGroupSchema, PermissionInfoSchema } from '@/api/permissions.schema';
import { canAssignRank, canRegisterRank } from '@/lib/roles';
import type { TraineeAnswer } from '@/lib/traineePick';
import type { TrialExtension } from '@/lib/trialProgress';

/**
 * Staff registration and label printing straight from a management dashboard.
 *
 * Both flows used to be reachable only through the wall tablet: registration
 * needed the new hire's own phone to scan a QR code inside a two-minute
 * window, and label printing needed the worker to be standing at the kiosk.
 */

export const SpecializationSchema = z.object({
    value: z.string(),
    label: z.string(),
    // No bundle label any more: since D1 the post's bundle IS the post, so a
    // line naming it would only repeat the post's own name.
    //
    // The two fields below describe that bundle, and they are here for one
    // question every «Посада» dropdown has to answer before the server does:
    // «may this reader hand this post out at all». Since «Ж-1b» the dictionary
    // holds «Директор» and «Керівник зміни», whose bundles stand at rank 6 and
    // rank 5, so the list a foreman is offered now contains two posts his save
    // would be refused for (services/admin_authority.role_grant_refusal).
    //
    // `default_role_code` is always `post_{id}` — a CI gate says so — which is
    // exactly why the rank has to travel with it: post bundles are filtered out
    // of GET /admin/roles server-side (role_service: `is_post_base.isnot(True)`),
    // so nothing on this side could look the code up. Both optional: an older
    // backend, or a payload that loses them, must leave the option enabled and
    // let the server keep being the authority, never grey out the whole list.
    default_role_code: z.string().optional(),
    default_role_rank: z.number().optional(),
    // `specializations.is_trainee`, read only to suggest «Стажер» for
    // «Оформлення» (owner, 11.09.2026; `employmentAfterPost` in lib/employment).
    // Optional for the same reason as the two above, and more so: as of
    // 11.09.2026 GET /admin/specializations does not send it yet, and until it
    // does the suggestion simply never fires — absent is «no suggestion».
    is_trainee: z.boolean().optional(),
    // «БХ-1»: the post's group, the heading of the grouped picker it is filed
    // under (`headings` below), and whether it is a post of «Інше» that only
    // the holder of «Призначає офісні посади» hands out. Optional for the
    // reason above: absent means an ungrouped list and nothing greyed.
    group_code: z.string().nullable().optional(),
    heading: z.string().optional(),
    office: z.boolean().optional(),
    // «Ж-13» (P-239): whether THIS reader may give the post
    // (`admin_authority.assignable_post`): a plain post to anybody who
    // registers, every post to the holder of «Призначає посади з правами».
    // Optional: absent leaves the row to the rules below, and the server
    // refuses regardless.
    assignable: z.boolean().optional(),
});
export type Specialization = z.infer<typeof SpecializationSchema>;

/** One heading of the grouped post picker, named by the server. */
export const PostHeadingSchema = z.object({ key: z.string(), label: z.string() });
export type PostHeading = z.infer<typeof PostHeadingSchema>;

const SpecializationsResponseSchema = z.object({
    status: z.string(),
    data: z.array(SpecializationSchema),
    // The reader's own step on the rank ladder, as the SERVER reads it off
    // their card. Sent by this route and not by GET /admin/roles alone,
    // because that one is behind `assign_roles` and every dropdown below opens
    // on `access_control_panel` or `register_workers` — see the route's own
    // comment in api/routers/admin.py. Optional for the reason the two fields
    // above are: an answer that is missing must leave the list alone.
    viewer_rank: z.number().optional(),
    // «БХ-1»: the picker's headings in their order, whether the reader holds
    // the office key, and the reason printed beside an office post when he
    // does not. All three optional: absent leaves the list as it was.
    headings: z.array(PostHeadingSchema).optional(),
    assigns_office: z.boolean().optional(),
    office_note: z.string().optional(),
    // «Ж-13»: the words beside the person's present post when the reader
    // cannot move them off it.
    present_post_note: z.string().optional(),
});

/**
 * «Довідник посад» as one reader sees it: the posts, and where that reader
 * stands relative to what the posts hand out.
 *
 * The rank is a property of the person asking, not of the dictionary, so it
 * would sit oddly on the rows — but it arrives with them and it is read with
 * them, and keeping the pair together is what lets `postOptions` below be the
 * single place that decides whether an option is pickable.
 */
export interface SpecializationDirectory {
    /** The assignable posts, already in the director's drag-order. */
    posts: Specialization[];
    /** Absent means «the server did not say», never «rank 0». */
    viewerRank?: number | undefined;
    /** The grouped picker's headings in order; absent or empty = no groups. */
    headings?: PostHeading[] | undefined;
    /** Whether the reader holds «Призначає посади з правами»; absent = not said. */
    assignsOffice?: boolean | undefined;
    /** Why an office post is greyed for a reader without the key. */
    officeNote?: string | undefined;
    /** «Ж-13»: said beside a present post the reader cannot move a person off. */
    presentPostNote?: string | undefined;
}

/**
 * Which act the dropdown is preparing — the two are judged by different rules.
 *
 * 'assign' is a post change on somebody who already exists: the dossier, the
 * worker card, the foreman's phone panel. The server puts it through
 * `role_grant_refusal`, which lets the top tier grant its own rank, so a
 * director may appoint another director.
 *
 * 'register' is minting a new card. `assert_registrable_bundle`
 * (services/admin_posts.py) refuses a bundle «рівний вашому або вищий» from
 * anybody at all, the top tier included — an account is not created above its
 * creator, it is promoted afterwards by somebody with the authority. So
 * «Директор» is unpickable on the registration form for everybody, and that is
 * the rule, not an oversight.
 */
export type PostGrant = 'assign' | 'register';

/** Said in the option itself, because a Select has nowhere else to say it. */
const OUT_OF_REACH = {
    assign: '(вище за ваші права)',
    register: '(права рівні вашим або вищі)',
} as const;

/**
 * The dictionary as `<Select options>`, with what this reader may not hand out
 * greyed and told why.
 *
 * One function for four screens on purpose. The ladder is the server's, and
 * every copy of it written on this side is a copy that can drift from the
 * server's answer — which is the failure this replaces: three of the four
 * dropdowns judged nothing at all, so HR at rank 4 was offered «Директор» on
 * the busiest people screen in the plant and answered 403 one click later.
 *
 * The empty «Без посади» row is NOT here. The dossier and the phone panel
 * prepend it, the registration form has it as the field's placeholder, and the
 * worker card must not offer it at all — that card writes the post
 * unconditionally, so an empty value CLEARS it. That is a decision about the
 * screen, not about the ladder.
 *
 * Either rank unknown means «say nothing and let the server answer». That is
 * not defensive noise: the payload is validated in report-only mode, so a
 * renamed field arrives as `undefined` rather than as an exception, and a
 * dropdown that greys everything out is far worse than one that greys nothing.
 *
 * «Ж-13» (P-239, rule 5): a reader WITHOUT the key does not see the posts she
 * cannot give at all (`assignable: false`) -- except `current`, the person's
 * present post, kept as a disabled row «{посада} ({presentPostNote})» so the
 * field still shows what the person holds. A reader WITH the key keeps the
 * greyed rows and their reasons below.
 */
export function postOptions(
    directory: SpecializationDirectory | undefined,
    grant: PostGrant,
    current?: string | null,
): { value: string; label: string; disabled?: boolean; group?: string }[] {
    const viewerRank = directory?.viewerRank;
    const withoutKey = directory?.assignsOffice === false;
    const shown = (directory?.posts ?? []).filter(
        (post) => !(withoutKey && post.assignable === false && post.value !== current),
    );
    const options = shown.map((post) => {
        const baseRank = post.default_role_rank;
        if (withoutKey && post.assignable === false) {
            const note = directory?.presentPostNote;
            return {
                value: post.value,
                label: note ? `${post.label} (${note})` : post.label,
                disabled: true,
            };
        }
        // «БХ-1»: an office post is the key's, whoever registers or assigns
        // everything else. Without the key it is greyed with the server's
        // reason; with it the ladder is lifted up to the reader's own rank, as
        // `admin_authority.office_reach` lifts it.
        if (post.office === true && directory?.assignsOffice === false) {
            const note = directory.officeNote;
            return {
                value: post.value,
                label: note ? `${post.label} (${note})` : post.label,
                disabled: true,
            };
        }
        const keyReach =
            post.office === true &&
            directory?.assignsOffice === true &&
            viewerRank !== undefined &&
            baseRank !== undefined &&
            baseRank <= viewerRank;
        const reachable =
            keyReach ||
            viewerRank === undefined ||
            baseRank === undefined ||
            (grant === 'register'
                ? canRegisterRank(viewerRank, baseRank)
                : canAssignRank(viewerRank, baseRank));
        return reachable
            ? { value: post.value, label: post.label }
            : { value: post.value, label: `${post.label} ${OUT_OF_REACH[grant]}`, disabled: true };
    });
    return groupedByHeading(directory, shown, options);
}

/**
 * «БХ-1»: the options filed under the server's headings, in the headings'
 * order and the drag-order inside each. A post whose heading the list does not
 * name goes under the last heading («Без групи»), never out of sight. With no
 * headings the list is returned as it came.
 */
function groupedByHeading<T extends { value: string }>(
    directory: SpecializationDirectory | undefined,
    posts: Specialization[],
    options: T[],
): (T & { group?: string })[] {
    const headings = directory?.headings ?? [];
    if (headings.length === 0) return options;
    const last = headings.length - 1;
    const place = new Map(headings.map((heading, index) => [heading.key, index]));
    return options
        .map((option, index) => {
            const at = place.get(posts[index]?.heading ?? '') ?? last;
            return { option, index, at };
        })
        .sort((a, b) => a.at - b.at || a.index - b.index)
        .map(({ option, at }) => ({ ...option, group: headings[at]?.label ?? '' }));
}

/** A dictionary row as the director sees it — retired entries included. */
export const ManagedSpecializationSchema = z.object({
    id: z.number(),
    value: z.string(),
    label: z.string(),
    is_retired: z.boolean(),
    // «Щ»: the rate of the list the post is paid at — its id, name and amount
    // today. The link is live: moving a post reprices its unpaid days.
    pay_rate_id: z.number(),
    pay_rate_label: z.string().nullable(),
    pay_rate_amount: z.number().nullable(),
    // The director's drag-order; the server returns rows already sorted by it.
    display_order: z.number().optional(),
    // How many people currently hold the post — for the info modal.
    holders: z.number().optional(),
    // No default_role_code since D1: the post owns its bundle outright, and
    // «Права посади» edits it through its own endpoint below.
    // «Р-20»: the post's group — one of four trades or management — and
    // whether an internship ends on this post when only its group is picked.
    // Optional so yesterday's server still parses.
    group_code: z.string().nullable().optional(),
    is_group_default: z.boolean().optional(),
    // «Р-16»: whether THIS viewer may change the row — the rank ladder,
    // answered by the server. Absent from yesterday's server: then true, the
    // rule before the ladder.
    may_edit: z.boolean().optional(),
    // «Э-1»: «Днів стажування» — drawn and edited on a trainee post only.
    // Optional so yesterday's server still parses.
    is_trainee: z.boolean().optional(),
    trainee_days: z.number().optional(),
});
export type ManagedSpecialization = z.infer<typeof ManagedSpecializationSchema>;

/** What priced a day, or a person's rate now («Щ»). */
const RateViewSchema = z.object({
    amount: z.number(),
    label: z.string(),
    source: z.string(),
});

const PersonalEntrySchema = z.object({
    amount: z.number().nullable(),
    valid_from: z.string(),
    note: z.string().nullable(),
    set_by_name: z.string().nullable(),
    set_at: z.string().nullable(),
});

/**
 * The «Ставка» block of a person's «Оплати» tab («Щ»): the rate now, the
 * post's, the personal one in force (if any), the next entry and the whole
 * history, newest first. A history entry with `amount: null` is «за посадою».
 */
export const WorkerPayRateSchema = z.object({
    worker_id: z.number(),
    now: RateViewSchema,
    post: RateViewSchema,
    personal: PersonalEntrySchema.nullable(),
    next: z.object({ amount: z.number().nullable(), valid_from: z.string() }).nullable(),
    history: z.array(PersonalEntrySchema.extend({ id: z.number() })),
});
export type WorkerPayRate = z.infer<typeof WorkerPayRateSchema>;

/** One live rate as the posts' Select offers it («Висока — 180 ₴/год»). */
export const PostRateOptionSchema = z.object({
    id: z.number(),
    label: z.string(),
    amount: z.number().nullable(),
    is_default: z.boolean(),
});
export type PostRateOption = z.infer<typeof PostRateOptionSchema>;
/** One post group, as the server names it («Р-20»). */
export const PostGroupSchema = z.object({ code: z.string(), label: z.string() });
export type PostGroup = z.infer<typeof PostGroupSchema>;

const ManagedSpecializationsResponseSchema = z.object({
    status: z.string(),
    data: z.array(ManagedSpecializationSchema),
    // The group names in the order the card offers them — sent by the server
    // rather than copied here, so the two cannot drift.
    groups: z.array(PostGroupSchema).optional(),
    // «Р-16»: rank 5 and above retire a post and answer the requests.
    may_retire: z.boolean().optional(),
    // «Щ»: the live rates the post's Select offers, with their amount today.
    pay_rates: z.array(PostRateOptionSchema),
});

/** The dictionary together with the group names it is filed under. */
export interface PostDictionary {
    rows: ManagedSpecialization[];
    groups: PostGroup[];
    /** Whether this viewer retires posts directly; false — they ask. */
    mayRetire: boolean;
    /** «Щ»: the live rates a post may be put on. */
    payRates: PostRateOption[];
}

/** «Запросити видалення» («Р-16»): one ask about one post, and its answer. */
export const PostDeletionRequestSchema = z.object({
    id: z.number(),
    spec_code: z.string(),
    spec_label: z.string(),
    requested_by_name: z.string(),
    reason: z.string(),
    status: z.enum(['open', 'accepted', 'declined']),
    created_at: z.string().nullable(),
    decided_by_name: z.string().nullable(),
    decided_at: z.string().nullable(),
    decision_note: z.string().nullable(),
});
export type PostDeletionRequest = z.infer<typeof PostDeletionRequestSchema>;

const PostRequestsResponseSchema = z.object({
    status: z.string(),
    data: z.object({
        open: z.array(PostDeletionRequestSchema),
        decided: z.array(PostDeletionRequestSchema),
    }),
});
export type PostRequests = z.infer<typeof PostRequestsResponseSchema>['data'];

/**
 * Where a new post's rights come from («Права як у», «Р-20»): another post by
 * its code, or a person by id — never both. Neither: a clone of «Працівник».
 */
export interface CreatePostOptions {
    groupCode?: string | null;
    rightsFromPost?: string;
    rightsFromWorker?: number;
    /** «Щ»: the rate the post is born on; absent — the plant's default. */
    payRateId?: number;
}

async function fetchPostDictionary(): Promise<PostDictionary> {
    const data = await api.get<unknown>('/api/v1/admin/specializations/manage');
    const res = validate(
        ManagedSpecializationsResponseSchema,
        data,
        'admin/specializations/manage',
    );
    return {
        rows: res.data || [],
        groups: res.groups ?? [],
        // Yesterday's server did not say: its rule was that everybody who saw
        // the dictionary retired from it.
        mayRetire: res.may_retire ?? true,
        payRates: res.pay_rates,
    };
}

// «Ч-2»: one description of a right for every matrix, the card's included.
export { PermissionInfoSchema, type PermissionInfo } from '@/api/permissions.schema';

/**
 * A «набір прав» — one row of `roles` with everything the panel needs to edit
 * it. Since batch 10 these are data, not a dictionary in the backend code, so
 * the label and the rank come from the server and nothing here mirrors them.
 */
export const SystemRoleSchema = z.object({
    role: z.string(),
    /** The Ukrainian name the director typed. Empty is impossible server-side. */
    label: z.string(),
    rank: z.number(),
    /**
     * Where the role sits in the list, ascending. Sent by the server and not
     * derived here: «Директор» and «Програміст» share rank 6, and sorting by
     * rank left that tie to the order the backend dictionary happened to be
     * written in. Required, not optional: a default here would hide the day the
     * server stops sending it — and since «Ж-1b» this column is what the panel
     * reads the plant's org chart off, top to bottom.
     */
    display_order: z.number(),
    /** Shipped with the code: its code is compared to a string literal somewhere. */
    is_builtin: z.boolean(),
    is_management: z.boolean(),
    /** Signs in with a password + Telegram instead of scanning the tablet's QR. */
    long_session: z.boolean(),
    /** «Директор» — the break-glass account; it can be edited, never deleted. */
    is_protected: z.boolean(),
    /**
     * A post's own bundle, named after the post and edited only from its row
     * in «Довідник посад» («Л-2d», fix 2).
     *
     * These rows arrive only when the panel asks for them
     * (`include_posts=true`, MANAGE_SYSTEM), and the list draws them as a
     * separate read-only group: most of the plant wears one, so the list in
     * «Системні ролі» without them is a map missing the roads people drive on.
     * Defaulted rather than required — an older server sends no such field and
     * every row is then a system bundle, which is exactly what it used to be.
     */
    is_post_base: z.boolean().default(false),
    /**
     * The control-panel sections this bundle is narrowed to, or null for
     * «every one its rights open» («Р-16»). Defaulted for an older server,
     * which narrowed nothing.
     */
    control_panel_sections: z.array(z.string()).nullable().optional(),
    /**
     * Rights this bundle may not be stripped of, sent rather than hardcoded
     * so the panel and `role_service.PROTECTED_PERMISSIONS` cannot drift.
     * Empty for every bundle but «Директор».
     */
    locked_permissions: z.array(z.string()).default([]),
    /** How many people wear it, and how many posts hand it out. Both block deletion. */
    holders: z.number(),
    posts: z.number(),
    permissions: z.array(PermissionInfoSchema),
    /** An outside partner's bundle («ЗВ-4»): the only kind the external-only rights stand on. */
    is_external: z.boolean().optional(),
});
export type SystemRole = z.infer<typeof SystemRoleSchema>;

const SystemRolesResponseSchema = z.object({
    status: z.string(),
    data: z.array(SystemRoleSchema),
    /** Every right that exists — the columns of the matrix, in the code's order. */
    all_permissions: z.array(PermissionInfoSchema),
    /** The headings the matrix draws the rights under («Ч-2»); absent on an older server. */
    permission_groups: z.array(PermissionGroupSchema).optional(),
    /** The viewer's own step on the ladder: they may only edit bundles below it. */
    viewer_rank: z.number(),
    /** And only hand out rights they hold themselves. */
    viewer_permissions: z.array(z.string()),
    full_authority_rank: z.number(),
});
export type SystemRolesPayload = z.infer<typeof SystemRolesResponseSchema>;

/** A new «набір прав», as the create form sends it. */
export interface SystemRoleCreatePayload {
    code: string;
    label: string;
    rank: number;
    permissions: string[];
    is_management: boolean;
    long_session: boolean;
}

/** A partial edit: an omitted field is left exactly as it was. */
export interface SystemRoleUpdatePayload {
    label?: string;
    rank?: number;
    permissions?: string[];
    is_management?: boolean;
    long_session?: boolean;
    /** Omitted — left alone; null — every section the rights open («Р-16»). */
    control_panel_sections?: string[] | null;
}

/**
 * «Права посади»: one post's own bundle, plus the viewer's limits.
 *
 * The same matrix «Системні ролі» edits, addressed by the post: since D1
 * every post owns a hidden bundle, and this is the one screen that raises it.
 */
export const PostRightsSchema = z.object({
    spec_id: z.number(),
    spec_code: z.string(),
    role_code: z.string(),
    rank: z.number(),
    is_management: z.boolean(),
    long_session: z.boolean(),
    /** How many people wear the bundle right now — narrowing it logs them out. */
    holders: z.number(),
    /** The panel sections the post's bundle opens, or null for all («Р-16»). */
    control_panel_sections: z.array(z.string()).nullable().optional(),
    permissions: z.array(z.string()),
    all_permissions: z.array(PermissionInfoSchema),
    permission_groups: z.array(PermissionGroupSchema).optional(),
    viewer_permissions: z.array(z.string()),
    /** The post's bundle is an outside partner's («ЗВ-4»). */
    is_external: z.boolean().optional(),
    /**
     * Whether this viewer may SAVE the matrix below («Л-2d», fix 1).
     *
     * Reading a post's rights is `MANAGE_POSTS` and writing them is still
     * `MANAGE_SYSTEM`, so the screen has a reader who is not a writer — the HR
     * manager. `refusal` is the server's sentence to print instead of the save
     * button. Defaulted to editable: an older server answers this route only to
     * a writer, so the absence of the field means the reader is one.
     */
    editable: z.boolean().default(true),
    refusal: z.string().nullable().default(null),
    /**
     * Rule 10 («Ж-14», P-239): who may give this post, as the doors decide it.
     * `plain` is the server's plain-post test (`is_plain_post`), the one the
     * HR officer's post door asks; `text` is the line printed under it.
     */
    appointed_by: z.object({ plain: z.boolean(), text: z.string() }).optional(),
    /** People on this post now, archived cards left out. */
    on_post: z.number().default(0),
    /** The plain worker's rights: a post whose bundle stays inside them stays plain. */
    plain_rights: z.array(z.string()).default([]),
});
export type PostRights = z.infer<typeof PostRightsSchema>;

/** A partial edit of a post's bundle. No label or code — the post IS the name. */
export interface PostRightsUpdatePayload {
    rank?: number;
    permissions?: string[];
    is_management?: boolean;
    long_session?: boolean;
    /** Omitted — left alone; null — every section the rights open («Р-16»). */
    control_panel_sections?: string[] | null;
}

export const CreatedWorkerSchema = z.object({
    id: z.number(),
    unique_code: z.string(),
    full_name: z.string(),
    specialization: z.string().nullable(),
});
export type CreatedWorker = z.infer<typeof CreatedWorkerSchema>;

const CreateWorkerResponseSchema = z.object({
    status: z.string(),
    worker: CreatedWorkerSchema,
});

/**
 * The six things «До заповнення» checks for, as the server names them.
 *
 * ASCII tags rather than the Ukrainian sentences, so a wording fix is not a
 * behaviour change (`services/admin_incomplete.py` holds the same list). The
 * last two arrive only for a viewer holding export_salary — a foreman sees a
 * shorter list rather than a list with holes in it.
 */
export const INCOMPLETE_FIELD_LABELS: Record<string, string> = {
    photo: 'фото',
    full_name: 'ПІБ повністю',
    phone: 'телефон',
    unique_code: 'табельний номер',
    employment_kind: 'оформлення',
    // «Ж-11» (P-233 D3): a kind without its date.
    employment_kind_since: 'дата оформлення',
    employed_since: 'перший робочий день',
};

export const IncompleteWorkerSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    unique_code: z.string(),
    specialization: z.string(),
    /** At least one, always: a complete card is simply not in the list. */
    missing: z.array(z.string()),
    photo_version: z.number().nullable().optional(),
});
export type IncompleteWorker = z.infer<typeof IncompleteWorkerSchema>;

const IncompleteWorkersResponseSchema = z.object({
    status: z.string(),
    data: z.array(IncompleteWorkerSchema),
});

/**
 * Somebody the office still carries as «стажер» after the trial days are worked.
 *
 * The second worklist beside «До заповнення», and computed the same way: the
 * server counts the qualifying days every time it is asked, so the row leaves
 * the list the moment HR re-files the person. `days` is what the reminder
 * says out loud — five is «щойно», twelve is a week of paying the wrong rate.
 */
export const TraineeEmploymentSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    unique_code: z.string(),
    specialization: z.string(),
    days: z.number(),
    photo_version: z.number().nullable().optional(),
});
export type TraineeEmployment = z.infer<typeof TraineeEmploymentSchema>;

const TraineeEmploymentResponseSchema = z.object({
    status: z.string(),
    data: z.array(TraineeEmploymentSchema),
});

/**
 * A trial period that has ended and is waiting for somebody to say what next.
 *
 * The third worklist, and the only one of the three that is answered here
 * rather than by opening somebody's card: the trainee POSTS, as opposed to the
 * paper «стажер» above. The nightly pass counts five qualifying days and opens
 * a row per person; since 03.09.2026 it never answers any of them itself
 * («день 6 всегда спрашивает», the owner), so every row is a question.
 *
 * `choices` is what the server is prepared to accept, recomputed against the
 * live dictionary each time it is asked: a post since retired is not in it, and
 * neither is one that hands out authority. The screen offers exactly this list
 * and nothing it composes itself.
 *
 * The tablets read the identical payload through `foremanApi` — the two routes
 * call one service, and `TestTheOfficeDoor` in the backend suite pins that the
 * two answers are equal. Written out here rather than imported from
 * `foreman.api.ts` so that mocking one door in a test cannot empty the other.
 */
export const TraineePromotionSchema = z.object({
    id: z.number(),
    // Null once the person's card has been deleted: the row survives as
    // history with the name it was opened under.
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

export interface WorkerCreatePayload {
    full_name: string;
    /** Empty means «без посади» — a legal state, not a missing field. */
    specialization?: string | null;
    phone?: string | null;
    email?: string | null;
    /** Manual «табельний номер»; empty means "assign the next free number". */
    unique_code?: string | null;
    /**
     * First day on the floor, ISO. Empty means «вже працює» — the shape every
     * registration had before the field existed, and still the usual one.
     */
    starts_on?: string | null;
    /**
     * «Офіційно» / «неофіційно» / «стажер». Asked for at registration and not
     * required: a foreman adding somebody to today's crew does not know how
     * the office will employ them, and refusing the form over it would put the
     * answer in the hands of the person least likely to have it. The blank
     * shows up in «До заповнення» the same evening.
     */
    employment_kind?: 'official' | 'unofficial' | 'trainee' | null;
    /**
     * «Ж-11» (P-233 D4): since when that kind counts, ISO, not later than
     * today. Absent: the server's own rule, `starts_on` or today.
     */
    employment_kind_since?: string | null;
    /**
     * «Це інша людина» — sent only once the form has shown the similar cards
     * and the tick under them is set («ДЛ-1a»). It lifts the name check
     * alone: the payroll number, the phone and the email stay unique.
     */
    allow_duplicate_name?: boolean;
}

/**
 * One card a typed name resembles («ДЛ-1a», P-159 D2): what the warning under
 * the name field draws of it. `kind` is the matcher's answer — `same` for the
 * same words in any order, `likely` for the plant's «two words against three».
 * A hidden card never arrives here; `SimilarPeople.any` still says it exists.
 */
export const SimilarPersonSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    unique_code: z.string(),
    post_label: z.string().nullable(),
    archived: z.boolean(),
    archive_reason: z.string().nullable(),
    kind: z.enum(['same', 'likely']),
    registered_by: z.string().nullable(),
    registered_at: z.string().nullable(),
});
export type SimilarPerson = z.infer<typeof SimilarPersonSchema>;

export const SimilarPeopleSchema = z.object({
    any: z.boolean(),
    detail: z.string().nullable(),
    matches: z.array(SimilarPersonSchema),
});
export type SimilarPeople = z.infer<typeof SimilarPeopleSchema>;

/**
 * The cards a 409 `duplicate_name` names, read off the refusal's body.
 *
 * An empty list for a refusal from a server before «ДЛ-1a» (no `matches`), or
 * for one where every similar card is hidden — the form then draws the
 * sentence alone. Null when the error is not that refusal at all.
 */
export function similarFromRefusal(data: unknown): SimilarPerson[] | null {
    const body = (data ?? {}) as { code?: unknown; matches?: unknown };
    if (body.code !== 'duplicate_name') return null;
    const parsed = z.array(SimilarPersonSchema).safeParse(body.matches ?? []);
    return parsed.success ? parsed.data : [];
}

/**
 * «ДЛ-1c» (P-159 amendment 2, S1): one card of a possible pair, with what it
 * holds — the marks and the output rows decide which card is offered to stay.
 */
export const DuplicateCardSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    number: z.string(),
    post_label: z.string().nullable(),
    archived: z.boolean(),
    archive_reason: z.string().nullable(),
    registered_by: z.string().nullable(),
    registered_at: z.string().nullable(),
    marks: z.number(),
    output: z.number(),
});
export type DuplicateCard = z.infer<typeof DuplicateCardSchema>;

/**
 * An open pair, or an archived «Дубль реєстрації» with no live match (one
 * card, `kind` null). `cards[0]` is the one offered to stay.
 */
export const DuplicatePairSchema = z.object({
    key: z.string(),
    kind: z.enum(['same', 'likely']).nullable(),
    verdict: z.string().nullable(),
    suggested_kept_id: z.number().nullable(),
    cards: z.array(DuplicateCardSchema).min(1),
});
export type DuplicatePair = z.infer<typeof DuplicatePairSchema>;

export const DistinctPairSchema = z.object({
    a: z.number(),
    b: z.number(),
    cards: z.array(
        z.object({
            id: z.number(),
            full_name: z.string(),
            number: z.string(),
            archived: z.boolean(),
        }),
    ),
    marked_by: z.string().nullable(),
    marked_at: z.string().nullable(),
});
export type DistinctPair = z.infer<typeof DistinctPairSchema>;

export const DuplicatesSchema = z.object({
    open: z.array(DuplicatePairSchema),
    distinct: z.array(DistinctPairSchema),
});
export type Duplicates = z.infer<typeof DuplicatesSchema>;

/**
 * One person of «Люди» whose card the reader opens for the photograph alone
 * («Ж-16b», `edit_any_photo`): four fields, and the server's test holds them.
 */
export const PhotoOnlyPersonSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    post_label: z.string().nullable(),
    /** The photograph's version for `workerPhotoUrl`; null when there is none. */
    photo_version: z.number().nullable(),
});
export type PhotoOnlyPerson = z.infer<typeof PhotoOnlyPersonSchema>;

/** A card that is gone (P-159 D8): merged into `kept`, or removed empty. */
export const WorkerRemovalSchema = z.object({
    id: z.number(),
    kind: z.enum(['merged', 'empty']),
    removed_at: z.string().nullable(),
    removed_by: z.string().nullable(),
    full_name: z.string(),
    number: z.string().nullable(),
    kept: z.object({ id: z.number(), full_name: z.string(), number: z.string() }).nullable(),
    phone: z.string().nullable(),
    email: z.string().nullable(),
});
export type WorkerRemoval = z.infer<typeof WorkerRemovalSchema>;

/** E4: how a card signs in — booleans and counts, never a secret. */
export const SignInStateSchema = z.object({
    password: z.boolean(),
    telegram: z.boolean(),
    trusted_phones: z.number(),
    last_seen: z.string().nullable(),
});
export type SignInState = z.infer<typeof SignInStateSchema>;

const MergeCardSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    unique_code: z.string().nullable(),
    specialization: z.string().nullable(),
    archived: z.boolean(),
    archive_reason: z.string().nullable(),
    sign_in: SignInStateSchema,
});
export type MergeCard = z.infer<typeof MergeCardSchema>;

/** `GET /admin/workers/{id}/merge-preview?into=` — P-159 D7 with amendment 2's rows. */
export const MergePreviewSchema = z.object({
    removed: MergeCardSchema,
    kept: MergeCardSchema,
    gains: z.array(z.string()),
    gain_lines: z.array(z.string()),
    sign_in_note: z.string(),
    sign_in_warning: z.string().nullable(),
    tables: z.array(
        z.object({
            key: z.string(),
            kind: z.string(),
            label: z.string(),
            moved: z.number(),
            voided: z.number(),
            aside: z.number(),
            dropped: z.number(),
        }),
    ),
    blockers: z.array(z.string()),
    warnings: z.array(z.string()),
    kept_archived: z.boolean(),
    digest: z.string(),
});
export type MergePreview = z.infer<typeof MergePreviewSchema>;

/** `GET /admin/workers/{id}/remove-empty-preview` — S3's dry run. */
export const EmptyPreviewSchema = z.object({
    id: z.number(),
    number: z.string(),
    full_name: z.string(),
    archived: z.boolean(),
    empty: z.boolean(),
    holds: z.array(z.object({ label: z.string(), count: z.number() })),
    absences: z.number(),
    says: z.string(),
    refusal: z.string().nullable(),
});
export type EmptyPreview = z.infer<typeof EmptyPreviewSchema>;

export type PrintRole = 'welder' | 'solderer';

/**
 * One battery card, as the print forms need it.
 *
 * `position` travels with each line because a run may leave one off — printing
 * a batch without «Елементи» is a decision about that batch, and the form sends
 * back the positions it kept rather than an edited copy of the card.
 */
export const PrintableBatteryLineSchema = z.object({
    position: z.number(),
    label: z.string(),
    value: z.string(),
});

/**
 * The two battery stickers a card can print first («Р-19», owner 20.09.2026):
 * the small 65 × 20 and the big 58 × 40. They are the two `label_kinds` rows of
 * the same names, and `ck_battery_configs_preferred_label_kind` holds the
 * column to exactly these.
 */
export const BatteryLabelKindSchema = z.enum(['battery_small', 'battery_spec']);
export type BatteryLabelKind = z.infer<typeof BatteryLabelKindSchema>;

export const PrintableBatterySchema = z.object({
    id: z.number(),
    name: z.string(),
    weight: z.string().nullable(),
    units_per_box: z.number().nullable(),
    // Which sticker the «Батареї» tab offers first; null = the card does not
    // say, and the tab asks. Optional so a list cached before «Р-19» still
    // parses: an absent key reads exactly like null.
    preferred_label_kind: BatteryLabelKindSchema.nullable().optional(),
    // The card's cell and its maker, so the tab files the dropdown under makers
    // the way «Моделі» does («Р-3»). null = a card named by hand, with no cell;
    // a cell nobody has named a maker for arrives as «Виробник не вказано».
    cell_code: z.string().nullable().optional(),
    manufacturer: z.string().nullable().optional(),
    label_lines: z.array(PrintableBatteryLineSchema),
    // «НЛ-3a»: per sticker, the server's sentence when the name may not fit
    // that printer's roll on «Шрифт принтера»; null fits or is drawn.
    // Optional: an older server leaves it out and nothing is said.
    fit_warnings: z
        .object({
            battery_spec: z.string().nullable(),
            battery_small: z.string().nullable(),
            box: z.string().nullable(),
        })
        .partial()
        .optional(),
});
export type PrintableBattery = z.infer<typeof PrintableBatterySchema>;

/** «НЛ-3b»: printer code → the cards whose name the estimate or the engine says may not fit. */
export const PrintersNameFitSchema = z.record(
    z.string(),
    z.array(z.object({ id: z.number().int(), name: z.string() })),
);
/**
 * «НЛ-4» (P-182 F2): per printer, what the line under its card may offer —
 * `draw` (its name kinds print by the font: «Друкувати малюнком»), `layout`
 * (a saved «П-9» layout holds them on the font: said, nothing offered). A
 * printer missing from the map offers nothing.
 */
export const PrintersNameCureSchema = z.record(z.string(), z.enum(['draw', 'layout']));
export type PrintersNameCure = z.infer<typeof PrintersNameCureSchema>;
export interface PrintersNameFit {
    names: z.infer<typeof PrintersNameFitSchema>;
    cure: PrintersNameCure;
}

/** «ДР-7»: the plant's first offer for a run by order, 1..200. */
export const LabelRunDefaultSchema = z.object({ quantity: z.number().int() });
export type LabelRunDefault = z.infer<typeof LabelRunDefaultSchema>;

/**
 * One Godex on the shop floor, as «Принтери та формати» edits it.
 *
 * Geometry is the owner's business: a roll is bought, measured in GoLabel2 and
 * typed in here, and every label kind on that machine is built from these
 * numbers. `is_builtin` marks a card that also ships inside the image as a
 * fallback — it can be switched off, never deleted, because deleting the row
 * would not remove the printer, only make it uneditable.
 */
/**
 * Where this machine's bytes would actually go, asked right now.
 *
 * The panel used to say «Готово» whatever happened, because a card holding
 * `MOCK` prints an emulation and a card naming a path with no udev rule behind
 * it fails inside a queue worker. Both look identical from a print form, and on
 * 20.08.2026 that cost a day of «печать не работает нигде».
 */
/**
 * What would happen if somebody pressed print now.
 *
 * The first four are the server's own machines, read off `/sys` («Г6»). The
 * three `agent_*` states are a station printer («М-1»): this server cannot see
 * that device at all, so the state is what the table's PC last reported — never
 * enrolled, not on the network, or on the network and blind to the printer.
 * Each names a different errand, which is why they are three states and not
 * one «offline».
 */
export const PrinterProbeSchema = z.object({
    state: z.enum([
        'serial',
        'fallback',
        'missing',
        'mock',
        'agent_pending',
        'agent_offline',
        'agent_no_device',
        // «С-2»: the table's PC is configured to emulate. A run is refused
        // with a sentence unless this is a bench.
        'agent_mock',
        // «Т-3»: a printer on the network. `network` answered the poller's
        // last sweep; `unreachable` was silent for three in a row. `device`
        // is `address:9100`.
        'network',
        'unreachable',
    ]),
    device: z.string(),
});
export type PrinterProbe = z.infer<typeof PrinterProbeSchema>;

/**
 * The two ways «Тестовий друк» can draw the unit QR instead of the
 * text/bitmap pair («З-0»): the printer's own QR command, or a bitmap.
 * Mirrors `UNIT_QR_MODES` in `label_render.py`; the route types the parameter.
 */
export type UnitQrMode = 'native' | 'bitmap';

/**
 * Everything «Тестовий друк» can print: the plain pair (undefined), the unit QR
 * in one mode, or the «лінійка шрифтів» («Ж-1f») — one label of the faces B, C
 * and D, photographed to measure the narrower two — or «picture» («НЛ-1a»):
 * one sticker drawn by the server, as «Вид наклейок: Малюнок» would print it.
 */
export type TestPrintMode = UnitQrMode | 'ruler' | 'picture';

/**
 * «Вид наклейок» («НЛ-1a»): `text` — the printer's own font, what the plant has
 * always printed; `picture` — the server draws the sticker and sends a picture.
 */
export type PrintMode = 'text' | 'picture';

/** A label preview, and whether the picture is the sticker itself («НЛ-1a»). */
export interface LabelPreviewImage {
    blob: Blob;
    /** False when the picture imitates the printer's own font: it is approximate. */
    exact: boolean;
}

export const PrinterCardSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    usb_serial: z.string(),
    device_fallback: z.string(),
    width_mm: z.number(),
    height_mm: z.number(),
    gap_mm: z.number(),
    darkness: z.number(),
    speed: z.number(),
    is_active: z.boolean(),
    /** Whether this machine reads a set bit in a bitmap as white rather than black. */
    graphic_invert: z.boolean(),
    /** «Вид наклейок» («НЛ-1a»). Defaulted for an answer from a server before it. */
    print_mode: z.enum(['text', 'picture']).default('text'),
    /**
     * `usb` — on this server. `agent` — on a table's own PC, through its agent.
     * `tcp` — on the network, written to by this server on port 9100 («Т-3»).
     */
    transport: z.enum(['usb', 'agent', 'tcp']),
    /** A network printer's IPv4 address; null on every other card. */
    address: z.string().nullable().optional(),
    is_builtin: z.boolean(),
    /** What prints on it today — named, because these are what must move first. */
    label_kinds: z.array(z.string()),
    /** Only the listing route probes; the edit routes answer with the saved row. */
    probe: PrinterProbeSchema.optional(),
});
export type PrinterCard = z.infer<typeof PrinterCardSchema>;

/**
 * Whether the wall tablets have a password at all — never the password or
 * its hash. `updated_at` also moves on an emergency reset, which is exactly
 * the event «коли востаннє мінявся» should count.
 */
/** «Початок зміни» and the message about the table («ТГ-1»). `notice_at` is the server's sum. */
export const ShiftScheduleSchema = z.object({
    shift_start: z.string(),
    seat_notice_minutes: z.number().int(),
    notice_at: z.string(),
});
export type ShiftSchedule = z.infer<typeof ShiftScheduleSchema>;

/** «Вхід з дому для працівників» on «Система» («СК-45»): the plant's switch and who moved it. */
export const HomeLoginSwitchSchema = z.object({
    enabled: z.boolean(),
    updated_at: z.string().nullable(),
    updated_by: z.string().nullable(),
});
export type HomeLoginSwitch = z.infer<typeof HomeLoginSwitchSchema>;

export const KioskPasswordStatusSchema = z.object({
    configured: z.boolean(),
    updated_at: z.string().nullable(),
});
export type KioskPasswordStatus = z.infer<typeof KioskPasswordStatusSchema>;

/**
 * The enrolment code, on its way to the installer's hands.
 *
 * Answered once and stored nowhere readable: the server keeps a hash of it for
 * fifteen minutes, so a code the panel forgets to show cannot be recovered —
 * only replaced by a new one.
 */
export const EnrollmentCodeSchema = z.object({
    agent_id: z.number().int(),
    enrollment_code: z.string(),
    expires_in_minutes: z.number().int(),
    printer_code: z.string().optional(),
    printer_label: z.string().optional(),
});
export type EnrollmentCode = z.infer<typeof EnrollmentCodeSchema>;

export const LabelKindSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    printer_code: z.string(),
    /** «НЛ-1b»: this kind prints drawn when its printer is on «Малюнок». */
    drawn: z.boolean().default(false),
    /** A saved «П-9» layout is active for the kind on its roll: it prints as text. */
    layout_active: z.boolean().default(false),
});
export type LabelKindRow = z.infer<typeof LabelKindSchema>;

/**
 * A machine the server can see on USB that no card describes yet — the one
 * serial worth copying into a new card. Batch «Г6».
 */
export const DiscoveredPrinterSchema = z.object({
    serial: z.string(),
    dev_path: z.string(),
});
export type DiscoveredPrinter = z.infer<typeof DiscoveredPrinterSchema>;

const PrintersResponseSchema = z.object({
    status: z.string(),
    printers: z.array(PrinterCardSchema),
    label_kinds: z.array(LabelKindSchema),
    /**
     * Plugged in, and on no card — so nothing can be printed on it. Defaulted
     * rather than required: on a machine with no `/dev` mount the scan finds
     * nothing to report, and «no ghosts» is the correct reading of a key that
     * is not there. Batch «Д5».
     */
    attached_unbound: z.array(DiscoveredPrinterSchema).default([]),
});
export type PrintersPayload = z.infer<typeof PrintersResponseSchema>;

const DiscoverPrintersResponseSchema = z.object({
    status: z.string(),
    data: z.array(DiscoveredPrinterSchema),
});

/** A new machine. Everything is required — a card with a guess in it prints. */
export interface PrinterCreatePayload {
    code: string;
    label_uk: string;
    usb_serial: string;
    device_fallback: string;
    width_mm: number;
    height_mm: number;
    gap_mm: number;
    darkness: number;
    speed: number;
    is_active: boolean;
    graphic_invert: boolean;
    print_mode: PrintMode;
}

/** A partial edit: an omitted field is left as it was. `code` never moves. */
export type PrinterUpdatePayload = Partial<Omit<PrinterCreatePayload, 'code'>> & {
    /** A network printer's address («Т-3»); refused on any other card. */
    address?: string;
};

/** «Додати мережевий принтер» («Т-3»): what the press sends. */
export interface NetworkPrinterPayload {
    /** Empty is allowed: the server names it after the address. */
    label_uk: string;
    address: string;
    roll: string;
}

/**
 * A badge printed from the phone («Т-1»): whether one is now in force, when and
 * by whom, and the printer it came out of — never the code, which exists on
 * the sticker and as a hash.
 */
const PhoneBadgeSchema = z.object({
    issued: z.boolean(),
    issued_at: z.string().nullable(),
    issued_by_name: z.string().nullable(),
    printer: z.string().optional(),
});
export type PhoneBadge = z.infer<typeof PhoneBadgeSchema>;

export const staffApi = {
    getSpecializations: async (): Promise<SpecializationDirectory> => {
        const data = await api.get<unknown>('/api/v1/admin/specializations');
        const res = validate(SpecializationsResponseSchema, data, 'admin/specializations');
        // On contract drift the raw payload passes through — `data` may then
        // genuinely be missing, and the dropdown degrades to empty.
        //
        // The rank is returned beside the rows rather than dropped: the four
        // screens that draw a «Посада» dropdown all read it from this one
        // cache entry, which is the only way the answer can be theirs without a
        // second request — GET /admin/roles, where the same number also lives,
        // is not fetched at all for a reader without `assign_roles`.
        return {
            posts: res.data || [],
            viewerRank: res.viewer_rank,
            headings: res.headings,
            assignsOffice: res.assigns_office,
            officeNote: res.office_note,
            presentPostNote: res.present_post_note,
        };
    },

    // ---- The dictionary itself (director only, owner decision D-5) ----

    getSpecializationDictionary: async (): Promise<ManagedSpecialization[]> =>
        (await fetchPostDictionary()).rows,

    /** The dictionary with its group names — the card that edits the groups. */
    getPostDictionary: fetchPostDictionary,

    /**
     * Add a post. It seeds its own bundle as a clone of «Працівник» — the
     * least privileged thing in the system — unless «Права як у» names a post
     * or a person to copy, which the server bounds by the creator's own rank
     * and rights. Whoever holds MANAGE_SYSTEM adjusts it from «Права посади».
     */
    createSpecialization: (name: string, options: CreatePostOptions = {}) =>
        api.post<{ status: string; data: { id: number; value: string; label: string } }>(
            '/api/v1/admin/specializations',
            {
                name,
                ...(options.groupCode !== undefined && { group_code: options.groupCode }),
                ...(options.rightsFromPost !== undefined && {
                    rights_from_post: options.rightsFromPost,
                }),
                ...(options.rightsFromWorker !== undefined && {
                    rights_from_worker: options.rightsFromWorker,
                }),
                ...(options.payRateId !== undefined && { pay_rate_id: options.payRateId }),
            },
        ),

    /** Move a post to another group, or out of every group with null. */
    setSpecializationGroup: (id: number, groupCode: string | null) =>
        api.put<{ status: string }>(`/api/v1/admin/specializations/${id}`, {
            group_code: groupCode,
        }),

    /** Make a post the one its group's internships end on, or take the mark off. */
    setSpecializationGroupDefault: (id: number, isDefault: boolean) =>
        api.put<{ status: string }>(`/api/v1/admin/specializations/${id}`, {
            is_group_default: isDefault,
        }),

    /** Retire or restore a post. Never touches the workers holding it. */
    setSpecializationRetired: (id: number, isRetired: boolean) =>
        api.put<{ status: string }>(`/api/v1/admin/specializations/${id}`, {
            is_retired: isRetired,
        }),

    /** How many marked days a trial on this post lasts («Э-1»); trainee posts only. */
    setSpecializationTraineeDays: (id: number, traineeDays: number) =>
        api.put<{ status: string }>(`/api/v1/admin/specializations/${id}`, {
            trainee_days: traineeDays,
        }),

    /** Put the post on another rate of the list («Щ»); its unpaid days reprice. */
    setSpecializationRate: (id: number, payRateId: number) =>
        api.put<{ status: string }>(`/api/v1/admin/specializations/${id}`, {
            pay_rate_id: payRateId,
        }),

    /** The «Ставка» block of a person's «Оплати» tab («Щ», EXPORT_SALARY). */
    getWorkerPayRate: async (workerId: number): Promise<WorkerPayRate> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/worker/${workerId}/pay-rate`,
        );
        return validate(WorkerPayRateSchema, res.data, 'admin/worker/pay-rate');
    },

    /**
     * A personal amount from a date, or `amount: null` — back to the post's
     * rate from that date. A started entry stays as history; one that has not
     * started yet is replaced by a new one on its date.
     */
    setWorkerPayRate: (
        workerId: number,
        body: { amount: number | null; valid_from: string; note?: string },
    ) =>
        api.post<{ status: string }>(`/api/v1/admin/worker/${workerId}/pay-rate`, {
            amount: body.amount,
            valid_from: body.valid_from,
            ...(body.note ? { note: body.note } : {}),
        }),

    /** «Скасувати запис» — a personal entry that has not started yet; a started one is 409. */
    withdrawWorkerPayRate: (workerId: number, validFrom: string) =>
        api.delete<{ status: string }>(`/api/v1/admin/worker/${workerId}/pay-rate/${validFrom}`),

    /**
     * «Права посади»: the post's own bundle, read fresh from the tables.
     * MANAGE_SYSTEM — naming a post is HR's work, deciding what it may do is not.
     */
    getPostRights: async (specId: number): Promise<PostRights> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/specializations/${specId}/permissions`,
        );
        return validate(PostRightsSchema, res.data, 'admin/specializations/permissions');
    },

    /**
     * Edit what the post grants. The same guards, holder session bump and
     * journal as «Системні ролі» — this is role_service.update_role under the
     * post's own address. `session_refreshed` means the actor wears the very
     * bundle they narrowed and the response carried a replacement cookie.
     */
    updatePostRights: (specId: number, payload: PostRightsUpdatePayload) =>
        api.put<{
            status: string;
            data: {
                code: string;
                changed: boolean;
                sessions_ended: number;
                session_refreshed: boolean;
            };
        }>(`/api/v1/admin/specializations/${specId}/permissions`, payload),

    /** Persist the drag-order. Must name EVERY dictionary id, retired included. */
    /** What is asked about the dictionary, and what was answered lately («Р-16»). */
    getPostRequests: async (): Promise<PostRequests> => {
        const data = await api.get<unknown>('/api/v1/admin/post-requests');
        return validate(PostRequestsResponseSchema, data, 'admin/post-requests').data;
    },

    /** Ask for a post to be retired — below rank 5 the only way to do it. */
    requestPostDeletion: (specId: number, reason: string) =>
        api.post<{ status: string }>(`/api/v1/admin/specializations/${specId}/deletion-request`, {
            reason,
        }),

    /** Accept (the post is retired) or decline with a line. Rank 5 and above. */
    decidePostRequest: (requestId: number, accept: boolean, note: string | null) =>
        api.post<{ status: string }>(`/api/v1/admin/post-requests/${requestId}/decide`, {
            accept,
            note,
        }),

    reorderSpecializations: (orderedIds: number[]) =>
        api.put<{ status: string }>('/api/v1/admin/specializations/reorder', {
            ordered_ids: orderedIds,
        }),

    /**
     * The rights matrix: every «набір прав», the full list of rights, and the
     * two limits the server will enforce on this particular viewer.
     */
    getSystemRoles: async (options?: { includePosts?: boolean }): Promise<SystemRolesPayload> => {
        // `include_posts` is refused without MANAGE_SYSTEM, so it is asked for
        // by the one screen that draws the post bundles and by nobody else —
        // a caller that asked out of habit would lose the whole list to a 403.
        // An options OBJECT rather than a bare boolean on purpose: react-query
        // hands its own context to a bare `queryFn: staffApi.getSystemRoles`,
        // and a positional flag would read that context as `true`.
        const data = await api.get<unknown>(
            options?.includePosts
                ? '/api/v1/admin/roles?include_posts=true'
                : '/api/v1/admin/roles',
        );
        return validate(SystemRolesResponseSchema, data, 'admin/roles');
    },

    createSystemRole: (payload: SystemRoleCreatePayload) =>
        api.post<{ status: string; data: { code: string; label: string } }>(
            '/api/v1/admin/roles',
            payload,
        ),

    /**
     * The answer carries `sessions_ended`: taking a right away logs its holders
     * out, and the director should be told how many people that just was.
     *
     * `session_refreshed` means one of those holders was the director doing the
     * editing — legal since they may edit the bundle on their own back — and the
     * response already carries the replacement cookie, so the page keeps working.
     */
    updateSystemRole: (code: string, payload: SystemRoleUpdatePayload) =>
        api.put<{
            status: string;
            data: {
                code: string;
                changed: boolean;
                sessions_ended: number;
                session_refreshed: boolean;
            };
        }>(`/api/v1/admin/roles/${encodeURIComponent(code)}`, payload),

    deleteSystemRole: (code: string) =>
        api.delete<{ status: string }>(`/api/v1/admin/roles/${encodeURIComponent(code)}`),

    getIncompleteWorkers: async (): Promise<IncompleteWorker[]> => {
        const data = await api.get<unknown>('/api/v1/admin/workers/incomplete');
        return validate(IncompleteWorkersResponseSchema, data, 'admin/workers/incomplete').data;
    },

    getFinishedTrainees: async (): Promise<TraineeEmployment[]> => {
        const data = await api.get<unknown>('/api/v1/admin/workers/trainee-employment');
        return validate(TraineeEmploymentResponseSchema, data, 'admin/workers/trainee-employment')
            .data;
    },

    /** The office door to the questions the tablets are also being asked. */
    getTraineePromotions: async (): Promise<TraineePromotion[]> => {
        const data = await api.get<unknown>('/api/v1/admin/trainee-promotions');
        return validateList(TraineePromotionSchema, data, 'admin/trainee-promotions');
    },

    /**
     * «Тепер він зварник» — the post changes and the question closes for
     * everybody, the tablets included.
     *
     * The same refusals apply here as on the shop floor, because it is the same
     * answer to the same question: a post that hands out authority is refused
     * at both doors. The dossier remains the way to put somebody on a post this
     * list may not offer. A group alone ends the trial on that group's
     * «типова посада» («Р-20»), exactly as on the tablet.
     */
    resolveTraineePromotion: (promotionId: number, answer: TraineeAnswer) =>
        api.post<{
            status: string;
            worker_name: string;
            chosen_spec: string;
            chosen_label: string;
        }>(`/api/v1/admin/trainee-promotions/${promotionId}/resolve`, {
            ...(answer.chosenSpec !== undefined && { chosen_spec: answer.chosenSpec }),
            ...(answer.chosenGroup !== undefined && { chosen_group: answer.chosenGroup }),
        }),

    /**
     * The other ending: «Не пройшов стажування» («К-N16»).
     *
     * Its own function rather than an argument on the one above, because it is
     * a different act with a different consequence: this one archives the
     * person. A single call where the difference is one string is a call whose
     * meaning a reader has to reconstruct from the arguments.
     */
    failTraineePromotion: (promotionId: number) =>
        api.post<{
            status: string;
            worker_name: string;
            outcome: string;
        }>(`/api/v1/admin/trainee-promotions/${promotionId}/resolve`, {
            outcome: 'failed',
        }),

    /** The third ending, «Продовжити стажування» («Э-2»), from «Люди». */
    extendTraineePromotion: (promotionId: number, extension: TrialExtension) =>
        api.post<{
            status: string;
            worker_name: string;
            outcome: string;
            chosen_label: string;
            extended_days: number;
        }>(`/api/v1/admin/trainee-promotions/${promotionId}/resolve`, {
            outcome: 'extended',
            extended_days: extension.days,
            extension_reason: extension.reason,
        }),

    /**
     * «Завершити стажування зараз» («Э-3»): HR opens the question today, with
     * whatever days are marked — none at all is allowed. Refused while a
     * question is already waiting.
     */
    endTraineeStage: (workerId: number, reason: string) =>
        api.post<{
            status: string;
            promotion_id: number;
            worker_name: string;
            qualifying_days: number;
        }>(`/api/v1/admin/trainees/${workerId}/end-stage`, { reason }),

    createWorker: async (payload: WorkerCreatePayload): Promise<CreatedWorker> => {
        const data = await api.post<unknown>('/api/v1/admin/workers', {
            full_name: payload.full_name,
            specialization: payload.specialization || null,
            phone: payload.phone || null,
            email: payload.email || null,
            unique_code: payload.unique_code || null,
            starts_on: payload.starts_on || null,
            employment_kind: payload.employment_kind || null,
            ...(payload.employment_kind_since && {
                employment_kind_since: payload.employment_kind_since,
            }),
            allow_duplicate_name: payload.allow_duplicate_name ?? false,
        });
        return validate(CreateWorkerResponseSchema, data, 'admin/workers').worker;
    },

    /**
     * «ДЛ-1a»: who is already in the system under a name like this one —
     * the roster first, then the archive. `excludeId` is the card being
     * renamed, which would otherwise resemble itself.
     */
    findSimilar: async (name: string, excludeId: number | null = null): Promise<SimilarPeople> => {
        const query = new URLSearchParams({ name });
        if (excludeId !== null) query.set('exclude_id', String(excludeId));
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/similar?${query.toString()}`,
        );
        return validate(SimilarPeopleSchema, res.data, 'admin/workers/similar');
    },

    /** «ДЛ-1c» S1: the open pairs and the pairs marked as two people. */
    getDuplicates: async (): Promise<Duplicates> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/workers/duplicates',
        );
        return validate(DuplicatesSchema, res.data, 'admin/workers/duplicates');
    },

    /**
     * «Ж-16b»: the people this reader's list hides, in the one order of people.
     * Only a holder of `edit_any_photo` is answered; everybody else is refused.
     */
    getPhotoOnlyPeople: async (): Promise<PhotoOnlyPerson[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/people/photo-only',
        );
        return validate(z.array(PhotoOnlyPersonSchema), res.data, 'admin/people/photo-only');
    },

    /** «ДЛ-1c» S1 block 3: the merged and removed cards, newest first. */
    getRemovals: async (): Promise<WorkerRemoval[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/workers/removals',
        );
        return validate(z.array(WorkerRemovalSchema), res.data, 'admin/workers/removals');
    },

    /** «Це різні люди» — reversible, so the screen asks nothing first. */
    markDistinct: (a: number, b: number) =>
        api.post<{ status: string }>('/api/v1/admin/workers/distinct-pairs', { a, b }),

    /** «Зняти позначку». */
    unmarkDistinct: (a: number, b: number) =>
        api.delete<{ status: string }>(
            `/api/v1/admin/workers/distinct-pairs?a=${String(a)}&b=${String(b)}`,
        ),

    /** P-159 D7: what merging `removedId` into `keptId` would do. Reads only. */
    getMergePreview: async (removedId: number, keptId: number): Promise<MergePreview> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${String(removedId)}/merge-preview?into=${String(keptId)}`,
        );
        return validate(MergePreviewSchema, res.data, 'admin/workers/merge-preview');
    },

    /** The merge, sent with the digest of the preview the person read. */
    mergeWorkers: (removedId: number, keptId: number, digest: string) =>
        api.post<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${String(removedId)}/merge`,
            { into: keptId, digest },
        ),

    /** S3: what a card holds, read before «Видалити порожню картку». */
    getEmptyPreview: async (workerId: number): Promise<EmptyPreview> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${String(workerId)}/remove-empty-preview`,
        );
        return validate(EmptyPreviewSchema, res.data, 'admin/workers/remove-empty-preview');
    },

    removeEmptyWorker: (workerId: number) =>
        api.post<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${String(workerId)}/remove-empty`,
            {},
        ),

    /**
     * A badge for one of one's own people, from the phone («Т-1»). Answers once
     * the sticker has left the printer; the badge that person had stops working
     * in the same step.
     */
    printBadge: async (workerId: number): Promise<PhoneBadge> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/print/badge/${workerId}`,
            {},
        );
        return validate(PhoneBadgeSchema, res.data, 'print/badge');
    },

    // `targetWorkerCode: null` means "print for myself" — the backend falls
    // back to the code in the session cookie.
    printWorkerLabels: (
        targetWorkerCode: string | null,
        role: PrintRole,
        amount: number,
        startFrom: number,
    ) =>
        api.post<{ status: string; message: string }>('/api/v1/print/mobile', {
            role,
            amount,
            start_from: startFrom,
            target_worker_code: targetWorkerCode,
        }),

    // A trainee has no worker card, so there is nobody to name: the number IS
    // the identity and it goes as a number, not a string. The label carries
    // «Ст_021» — two letters, because a single «С» is «Св» at arm's length.
    printTraineeLabels: (traineeNumber: number, amount: number, startFrom: number) =>
        api.post<{ status: string; message: string }>('/api/v1/print/trainee', {
            trainee_number: traineeNumber,
            amount,
            start_from: startFrom,
        }),

    // ---- «Принтери та формати» (manage_system) ----

    /**
     * The machines and what prints on each.
     *
     * Read from the tables rather than from the backend's registry cache: this
     * is the screen somebody just saved on, and it has to show what was saved.
     */
    getPrinters: async (): Promise<PrintersPayload> => {
        const data = await api.get<unknown>('/api/v1/admin/printers');
        return validate(PrintersResponseSchema, data, 'admin/printers');
    },

    createPrinter: (payload: PrinterCreatePayload) =>
        api.post<{ status: string }>('/api/v1/admin/printers', payload),

    /**
     * A Godex on the network, written to on port 9100 («Т-3»). The server checks
     * the address against the plant's own ranges and answers with a sentence.
     */
    createNetworkPrinter: (payload: NetworkPrinterPayload) =>
        api.post<{ status: string }>('/api/v1/admin/printers/network', payload),

    /** Stop that station printing. Undone by a new code, never by undoing this. */
    revokePrintAgent: (agentId: number) =>
        api.post<{ status: string }>(`/api/v1/admin/printers/agents/${agentId}/revoke`, {}),

    /** «Повернути ПК» («ПГ-2»): a revoked PC trusted again with the key it holds. */
    restorePrintAgent: (agentId: number) =>
        api.post<{ status: string }>(`/api/v1/admin/printers/agents/${agentId}/restore`, {}),

    /** A fresh code for the same PC — after a revoke, or a key nobody can find. */
    newEnrollmentCode: async (agentId: number): Promise<EnrollmentCode> => {
        const data = await api.post<{ status: string; data?: unknown }>(
            `/api/v1/admin/printers/agents/${agentId}/enrollment-code`,
            {},
        );
        return validate(EnrollmentCodeSchema, data.data, 'admin/printers/agents/code');
    },

    /**
     * USB printers plugged in right now that no card describes yet.
     *
     * The way a new machine gets its serial without anybody opening a shell on
     * the server (owner, 28.08.2026). An empty list is a real answer — nothing
     * new is attached — and the form says so instead of guessing.
     */
    discoverPrinters: async (): Promise<DiscoveredPrinter[]> => {
        const data = await api.get<unknown>('/api/v1/admin/printers/discover');
        return validate(DiscoverPrintersResponseSchema, data, 'admin/printers/discover').data;
    },

    updatePrinter: (code: string, payload: PrinterUpdatePayload) =>
        api.put<{ status: string }>(`/api/v1/admin/printers/${code}`, payload),

    deletePrinter: (code: string) =>
        api.delete<{ status: string }>(`/api/v1/admin/printers/${code}`),

    /**
     * One label at this machine, with the outcome in the response.
     *
     * Slow on purpose: the backend waits for the queue worker instead of
     * answering «поставлено в чергу», because «did anything come out» is the
     * whole question and a queue receipt does not answer it.
     */
    testPrint: (code: string, mode?: TestPrintMode) =>
        api.post<{ status: string; state: PrinterProbe['state']; device: string }>(
            `/api/v1/admin/printers/${code}/test${
                mode === 'ruler'
                    ? '?ruler=true'
                    : mode === 'picture'
                      ? '?picture=true'
                      : mode
                        ? `?unit_qr_mode=${mode}`
                        : ''
            }`,
            {},
        ),

    /** «НЛ-1b»: one test sticker of this kind, drawn, on its printer. */
    testPrintKind: (code: string, kind: string) =>
        api.post<{ status: string; state: PrinterProbe['state']; device: string }>(
            `/api/v1/admin/printers/${code}/test?picture=true&kind=${encodeURIComponent(kind)}`,
            {},
        ),

    /** «НЛ-1b»: turn one kind's «Малюнком» on or off. */
    setLabelKindDrawn: (code: string, drawn: boolean) =>
        api.put<{ status: string }>(`/api/v1/admin/label-kinds/${code}/drawn`, { drawn }),

    /** «НЛ-3b»: per printer code, the active cards whose name may not fit its roll. */
    getPrintersNameFit: async (): Promise<PrintersNameFit> => {
        const res = await api.get<{ status: string; data: unknown; cure?: unknown }>(
            '/api/v1/admin/printers/name-fit',
        );
        return {
            names: validate(PrintersNameFitSchema, res.data, 'admin/printers/name-fit'),
            // A server from before «НЛ-4» names no cure: the line offers nothing.
            cure: validate(PrintersNameCureSchema, res.cure ?? {}, 'admin/printers/name-fit'),
        };
    },

    /**
     * «НЛ-4»: «Друкувати малюнком» — the printer's mode and its name kinds'
     * «Малюнком» in one request, journalled by the server as one change.
     */
    drawNames: (code: string) =>
        api.post<{ status: string; data: { drawn_kinds: string[] } }>(
            `/api/v1/admin/printers/${encodeURIComponent(code)}/draw-names`,
            {},
        ),

    /** «ДР-7»: «Скільки етикеток пропонувати спочатку», the plant's one number. */
    getLabelRunDefault: async (): Promise<LabelRunDefault> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/label-run-default',
        );
        return validate(LabelRunDefaultSchema, res.data, 'admin/label-run-default');
    },

    setLabelRunDefault: async (quantity: number): Promise<LabelRunDefault> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/admin/label-run-default',
            { quantity },
        );
        return validate(LabelRunDefaultSchema, res.data, 'admin/label-run-default');
    },

    assignLabelKind: (code: string, printerCode: string) =>
        api.put<{ status: string }>(`/api/v1/admin/label-kinds/${code}`, {
            printer_code: printerCode,
        }),

    getShiftSchedule: async (): Promise<ShiftSchedule> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/shift-schedule',
        );
        return validate(ShiftScheduleSchema, res.data, 'admin/shift-schedule');
    },

    setShiftSchedule: async (shiftStart: string, minutes: number): Promise<ShiftSchedule> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/admin/shift-schedule',
            { shift_start: shiftStart, seat_notice_minutes: minutes },
        );
        return validate(ShiftScheduleSchema, res.data, 'admin/shift-schedule');
    },

    getHomeLoginSwitch: async (): Promise<HomeLoginSwitch> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/admin/home-login');
        return validate(HomeLoginSwitchSchema, res.data, 'admin/home-login');
    },

    setHomeLoginSwitch: async (enabled: boolean): Promise<HomeLoginSwitch> => {
        const res = await api.put<{ status: string; data: unknown }>('/api/v1/admin/home-login', {
            enabled,
        });
        return validate(HomeLoginSwitchSchema, res.data, 'admin/home-login');
    },

    getKioskPassword: async (): Promise<KioskPasswordStatus> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/admin/kiosk-password',
        );
        return validate(KioskPasswordStatusSchema, res.data, 'admin/kiosk-password');
    },

    /**
     * Change the tablets' shared password, proving the one in force now.
     * The current password is omitted for the first setting — the server is
     * what decides whether one is required, and answers 403 in words if the
     * proof fails.
     */
    changeKioskPassword: (currentPassword: string, newPassword: string) =>
        api.post<{ status: string }>('/api/v1/admin/kiosk-password/change', {
            current_password: currentPassword,
            new_password: newPassword,
        }),

    /** Re-key every tablet without the current password — rank 6 answers 200,
     *  everybody else a 403 the card shows verbatim. */
    resetKioskPassword: (newPassword: string) =>
        api.post<{ status: string }>('/api/v1/admin/kiosk-password/reset', {
            new_password: newPassword,
        }),

    /**
     * The battery cards the print forms offer.
     *
     * Its own route under `print_labels` rather than the director's catalogue,
     * which asks for `view_all_logs` — a right the HR manager holds for the
     * attendance calendar and has no business getting a printer for.
     */
    getPrintableBatteries: async (): Promise<PrintableBattery[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/print/batteries');
        return validateList(PrintableBatterySchema, res.data ?? [], 'print/batteries');
    },

    printBatteryLabels: (batteryId: number, dateStr: string, amount: number) =>
        api.post<{ status: string; message: string }>('/api/v1/print/battery', {
            battery_id: batteryId,
            date_str: dateStr,
            amount,
        }),

    /** The extended label: everything the battery card has filled in. */
    printBatterySpecLabels: (
        batteryId: number,
        amount: number,
        includePositions: number[] | null,
    ) =>
        api.post<{ status: string; message: string }>('/api/v1/print/battery-spec', {
            battery_id: batteryId,
            amount,
            include_positions: includePositions,
        }),

    /**
     * Box labels. Exactly one of `totalUnits` and `boxes`: the first does the
     * arithmetic (100 at 9 to a box is eleven of nine and one of one), the
     * second is the plain «print me N identical ones».
     */
    printBoxLabels: (payload: {
        batteryId: number;
        unitsPerBox: number;
        totalUnits?: number;
        boxes?: number;
        dateStr: string;
    }) =>
        api.post<{
            status: string;
            message: string;
            labels: number;
            date_str: string;
            runs: { units: number; labels: number }[];
        }>('/api/v1/print/box', {
            battery_id: payload.batteryId,
            units_per_box: payload.unitsPerBox,
            ...(payload.totalUnits !== undefined ? { total_units: payload.totalUnits } : {}),
            ...(payload.boxes !== undefined ? { boxes: payload.boxes } : {}),
            date_str: payload.dateStr,
        }),

    /**
     * The PNG of a label nobody has printed. Drawn from the same description
     * that becomes the bytes sent to the head, so this is the label rather
     * than a picture of one.
     *
     * All four stickers, since 22.08.2026. `lines` sends the draft on screen —
     * the card editor is arranging rows that have not been saved, and «save it
     * to see it» is the wrong way round for a screen whose whole job is
     * arranging them. `batteryId` alone asks for what the saved card says
     * today. `workerCode` / `traineeNumber` draw the FIRST sticker of a run:
     * the rest differ only in the counter printed on them.
     */
    previewLabel: (payload: {
        kind: 'battery_spec' | 'box' | 'people' | 'battery_small';
        batteryId?: number;
        title?: string;
        lines?: { label: string; value: string }[];
        includePositions?: number[];
        unitsPerBox?: number;
        dateStr?: string;
        workerCode?: string;
        traineeNumber?: number;
        role?: PrintRole | 'trainee';
        startFrom?: number;
        /** «Ж-1f»: the card editor's article setting, read beside `lines`. */
        titleBreak?: number | null;
        titleFont?: 'B' | 'C' | null;
    }): Promise<LabelPreviewImage> =>
        api
            .postBlobWithHeaders('/api/v1/print/preview', {
                kind: payload.kind,
                battery_id: payload.batteryId ?? null,
                title: payload.title ?? '',
                lines: payload.lines ?? null,
                include_positions: payload.includePositions ?? null,
                units_per_box: payload.unitsPerBox ?? null,
                date_str: payload.dateStr ?? '',
                worker_code: payload.workerCode ?? '',
                trainee_number: payload.traineeNumber ?? null,
                role: payload.role ?? 'solderer',
                start_from: payload.startFrom ?? 1,
                title_break: payload.titleBreak ?? null,
                title_font: payload.titleFont ?? null,
            })
            .then(({ blob, headers }) => ({
                blob,
                exact: headers.get('X-Label-Exact') === '1',
            })),
};
