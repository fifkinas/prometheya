import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

/**
 * Staff roster and admin-side reports.
 *
 * `/admin/leaderboard` is the single busiest endpoint on the frontend — the
 * mobile admin panel, the director dashboard, the warehouse screen and the
 * warehouse tab each called it with their own hand-written `fetch`, their own
 * error handling, and (in two cases) their own copy of the same
 * "keep only the foremen" filter.
 */

export const StaffMemberSchema = z.object({
    id: z.number(),
    unique_code: z.string(),
    full_name: z.string(),
    // The backend sends "" rather than null for an unassigned post.
    specialization: z.string(),
    system_role: z.string(),
    is_hidden: z.boolean(),
    // Stealth level 1: hidden only from the «Статуси бригадирів» board.
    // is_hidden above is level 3 — hidden everywhere and unmarkable.
    // The numbers climb with how much is hidden; batch 10 swapped 2 and 3 so
    // they finally do. Nothing was stored, so nothing had to be migrated.
    is_hidden_from_status: z.boolean().optional(),
    // Stealth level 2 = is_hidden plus this: visible ONLY on that board.
    show_in_status_when_hidden: z.boolean().optional(),
    // Not a stealth level at all: an independent axis that keeps the name off
    // the shop-floor TV board and nowhere else.
    is_hidden_from_rating: z.boolean().optional(),
    // ISO date; null means «безстроково». A passed date is cleared by the 03:00
    // job, not by this client — the flags are the only thing anything reads.
    stealth_until: z.string().nullable().optional(),
    stealth_reason: z.string().nullable().optional(),
    // ISO date, null meaning «вже працює». A hire entered before their first
    // day is off every foreman's roster until it arrives — the backend keeps
    // them out of get_allowed_workers, and the screens that show a roster for
    // a chosen DATE compare against that date, not against today.
    starts_on: z.string().nullable().optional(),
    // «Офіційно» / «неофіційно», or absent. Absent has two causes that look
    // identical here and must not be conflated on screen: the card really has
    // no answer yet, or this viewer is not allowed one. The server ships the
    // pair only to holders of export_salary — the same line that keeps a
    // foreman out of the payroll workbook — so the tint and the filters are
    // drawn only where `employment_kind` can be present at all.
    employment_kind: z.enum(['official', 'unofficial']).nullable().optional(),
    // The first working day, as a fact. `starts_on` above is the plan and is
    // cleared once it arrives, so it cannot answer «відколи ця людина працює».
    employed_since: z.string().nullable().optional(),
    // The author as an id, not a name: they are in this very roster, so the
    // card resolves them locally instead of the server joining for it.
    stealth_set_by_id: z.number().nullable().optional(),
    stealth_set_at: z.string().nullable().optional(),
    is_elite: z.boolean().optional(),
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
    // Which photograph is current, or null when the person has none. The
    // number, never the image: this roster is refetched every two minutes on
    // every management screen. It goes into the <img> URL, and that is what
    // makes a replaced photograph win against a month-long immutable cache.
    photo_version: z.number().nullable().optional(),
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
    employment_kind: z.string().nullable(),
    employed_since: z.string().nullable(),
});
export type ArchivedCard = z.infer<typeof ArchivedCardSchema>;

/** Roles that may be handed material from the warehouse. */
const FOREMAN_ROLES = new Set(['sub_admin']);

/**
 * The full profile payload.
 *
 * The stealth flags are optional AND the backend now treats an omitted field
 * as "leave it alone" (it used to default to `false`, so a partial payload
 * silently un-hid a worker — the mobile admin panel did exactly that). Only
 * «Керівник» may send them; anyone else gets a 403.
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
    is_hidden_from_rating?: boolean;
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
    employment_kind?: 'official' | 'unofficial' | null;
    employed_since?: string | null;
}

/**
 * The post's default bundle, when the person who was just moved onto that post
 * does not hold it — and the person saving could hand it over.
 *
 * Both labels travel with the codes: the panel prints the sentence and must
 * not have to resolve a bundle it may not even be offered in its own list.
 */
export interface RoleSuggestion {
    spec_code: string;
    spec_label: string;
    role_code: string;
    role_label: string;
    current_role_code: string;
    current_role_label: string;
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

export const adminApi = {
    getStaff: async (): Promise<StaffMember[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/admin/leaderboard');
        return validateList(StaffMemberSchema, res.data ?? [], 'admin/leaderboard');
    },

    /**
     * Saves the card, and may answer with a question rather than only «ok».
     *
     * `role_suggestion` appears when the save CHANGED the post and the new
     * post's default bundle is not the one the person holds — «Довідник посад»
     * used to state that rule and apply it to new hires only (audit M-3).
     * Nothing has been granted: the caller asks, and applies it through
     * `updateWorkerRole` if the answer is yes.
     */
    updateWorkerProfile: (workerId: number, payload: WorkerProfileUpdate) =>
        api.put<{ status: string; data?: { role_suggestion: RoleSuggestion | null } }>(
            `/api/v1/admin/worker/${workerId}/specialization`,
            payload,
        ),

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
     */
    recropWorkerPhoto: async (workerId: number, crop: PhotoCrop): Promise<PhotoRecropResult> => {
        const res = await api.patch<{ status: string; data: unknown }>(
            `/api/v1/admin/workers/${workerId}/photo/crop`,
            crop,
        );
        return validate(PhotoRecropResultSchema, res.data, 'admin/worker/photo/crop');
    },

    /** Takes the photograph off a card; the initials come back in its place. */
    deleteWorkerPhoto: (workerId: number) =>
        api.delete<{ status: string }>(`/api/v1/admin/workers/${workerId}/photo`),

    /** Grants or revokes the per-person Control Panel access («елітний бригадир»). */
    setWorkerElite: (workerId: number, isElite: boolean) =>
        api.put<{ status: string }>(`/api/v1/admin/worker/${workerId}/elite`, {
            is_elite: isElite,
        }),

    /**
     * Changes the SYSTEM role — access rights, not the trade. The server
     * enforces the strictly-below ladder and kills the person's live session
     * (token_version bump), so their next request answers 401.
     *
     * Changing your own role is the exception: the response carries a
     * replacement cookie and `session_refreshed: true`, so the panel refreshes
     * in place instead of dropping the actor onto the login form.
     *
     * `needs_password` says the promotion left the person without a credential
     * — a role that signs in with a password is useless to somebody who has
     * none, and a shop-floor worker never had one. Nothing has to be done
     * about it here: they choose their own the next time they type their
     * number into the login form. The dossier just says so.
     */
    updateWorkerRole: (workerId: number, systemRole: string) =>
        api.put<{
            status: string;
            system_role: string;
            session_refreshed: boolean;
            needs_password: boolean;
        }>(`/api/v1/admin/worker/${workerId}/role`, { system_role: systemRole }),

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
     * «Керівник» and «Програміст» only — the server checks the rank, not this
     * file. Every session of theirs dies, and the next time they type their
     * number the login form asks them to think of a new password.
     */
    resetWorkerPassword: (workerId: number) =>
        api.post<{ status: string }>(`/api/v1/admin/worker/${workerId}/reset-password`, {}),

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

    /** Puts somebody back on the roster under the number that stayed theirs. */
    restoreWorker: (workerId: number) =>
        api.post<{ status: string; data: { full_name: string; unique_code: string } }>(
            `/api/v1/admin/worker/${workerId}/restore`,
            {},
        ),

    exportDailyShift: (targetDate: string) =>
        api.download('/api/v1/admin/export/daily_shift', `Звіт_виробництва_${targetDate}.xlsx`, {
            params: { target_date: targetDate },
        }),
};

/** Shared by the warehouse screen and the director's warehouse tab. */
export const selectForemen = (staff: StaffMember[]): StaffMember[] =>
    staff.filter((w) => FOREMAN_ROLES.has(w.system_role));
