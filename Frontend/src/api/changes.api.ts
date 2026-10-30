import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * «Нововведення» («Ю»): what changed on the site, and the site's version.
 *
 * The list lives on the server (`Backend/data/changes.json`) and ships with
 * the build that carries the change; this module only reads it, marks it read
 * and asks for the workbook.
 */

export const ChangeKindSchema = z.object({ id: z.string(), label: z.string() });
export const ChangeSectionSchema = z.object({
    id: z.string(),
    label: z.string(),
    /** A section of this panel; false for the station, the cabinet, the bot… */
    panel: z.boolean(),
});
export const ChangeEntrySchema = z.object({
    /** The exact time the sentence was written, ISO with the Kyiv offset. */
    at: z.string(),
    kind: z.string(),
    section: z.string(),
    /** One short sentence: what changed and where («Ю-8»). */
    text: z.string(),
    /** One to four plain lines the tab folds out under the sentence; null when none. */
    details: z.string().nullish(),
    by: z.string(),
});
export const ChangesSchema = z.object({
    /** `1.02.07` on a release, `dev` on a local build. */
    version: z.string(),
    built_at: z.string().nullable(),
    /** The newest entry this person marked read; null = never. */
    seen_at: z.string().nullable(),
    kinds: z.array(ChangeKindSchema),
    sections: z.array(ChangeSectionSchema),
    /** Newest first. */
    entries: z.array(ChangeEntrySchema),
});

export type ChangeEntry = z.infer<typeof ChangeEntrySchema>;
export type ChangesList = z.infer<typeof ChangesSchema>;

const SeenEnvelope = z.object({ status: z.string(), seen_changes_at: z.string() });

/** The tab's filter, as the workbook route takes it; an empty field is «усі». */
export interface ChangesFilter {
    from: string;
    to: string;
    kind: string;
    section: string;
}

/** The query the workbook is asked with: only the fields that narrow it. */
export const exportParams = (filter: ChangesFilter): Record<string, string> =>
    Object.fromEntries(Object.entries(filter).filter(([, value]) => value !== ''));

/** The name the server gives the file, so the browser saves it under the same one. */
export const exportFileName = (filter: ChangesFilter, firstDay: string, today: string): string =>
    `Нововведення_${filter.from || firstDay}_${filter.to || today}.xlsx`;

export const changesApi = {
    list: async (): Promise<ChangesList> => {
        const data = await api.get<unknown>('/api/v1/changes');
        return validate(ChangesSchema, data, 'changes GET');
    },

    /**
     * «Прочитано» («Р-24»): every entry up to `upTo` — the newest one shown,
     * never the clock — stops being new for this person. Answers with the
     * stamp the server kept, which only moves forward.
     */
    markSeen: async (upTo: string): Promise<string> => {
        const data = await api.post<unknown>('/api/v1/changes/seen', { up_to: upTo });
        return validate(SeenEnvelope, data, 'changes/seen POST').seen_changes_at;
    },

    /** «Завантажити Excel»: the tab's own filter, the director and the programmer only. */
    exportXlsx: (filter: ChangesFilter, fileName: string) =>
        api.download('/api/v1/director/changes/export.xlsx', fileName, {
            params: exportParams(filter),
        }),
};
