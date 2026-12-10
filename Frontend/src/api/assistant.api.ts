import { z } from 'zod';

import { api } from '@/api/client';
import { validate } from '@/api/validate';

/**
 * The panel's assistant («ПМ-1a»), `/api/v1/assistant/*`.
 *
 * A question is stored and answered at once with an empty answer row; the
 * answer is made on the server in the background and the screen polls the
 * thread while a row is `pending`. A failed row carries `error_code`, which
 * the screen turns into its sentence (`ANSWER_ERRORS`).
 */

export const AssistantStatusSchema = z.object({
    status: z.string(),
    configured: z.boolean(),
    can_manage: z.boolean(),
});

export const AssistantMessageSchema = z.object({
    id: z.number(),
    role: z.enum(['user', 'assistant']),
    status: z.enum(['pending', 'done', 'failed']),
    text: z.string().nullable(),
    /** What is being read right now («Читаю залишки складу…»); null otherwise. */
    reading: z.string().nullable(),
    error_code: z.string().nullable(),
    created_at: z.string().nullable(),
});

export const AssistantThreadSummarySchema = z.object({
    id: z.number(),
    title: z.string(),
    updated_at: z.string(),
    pending: z.boolean(),
});

export const AssistantThreadSchema = z.object({
    id: z.number(),
    title: z.string(),
    updated_at: z.string(),
    messages: z.array(AssistantMessageSchema),
});

const AskAnswerSchema = z.object({
    status: z.string(),
    thread_id: z.number(),
    question: AssistantMessageSchema,
    answer: AssistantMessageSchema,
});

export const AssistantSettingsSchema = z.object({
    model: z.string(),
    questions_per_day: z.number(),
    monthly_token_budget: z.number(),
    keep_days: z.number(),
    price_per_million: z.number().nullable(),
    updated_at: z.string().nullable(),
    updated_by: z.string().nullable(),
});

export const AssistantCardSchema = z.object({
    configured: z.boolean(),
    settings: AssistantSettingsSchema,
    month: z.object({
        questions: z.number(),
        input_tokens: z.number(),
        output_tokens: z.number(),
        cache_read_tokens: z.number(),
        cache_write_tokens: z.number(),
        billed_tokens: z.number(),
    }),
    /** Only when a price per million is typed; the price's own currency. */
    money: z.number().nullable(),
});

export type AssistantStatus = z.infer<typeof AssistantStatusSchema>;
export type AssistantMessage = z.infer<typeof AssistantMessageSchema>;
export type AssistantThreadSummary = z.infer<typeof AssistantThreadSummarySchema>;
export type AssistantThread = z.infer<typeof AssistantThreadSchema>;
export type AssistantCard = z.infer<typeof AssistantCardSchema>;
export type AssistantSettingsInput = Omit<
    z.infer<typeof AssistantSettingsSchema>,
    'updated_at' | 'updated_by'
>;

const Envelope = <S extends z.ZodType>(data: S) => z.object({ status: z.string(), data });

export const assistantApi = {
    status: async (): Promise<AssistantStatus> => {
        const data = await api.get<unknown>('/api/v1/assistant/status');
        return validate(AssistantStatusSchema, data, 'assistant/status GET');
    },

    threads: async (): Promise<AssistantThreadSummary[]> => {
        const data = await api.get<unknown>('/api/v1/assistant/threads');
        return validate(
            Envelope(z.array(AssistantThreadSummarySchema)),
            data,
            'assistant/threads GET',
        ).data;
    },

    thread: async (threadId: number): Promise<AssistantThread> => {
        const data = await api.get<unknown>(`/api/v1/assistant/threads/${threadId}`);
        return validate(Envelope(AssistantThreadSchema), data, 'assistant/thread GET').data;
    },

    ask: async (text: string, threadId: number | null) => {
        const data = await api.post<unknown>('/api/v1/assistant/questions', {
            text,
            thread_id: threadId,
        });
        return validate(AskAnswerSchema, data, 'assistant/questions POST');
    },

    hide: async (threadId: number): Promise<void> => {
        await api.delete<unknown>(`/api/v1/assistant/threads/${threadId}`);
    },

    settings: async (): Promise<AssistantCard> => {
        const data = await api.get<unknown>('/api/v1/assistant/settings');
        return validate(Envelope(AssistantCardSchema), data, 'assistant/settings GET').data;
    },

    saveSettings: async (input: AssistantSettingsInput): Promise<AssistantCard> => {
        const data = await api.put<unknown>('/api/v1/assistant/settings', input);
        return validate(Envelope(AssistantCardSchema), data, 'assistant/settings PUT').data;
    },
};
