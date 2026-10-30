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
 *
 * «И-5c» (24.10.2026): a Workspace access names its Google account, an access
 * can be edited, and a shared mailbox's step can be closed by Google itself —
 * the new password returned once by `rotate`, never stored or cached anywhere
 * here. «И-5c-fix»: the leaver's own account is a hand step; the server sends
 * its address, who last changed it and the admin-console link
 * (`google_account`), and nothing suspends it automatically any more.
 *
 * «И-5f» (30.10.2026, decision «В-45» ★ a): a shared mailbox is rotated by hand.
 * Its step carries `mailbox` (the address, the console link, the vault item);
 * `mailboxPassword` returns a generated password once and nothing keeps it;
 * «Пароль змінено» is `completeStep`, which records when, by whom and `manual`.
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
    /** The Google account an `api_google` rotation acts on; required there. */
    account_address: z.string().nullable(),
    last_rotated_at: z.string().nullable(),
    /** «И-5f»: who changed the password last; null before anybody was recorded. */
    last_rotated_by: PersonChipSchema.nullable(),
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
    /** Whether the Workspace key is in place, and the company's domain (the admin's). */
    workspace: z.object({ ready: z.boolean(), domain: z.string().nullable() }),
});
export type AccessRegistry = z.infer<typeof RegistrySchema>;

const GoogleAccountSchema = z.object({
    address: z.string(),
    /** The admin console's search for this address. */
    console_url: z.string(),
    /** Who last changed the address on the person's card, from the journal; null if nobody did. */
    changed_by: z.string().nullable(),
    changed_at: z.string().nullable(),
});
export type GoogleAccount = z.infer<typeof GoogleAccountSchema>;

/** «И-5f»: a shared mailbox's hand rotation, on its open step only. */
const MailboxSchema = z.object({
    /** Null when the access names no address: the link opens the users list. */
    address: z.string().nullable(),
    console_url: z.string(),
    vault_item_hint: z.string().nullable(),
});
export type MailboxRotation = z.infer<typeof MailboxSchema>;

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
    access_id: z.number().nullable(),
    /** The Google account the step names. */
    account: z.string().nullable(),
    /** The automatic button the server offers: only with the key and the right. */
    auto: z.enum(['rotate']).nullable(),
    /** «И-5c-fix»: the leaver's own account on a `google` hand step; null elsewhere. */
    google_account: GoogleAccountSchema.nullable(),
    mailbox: MailboxSchema.nullable(),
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

const RotationResultSchema = z.object({
    password: z.string().min(1),
    signed_out: z.boolean(),
    step_closed: z.boolean(),
    checklist_closed: z.boolean(),
    last_rotated_at: z.string(),
});
export type RotationResult = z.infer<typeof RotationResultSchema>;

export interface NewAccess {
    name: string;
    kind: AccessKind;
    rotation: AccessRotation;
    account_address: string;
    owner_worker_id: number | null;
    vault_item_hint: string;
    notes: string;
}

/** «Змінити»: only the fields that differ from the row are sent. */
export type AccessChanges = Partial<NewAccess>;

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

    updateAccess: async (accessId: number, changes: AccessChanges): Promise<string[]> => {
        const res = await api.patch<Envelope>(`/api/v1/accesses/${accessId}`, changes);
        return validate(z.object({ changed: z.array(z.string()) }), res.data, 'accesses PATCH')
            .changed;
    },

    /**
     * «Змінити автоматично» from the leaver's step: the new password, this once.
     * The caller shows it and forgets it; nothing here keeps it.
     */
    rotate: async (accessId: number, stepId: number): Promise<RotationResult> => {
        const res = await api.post<Envelope>(`/api/v1/accesses/${accessId}/rotate`, {
            step_id: stepId,
        });
        return validate(RotationResultSchema, res.data, 'accesses rotate');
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

    /**
     * «Згенерувати пароль» on a shared mailbox's step: 20 characters, this once.
     * The caller shows it and forgets it; nothing here keeps it.
     */
    mailboxPassword: async (stepId: number): Promise<string> => {
        const res = await api.post<Envelope>(`/api/v1/accesses/steps/${stepId}/password`);
        return validate(z.object({ password: z.string().min(1) }), res.data, 'accesses password')
            .password;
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
