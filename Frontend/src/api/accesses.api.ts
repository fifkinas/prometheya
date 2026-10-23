import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * «Доступи та офбординг» («И-5b», 23.10.2026): the registry of the plant's
 * shared credentials and the checklist the archive opens for a person who
 * leaves.
 *
 * The registry never holds a secret: a name, a kind, who answers for it, who
 * holds it, the date the password was last changed and the NAME of the vault
 * item. The routes are behind `manage_accesses` («Директор», «Програміст»)
 * except two a step's assignee uses without it: closing their own step, and
 * reading a person's checklist (filtered to their own steps on the server).
 */

export const ACCESS_KINDS = ['mailbox', 'service', 'device', 'key', 'site_account'] as const;
export type AccessKind = (typeof ACCESS_KINDS)[number];

export const ACCESS_ROTATIONS = ['api_google', 'manual', 'retrieve'] as const;
export type AccessRotation = (typeof ACCESS_ROTATIONS)[number];

/** A person as the card draws them. Below the stealth gate a hidden one has no id. */
const PersonChipSchema = z.object({
    id: z.number().nullable(),
    full_name: z.string(),
    spec_order: z.number().nullable(),
    archived: z.boolean(),
});
export type PersonChip = z.infer<typeof PersonChipSchema>;

const HolderSchema = z.object({
    holder_id: z.number(),
    granted_at: z.string().nullable(),
    person: PersonChipSchema,
});
export type AccessHolder = z.infer<typeof HolderSchema>;

const AccessSchema = z.object({
    id: z.number(),
    name: z.string(),
    kind: z.enum(ACCESS_KINDS),
    rotation: z.enum(ACCESS_ROTATIONS),
    owner: PersonChipSchema,
    vault_item_hint: z.string().nullable(),
    last_rotated_at: z.string().nullable(),
    notes: z.string().nullable(),
    is_active: z.boolean(),
    created_at: z.string().nullable(),
    holders: z.array(HolderSchema),
});
export type SharedAccess = z.infer<typeof AccessSchema>;

const RegistrySchema = z.object({
    accesses: z.array(AccessSchema),
    /** Everybody working and visible, for the two pickers, in the server's order. */
    people: z.array(PersonChipSchema),
});
export type AccessRegistry = z.infer<typeof RegistrySchema>;

const StepSchema = z.object({
    id: z.number(),
    title: z.string(),
    kind: z.string(),
    status: z.enum(['open', 'done', 'skipped']),
    note: z.string().nullable(),
    due_at: z.string().nullable(),
    done_at: z.string().nullable(),
    overdue: z.boolean(),
    assignee: PersonChipSchema,
    done_by: PersonChipSchema.nullable(),
    /** The server's answer to «may this reader press the two buttons». */
    can_act: z.boolean(),
});
export type OffboardingStep = z.infer<typeof StepSchema>;

const ChecklistSchema = z.object({
    id: z.number(),
    person: PersonChipSchema,
    archived_at: z.string().nullable(),
    status: z.enum(['open', 'done', 'cancelled']),
    closed_at: z.string().nullable(),
    open_steps: z.number(),
    total_steps: z.number(),
    oldest_due: z.string().nullable(),
    steps: z.array(StepSchema),
});
export type OffboardingChecklist = z.infer<typeof ChecklistSchema>;

const StepResultSchema = z.object({
    status: z.enum(['done', 'skipped']),
    checklist_closed: z.boolean(),
});
export type StepResult = z.infer<typeof StepResultSchema>;

export interface NewAccess {
    name: string;
    kind: AccessKind;
    rotation: AccessRotation;
    owner_worker_id: number | null;
    vault_item_hint: string;
    notes: string;
}

interface Envelope {
    status: string;
    data?: unknown;
}

export const accessesApi = {
    getRegistry: async (): Promise<AccessRegistry> => {
        const res = await api.get<Envelope>('/api/v1/accesses');
        return validate(RegistrySchema, res.data, 'accesses');
    },

    createAccess: async (body: NewAccess): Promise<number> => {
        const res = await api.post<Envelope>('/api/v1/accesses', body);
        return validate(z.object({ id: z.number() }), res.data, 'accesses POST').id;
    },

    addHolder: async (accessId: number, workerId: number): Promise<number> => {
        const res = await api.post<Envelope>(`/api/v1/accesses/${accessId}/holders`, {
            worker_id: workerId,
        });
        return validate(z.object({ holder_id: z.number() }), res.data, 'accesses holders POST')
            .holder_id;
    },

    /** «Закрити тримача»: the row gets its end date and stays in the history. */
    closeHolder: async (holderId: number): Promise<void> => {
        await api.post<Envelope>(`/api/v1/accesses/holders/${holderId}/close`);
    },

    /** «Відмічено: пароль змінено» — the date of the change, never the password. */
    markRotated: async (accessId: number): Promise<string> => {
        const res = await api.post<Envelope>(`/api/v1/accesses/${accessId}/rotated`);
        return validate(z.object({ last_rotated_at: z.string() }), res.data, 'accesses rotated')
            .last_rotated_at;
    },

    /** Every open checklist, people in «посада → прізвище → id». */
    getChecklists: async (): Promise<OffboardingChecklist[]> => {
        const res = await api.get<Envelope>('/api/v1/accesses/offboardings');
        return validate(z.array(ChecklistSchema), res.data, 'accesses/offboardings');
    },

    /** One person's checklists, newest first; empty for a reader with no step in them. */
    getWorkerChecklists: async (workerId: number): Promise<OffboardingChecklist[]> => {
        const res = await api.get<Envelope>(`/api/v1/accesses/offboardings/worker/${workerId}`);
        return validate(z.array(ChecklistSchema), res.data, 'accesses/offboardings/worker');
    },

    completeStep: async (stepId: number): Promise<StepResult> => {
        const res = await api.post<Envelope>(`/api/v1/accesses/steps/${stepId}/done`);
        return validate(StepResultSchema, res.data, 'accesses/steps done');
    },

    skipStep: async (stepId: number, note: string): Promise<StepResult> => {
        const res = await api.post<Envelope>(`/api/v1/accesses/steps/${stepId}/skip`, { note });
        return validate(StepResultSchema, res.data, 'accesses/steps skip');
    },
};
