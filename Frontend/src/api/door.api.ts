import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * «Прохідна» («ХК-6») and the plant's breaks («ХК-7»).
 *
 * The door's day is computed on the server from the terminal's events and the
 * breaks in force that day (`services/presence.py`); this file only reads it.
 * The marked attendance travels beside it, settled by the one merge rule, and
 * is never changed by the door — the net time is shown next to the mark, not
 * written into it (decision D6).
 */

const PresenceStatusSchema = z.enum(['at_work', 'closed', 'no_exit']);

export const PresenceSchema = z.object({
    day: z.string(),
    first_in: z.string(),
    last_out: z.string().nullable(),
    events_count: z.number(),
    span_minutes: z.number().nullable(),
    break_minutes: z.number().nullable(),
    net_minutes: z.number().nullable(),
    status: PresenceStatusSchema,
});
export type Presence = z.infer<typeof PresenceSchema>;

const MarkSchema = z
    .object({
        is_present: z.boolean(),
        hours: z.number(),
        minutes: z.number(),
        absence_reason: z.string().nullable(),
    })
    .nullable();
export type DoorMark = z.infer<typeof MarkSchema>;

const DoorRowSchema = z.object({
    worker_id: z.number(),
    full_name: z.string(),
    specialization: z.string().nullable(),
    post: z.string(),
    spec_order: z.number(),
    presence: PresenceSchema.nullable(),
    mark: MarkSchema,
    events: z.array(
        z.object({
            at: z.string().nullable(),
            direction: z.string(),
            device: z.string().nullable(),
        }),
    ),
});
export type DoorRow = z.infer<typeof DoorRowSchema>;

const UnknownPersonSchema = z.object({
    hik_person_id: z.string(),
    events: z.number(),
    first_at: z.string().nullable(),
    last_at: z.string().nullable(),
});

const DoorDaySchema = z.object({
    day: z.string(),
    is_today: z.boolean(),
    rows: z.array(DoorRowSchema),
    unknown: z.array(UnknownPersonSchema),
});
export type DoorDay = z.infer<typeof DoorDaySchema>;

const WorkerDaySchema = PresenceSchema.extend({ mark: MarkSchema });
export type WorkerDoorDay = z.infer<typeof WorkerDaySchema>;

const ImportResultSchema = z.object({
    rows: z.number(),
    unknown: z.number(),
    by_name: z.number(),
    ambiguous: z.number(),
    unreadable: z.number(),
    existing: z.number(),
    inserted: z.number(),
    dry_run: z.boolean(),
    message: z.string(),
});
export type DoorImportResult = z.infer<typeof ImportResultSchema>;

const WorkBreakSchema = z.object({
    id: z.number(),
    name: z.string(),
    starts: z.string(),
    ends: z.string(),
    minutes: z.number(),
    days_mask: z.number(),
    days_label: z.string(),
    deducted: z.boolean(),
    valid_from: z.string(),
    retired_on: z.string().nullable(),
    current: z.boolean(),
});
export type WorkBreak = z.infer<typeof WorkBreakSchema>;

const WorkBreaksSchema = z.object({
    today: z.string(),
    breaks: z.array(WorkBreakSchema),
    total_minutes: z.number(),
    deducted_minutes: z.number(),
});
export type WorkBreaks = z.infer<typeof WorkBreaksSchema>;

export interface NewWorkBreak {
    name: string;
    starts: string;
    ends: string;
    days_mask: number;
    deducted: boolean;
}

/** The size the import route refuses at, said before the file crosses the Wi-Fi. */
export const DOOR_IMPORT_MAX_BYTES = 5 * 1024 * 1024;

interface Envelope {
    status: string;
    data: unknown;
}

export const doorApi = {
    /** The «Прохідна» tab for one date: the people, their day, the mark beside, the strangers. */
    getDay: async (day: string): Promise<DoorDay> => {
        const res = await api.get<Envelope>('/api/v1/hik/events/day', { params: { date: day } });
        return validate(DoorDaySchema, res.data, 'hik/events/day');
    },

    /** One person's days for the dossier, newest first. */
    getWorkerDays: async (
        workerId: number,
        dateFrom: string,
        dateTo: string,
    ): Promise<WorkerDoorDay[]> => {
        const res = await api.get<Envelope>(`/api/v1/hik/events/workers/${workerId}/days`, {
            params: { date_from: dateFrom, date_to: dateTo },
        });
        return validate(z.array(WorkerDaySchema), res.data, 'hik/events/worker-days');
    },

    /** «Імпортувати вивантаження порталу»: the dry run counts, the second press writes. */
    importExport: async (file: File, dryRun: boolean): Promise<DoorImportResult> => {
        const res = await api.upload<Envelope>(
            `/api/v1/hik/events/import?dry_run=${dryRun ? 'true' : 'false'}`,
            file,
            {
                field: 'file',
                maxBytes: DOOR_IMPORT_MAX_BYTES,
                tooLarge: 'Файл більший за 5 МБ — вивантажте з порталу коротший період',
            },
        );
        return validate(ImportResultSchema, res.data, 'hik/events/import');
    },

    /** «Завантажити Excel» for a period of at most 92 days. */
    downloadExcel: (dateFrom: string, dateTo: string) =>
        api.download('/api/v1/hik/events/export.xlsx', `Прохідна_${dateFrom}_${dateTo}.xlsx`, {
            params: { date_from: dateFrom, date_to: dateTo },
        }),

    getBreaks: async (): Promise<WorkBreaks> => {
        const res = await api.get<Envelope>('/api/v1/director/work-breaks');
        return validate(WorkBreaksSchema, res.data, 'director/work-breaks');
    },

    addBreak: async (body: NewWorkBreak): Promise<WorkBreaks> => {
        const res = await api.post<Envelope>('/api/v1/director/work-breaks', body);
        return validate(WorkBreaksSchema, res.data, 'director/work-breaks POST');
    },

    /** «Зняти з …»: from today unless a later date is given; nothing is deleted. */
    retireBreak: async (breakId: number, retiredOn?: string): Promise<WorkBreaks> => {
        const res = await api.post<Envelope>(
            `/api/v1/director/work-breaks/${breakId}/retire`,
            retiredOn ? { retired_on: retiredOn } : {},
        );
        return validate(WorkBreaksSchema, res.data, 'director/work-breaks retire');
    },
};
