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

    register: async (payload: {
        session_id: string;
        full_name: string;
        email: string;
        phone: string;
        role: string;
    }): Promise<AuthResponse> => {
        const data = await api.post<unknown>('/api/v1/auth/register', payload);
        return validate(AuthResponseSchema, data, 'auth/register');
    },

    logout: async () => {
        return api.post<{ status: string }>('/api/v1/auth/logout');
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
