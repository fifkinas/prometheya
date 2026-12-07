import { z } from 'zod';

import { MyPaySchema, MyProductionSchema } from '@/api/authService';
import type { MyPay, MyProduction } from '@/api/authService';
import { ApiError, api } from '@/api/client';
import { WorkerRequestSchema, type WorkerRequest } from '@/api/payments.schema';
import { ScanDaysSchema, type ScanDays } from '@/api/production.api';
import { validate } from '@/api/validate';

/**
 * «Вхід з дому» («СК-45», P-125, P-151 A1): the door from home, the reads a home
 * session may make, and the block in «Мій профіль» that switches it on.
 *
 * Two cookies, two doors. The block's routes live under `/auth/profile` and ride
 * the floor cookie `worker_code`; everything under `/home` rides `home_code`,
 * which the server scopes to `Path=/api/v1/home`, so the browser never sends it
 * anywhere else. Every Ukrainian sentence a person reads here is the server's
 * (`Backend/services/home_login.py`, `core/home_session.py`) — this file only
 * carries it.
 */

/** One live home session on the list in «Мій профіль». */
export const HomeSessionRowSchema = z.object({
    id: z.number().int(),
    device_label: z.string(),
    created_at: z.string(),
    last_seen_at: z.string(),
    expires_at: z.string(),
});
export type HomeSessionRow = z.infer<typeof HomeSessionRowSchema>;

/**
 * `GET /auth/profile/home-login`: what the block draws. `available` says whether
 * the PUT would be taken now; `reason` is the server's sentence to draw instead
 * of a button that would fail.
 */
export const HomeLoginStateSchema = z.object({
    status: z.string(),
    available: z.boolean(),
    enabled: z.boolean(),
    set_at: z.string().nullable(),
    reason: z.string().nullable(),
    sessions: z.array(HomeSessionRowSchema),
    /**
     * «СК-50»: the plant's switch «Вхід з дому для працівників». Optional so a
     * rolled-back server, which answers without it, hides the cabinet's card.
     */
    switch_on: z.boolean().optional(),
    /** «СК-50»: when this phone's 2 h belt lifts; null past it. Only on the GET. */
    belt_lifts_at: z.string().nullable().optional(),
});
export type HomeLoginState = z.infer<typeof HomeLoginStateSchema>;

/** The PUT signs THIS phone in (A1) and says until when. */
export const HomeLoginSetSchema = HomeLoginStateSchema.extend({ expires_at: z.string() });
export type HomeLoginSet = z.infer<typeof HomeLoginSetSchema>;

/** `GET /home/check`: whose home session this is and when it ends. */
export const HomeCheckSchema = z.object({
    status: z.string(),
    full_name: z.string(),
    specialization_label: z.string().nullable(),
    home: z.boolean(),
    expires_at: z.string(),
    days: z.number().int(),
});
export type HomeCheck = z.infer<typeof HomeCheckSchema>;

/** `GET /home/profile`: the floor's «Мій профіль» data, nothing editable. */
export const HomeProfileSchema = z.object({
    full_name: z.string(),
    unique_code: z.string(),
    specialization: z.string().nullable(),
    specialization_label: z.string().nullable().optional(),
    phone: z.string().nullable(),
    email: z.string().nullable(),
});
export type HomeProfile = z.infer<typeof HomeProfileSchema>;

const HomeLoginStartSchema = z.object({ status: z.literal('pending'), poll_token: z.string() });

/** `POST /home/login-status/{t}`: a final answer carries the server's sentence. */
export const HomeLoginPollSchema = z.object({
    status: z.enum(['pending', 'denied', 'expired', 'success']),
    detail: z.string().optional(),
    expires_at: z.string().optional(),
});
export type HomeLoginPoll = z.infer<typeof HomeLoginPollSchema>;

/**
 * What `/home/check` answers a browser that holds no home cookie at all
 * (`HOME_NO_COOKIE`). Every other 401 there is a cookie the server stopped
 * honouring, and that one has a sentence for the person.
 */
export const HOME_NO_COOKIE_DETAIL = 'Потрібна авторизація';

/**
 * Whether this browser holds a live home session, or what to say about the one
 * that died. `notice` is the server's sentence (on day 90 it is the A1
 * sentence about ninety days), null when there was never a cookie.
 */
export type HomeSessionState =
    { kind: 'home'; check: HomeCheck } | { kind: 'none'; notice: string | null };

const Envelope = <S extends z.ZodType>(data: S) => z.object({ status: z.string(), data });

export const homeApi = {
    check: async (): Promise<HomeCheck> => {
        const data = await api.get<unknown>('/api/v1/home/check');
        return validate(HomeCheckSchema, data, 'home/check');
    },

    /**
     * The cabinet's first question when no floor session answered (D9).
     *
     * A cookie the server no longer honours is dropped here, through the public
     * logout: the cookie is httpOnly, so only the server can clear it, and a
     * dead one kept would repeat its sentence on every visit to the login page.
     * The sentence is said once, on this answer.
     */
    session: async (): Promise<HomeSessionState> => {
        try {
            return { kind: 'home', check: await homeApi.check() };
        } catch (error) {
            if (!(error instanceof ApiError) || error.status !== 401) throw error;
            if (error.message === HOME_NO_COOKIE_DETAIL) return { kind: 'none', notice: null };
            await homeApi.logout().catch(() => undefined);
            return { kind: 'none', notice: error.message };
        }
    },

    profile: async (): Promise<HomeProfile> => {
        const data = await api.get<unknown>('/api/v1/home/profile');
        return validate(
            z.object({ status: z.string(), profile: HomeProfileSchema }),
            data,
            'home/profile',
        ).profile;
    },

    /** The same answer as `/auth/profile/pay`, minus the names of other people. */
    pay: async (month: string): Promise<MyPay> => {
        const data = await api.get<unknown>(`/api/v1/home/pay?month=${encodeURIComponent(month)}`);
        return validate(Envelope(MyPaySchema), data, 'home/pay').data;
    },

    /** «Мої звернення» from home («ЗК-2», D3): read only, each file a count. */
    requests: async (): Promise<WorkerRequest[]> => {
        const data = await api.get<unknown>('/api/v1/home/requests');
        return validate(
            z.object({ status: z.string(), requests: z.array(WorkerRequestSchema) }),
            data,
            'home/requests',
        ).requests;
    },

    production: async (day: string): Promise<MyProduction> => {
        const data = await api.get<unknown>(
            `/api/v1/home/production?date=${encodeURIComponent(day)}`,
        );
        return validate(Envelope(MyProductionSchema), data, 'home/production').data;
    },

    scanDays: async (from: string, to: string): Promise<ScanDays> => {
        const data = await api.get<unknown>(
            `/api/v1/home/production/days?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
        );
        return validate(Envelope(ScanDaysSchema), data, 'home/production/days').data;
    },

    /**
     * The number and the home password. The answer also sets this browser's
     * nonce cookie, and the poll is refused without it — so one login per
     * browser at a time, and a poll token is never reused across two submits.
     */
    login: async (contact: string, password: string): Promise<string> => {
        const data = await api.post<unknown>('/api/v1/home/login', { contact, password });
        return validate(HomeLoginStartSchema, data, 'home/login').poll_token;
    },

    loginStatus: async (pollToken: string): Promise<HomeLoginPoll> => {
        const data = await api.post<unknown>(
            `/api/v1/home/login-status/${encodeURIComponent(pollToken)}`,
        );
        return validate(HomeLoginPollSchema, data, 'home/login-status');
    },

    logout: async (): Promise<void> => {
        await api.post<unknown>('/api/v1/home/logout');
    },

    // --- The block in «Мій профіль» (floor cookie) -------------------------------

    blockState: async (): Promise<HomeLoginState> => {
        const data = await api.get<unknown>('/api/v1/auth/profile/home-login');
        return validate(HomeLoginStateSchema, data, 'auth/profile/home-login');
    },

    /** Set or replace the password; the answer signs this phone in from home. */
    setPassword: async (password: string): Promise<HomeLoginSet> => {
        const data = await api.put<unknown>('/api/v1/auth/profile/home-login', { password });
        return validate(HomeLoginSetSchema, data, 'auth/profile/home-login PUT');
    },

    switchOff: async (): Promise<HomeLoginState> => {
        const data = await api.delete<unknown>('/api/v1/auth/profile/home-login');
        return validate(HomeLoginStateSchema, data, 'auth/profile/home-login DELETE');
    },

    endSession: async (sessionId: number): Promise<void> => {
        await api.delete<unknown>(`/api/v1/auth/profile/home-login/sessions/${sessionId}`);
    },
};
