import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * «Дивитися сайт очима іншого» («К-N15», owner 11.09.2026, question 18a).
 *
 * The mode lives in a second cookie the browser cannot read, so the only way
 * the screen can know it is on is to ask the server. `/auth/check` answers it
 * for every signed-in person — the phone cabinet as well as the panel — which
 * is why the banner reads that route and not the management one.
 */
export const ViewAsSchema = z.object({
    /** Whose screen is being worn, for the banner's sentence. */
    name: z.string(),
    code: z.string(),
    /** When the thirty minutes run out and the mode ends by itself. */
    expires_at: z.string(),
});
export type ViewAs = z.infer<typeof ViewAsSchema>;

/**
 * Only the one field is read off the session answer.
 *
 * Deliberately not the whole `/auth/check` schema: that shape belongs to
 * `authService.ts` and its readers, and a second copy of it here would be a
 * second thing to keep in step with the server.
 */
const SessionViewAsSchema = z.object({
    viewing_as: ViewAsSchema.nullish(),
});

export const viewAsApi = {
    /** Which person's eyes this browser is looking through, or null. */
    current: async (): Promise<ViewAs | null> => {
        // `no-store` for the reason the panel's own session check uses it: the
        // service worker caches aggressively, and a cached answer here would
        // draw the banner after the mode had ended, or hide it after it began.
        const data = await api.get<unknown>('/api/v1/auth/check', { cache: 'no-store' });
        return validate(SessionViewAsSchema, data, 'auth/check').viewing_as ?? null;
    },

    /** Start looking through one person's eyes. The server sets the cookie. */
    enter: async (workerId: number): Promise<ViewAs> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/admin/view-as/${workerId}`,
        );
        return validate(ViewAsSchema, res.data, 'admin/view-as');
    },

    /** End the mode. Answers success even when there was nothing to end. */
    leave: async () => api.delete<{ status: string }>('/api/v1/admin/view-as'),
};
