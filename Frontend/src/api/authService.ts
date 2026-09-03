// src/api/authService.ts
import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';
import { UiSettingsSchema, type UiSettings } from '@/api/uiSettings.schema';

// Server truth for every /api/v1/auth answer: `status` is always there; the
// worker fields appear on success, `detail`/`message` on the other outcomes.
// Validation is report-only (api/validate.ts) — drift goes to Sentry, the
// payload passes through.
export const AuthResponseSchema = z.object({
    status: z.string(),
    worker_id: z.string().optional(),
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
});
export type AuthResponse = z.infer<typeof AuthResponseSchema>;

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
    /** Payload for a `?start=lnk_…` deep link, when the server issues one. */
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
    /** Only on the answer to a save — whether anything actually moved. */
    changed: z.boolean().optional(),
});
export type MyProfile = z.infer<typeof ProfileSchema>;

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
});
export type SelfAttendance = z.infer<typeof SelfAttendanceSchema>;

const ProfileEnvelope = z.object({ status: z.string(), profile: ProfileSchema });
const SelfAttendanceEnvelope = z.object({
    status: z.string(),
    attendance: SelfAttendanceSchema,
});
const DevicesEnvelope = z.object({ status: z.string(), sessions: z.array(DeviceSchema) });
// The same schema the session check parses — one definition, so the switch a
// save answers with and the switch the panel started from cannot disagree.
const UiSettingsEnvelope = z.object({ status: z.string(), ui_settings: UiSettingsSchema });

export const authApi = {
    checkSession: async (sessionId: string | null): Promise<AuthResponse> => {
        // Encoded even though today's session ids are uuid-safe: this value
        // arrives from a scanned QR code, i.e. from outside the app.
        //
        // Asked without one too, and the parameter is then left off entirely:
        // the route answers from the cookie alone, which is the only way a
        // phone opened from its home-screen icon (start_url carries no
        // `?session=`) can find out it is still signed in.
        const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
        const data = await api.get<unknown>(`/api/v1/auth/check${query}`);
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

    login: async (payload: { session_id: string; contact_info: string }): Promise<AuthResponse> => {
        const data = await api.post<unknown>('/api/v1/auth/login', payload);
        return validate(AuthResponseSchema, data, 'auth/login');
    },

    /**
     * The password a promoted manager chooses for themselves, and the Telegram
     * link that comes back with it.
     *
     * No cookie: the account is not signed in until its Telegram chat is
     * bound, so the answer is the link that binds it. That ordering is the
     * whole design — the person goes password, then Telegram, then in, without
     * a temporary code being read aloud to them across a shop floor.
     */
    setFirstPassword: (payload: { ticket: string; password: string }) =>
        api.post<{ status: string; telegram_ticket: string }>(
            '/api/v1/auth/set-first-password',
            payload,
        ),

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
    updateUiSettings: async (patch: { show_employment_tint?: boolean }): Promise<UiSettings> => {
        const data = await api.put<unknown>('/api/v1/auth/ui-settings', patch);
        return validate(UiSettingsEnvelope, data, 'auth/ui-settings PUT').ui_settings;
    },

    /**
     * Turn the wall tablet into a kiosk: the password buys a year-long
     * `kiosk_token` cookie, and only a socket that carries it gets a QR code.
     * Entered once per tablet by the owner, never by a worker.
     */
    unlockKiosk: async (password: string) => {
        return api.post<{ status: string }>('/api/v1/auth/kiosk-unlock', { password });
    },
};
