// src/api/authService.ts
import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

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

    login: async (payload: { session_id: string; contact_info: string }): Promise<AuthResponse> => {
        const data = await api.post<unknown>('/api/v1/auth/login', payload);
        return validate(AuthResponseSchema, data, 'auth/login');
    },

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

    /**
     * Turn the wall tablet into a kiosk: the password buys a year-long
     * `kiosk_token` cookie, and only a socket that carries it gets a QR code.
     * Entered once per tablet by the owner, never by a worker.
     */
    unlockKiosk: async (password: string) => {
        return api.post<{ status: string }>('/api/v1/auth/kiosk-unlock', { password });
    },
};
