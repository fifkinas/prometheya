import { z } from 'zod';

/**
 * One right as the server describes it to every rights matrix («Ч-2», «Ч-3»).
 *
 * The server owns where a right is drawn and what else it needs
 * (`PERMISSION_GROUPS` / `PERMISSION_REQUIRES` in `core/permissions.py`), so
 * the person's card, «Системні ролі» and «Права посади» read one list and
 * cannot each keep a copy that drifts. Everything past `label` is optional: a
 * rolled-back server sends the flat list, and the matrix then draws it flat.
 */
export const PermissionInfoSchema = z.object({
    code: z.string(),
    label: z.string(),
    /** The heading the row is drawn under — a `PermissionGroupSchema.code`. */
    group: z.string().optional(),
    /** The row's place in the whole list, group by group. */
    order: z.number().optional(),
    /** The rights this one does nothing without. */
    requires: z.array(z.string()).optional(),
    /**
     * A requirement that holds back one part only, keyed by the required
     * code: the words complete «для … потрібно ще «X»».
     */
    requires_partial: z.record(z.string(), z.string()).optional(),
    /** Where the right acts when that depends on the post, in words. */
    condition_uk: z.string().nullable().optional(),
    /** The bundle step it may stand on from, or null. */
    min_rank: z.number().nullable().optional(),
    /** Held by «Програміст» alone. */
    programmer_only: z.boolean().optional(),
    /** Stands on an outside partner's bundle only («ЗВ-4»: «Бачить цех наживо»). */
    external_only: z.boolean().optional(),
});
export type PermissionInfo = z.infer<typeof PermissionInfoSchema>;

/** A heading of the matrix: what it opens, and what it draws besides rights. */
export const PermissionGroupSchema = z.object({
    code: z.string(),
    label: z.string(),
    /** One sentence: what the rights under this heading open. */
    description: z.string(),
    /** The worker-row switches drawn here — «Може відмічати себе» since «M2-31». */
    flags: z
        .array(z.object({ code: z.string(), label: z.string(), condition_uk: z.string() }))
        .optional(),
    /** Information rows: a door the tab explains and no switch opens. */
    notes: z.array(z.object({ label: z.string(), description: z.string() })).optional(),
});
export type PermissionGroup = z.infer<typeof PermissionGroupSchema>;
