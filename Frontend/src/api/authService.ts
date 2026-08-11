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
    checkSession: async (sessionId: string): Promise<AuthResponse> => {
        // Encoded even though today's session ids are uuid-safe: this value
        // arrives from a scanned QR code, i.e. from outside the app.
        const data = await api.get<unknown>(
            `/api/v1/auth/check?session_id=${encodeURIComponent(sessionId)}`,
        );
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
};
