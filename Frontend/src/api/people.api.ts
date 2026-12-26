import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * The person card («Р-27» pass 3): one read behind the drawer, the page and the
 * phone's «Профіль» (`Backend/api/routers/people.py`).
 *
 * The server decides which keys a viewer gets filled; a key the viewer may not
 * read arrives as `null` and the card draws no section for it. Money is a JSON
 * number of hryvnias, as «Щ» and `/auth/profile/pay` send it.
 */

export const PersonProfileSchema = z.object({
    person: z.object({
        id: z.number(),
        full_name: z.string(),
        /** The photograph's version for `workerPhotoUrl`; null = initials. */
        photo_version: z.number().nullable(),
        tab_no: z.string().nullable(),
        posts: z.array(z.string()),
        table: z.object({ label: z.string(), since: z.string() }).nullable(),
        /** `id` is null beside «приховано»: a foreman hidden from the reader («Ж-15c»). */
        foreman: z.object({ id: z.number().nullable(), full_name: z.string() }).nullable(),
        is_self: z.boolean(),
    }),
    /** Whether a code may be shown: the viewer's own phone badge only. */
    badge: z.object({ available: z.boolean() }),
    /** Whether the viewer may open the card's page (`/panel/people/:id`). */
    page: z.boolean(),
    /**
     * Why the person is on nobody's roster today («Р-27k»), and since when
     * (`YYYY-MM-DD`, or null for «hidden» and «partner»); null on one's own
     * card and on a person from the viewer's roster. Such a card has no `today`.
     */
    off_roster: z
        .object({
            reason: z.enum(['archived', 'hidden', 'not_started', 'partner']),
            since: z.string().nullable(),
            /** The stored code beside «archived»; a failed trainee is never called «архів». */
            archive_reason: z.enum(['dismissed', 'internship_failed', 'duplicate']).nullable(),
        })
        .nullable(),
    today: z
        .object({
            date: z.string(),
            task: z.string(),
            /** «зварювання» — the task the norm is counted in. */
            unit_word: z.string(),
            done: z.number(),
            norm: z.number().nullable(),
            tempo_min: z.number().nullable(),
            forecast: z.object({ at_tempo: z.string(), with_evening: z.string() }).nullable(),
        })
        .nullable(),
    rates: z
        .array(z.object({ post: z.string().nullable(), grade: z.string(), hourly: z.number() }))
        .nullable(),
    month: z.object({ month: z.string(), shifts: z.number(), total: z.number() }).nullable(),
    journal: z.array(z.object({ at: z.string().nullable(), text: z.string() })).nullable(),
});

export type PersonProfileData = z.infer<typeof PersonProfileSchema>;

export const peopleApi = {
    profile: async (workerId: number): Promise<PersonProfileData> => {
        const data = await api.get<unknown>(`/api/v1/people/${workerId}/profile`);
        return validate(PersonProfileSchema, data, 'people/profile GET');
    },

    myProfile: async (): Promise<PersonProfileData> => {
        const data = await api.get<unknown>('/api/v1/people/me/profile');
        return validate(PersonProfileSchema, data, 'people/me/profile GET');
    },
};
