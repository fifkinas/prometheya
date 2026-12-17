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
 *
 * «ПМ-2b»: a question carries `source` («Де шукати»: the panel or the
 * internet); an answer made with the search carries the pages it cites,
 * `sources`, taken by the server from the API's citation objects.
 *
 * «ПМ-3» (P-214): a question names one of three presets and nothing else;
 * the server turns it into a model and a level. The status carries each
 * preset's price and time lines (the medians of its last answers), and an
 * answer says its preset, how long it took and what it cost (`cost_usd`).
 * An answer made before the presets keeps its pair line (`made_with`).
 */

export const AssistantPresetSchema = z.object({
    id: z.string(),
    name: z.string(),
    /** The model the preset runs on now; null while its family has none. */
    model: z.string().nullable(),
    answers: z.number(),
    /** The median price of its last 20 answers, from the third answer on. */
    median_usd: z.number().nullable(),
    median_seconds: z.number().nullable(),
    /** How many times dearer than «Повсякденні задачі», from 2 up. */
    times: z.number().nullable(),
    limit_seconds: z.number(),
    /** Refused right now: the month's money, or no model for the family. */
    stopped: z.boolean(),
});

export const AssistantStatusSchema = z.object({
    status: z.string(),
    configured: z.boolean(),
    can_manage: z.boolean(),
    /** «Пошук в інтернеті» is on: the screen offers «Де шукати». */
    web_search: z.boolean(),
    presets: z.array(AssistantPresetSchema),
    default_preset: z.string(),
});

export const AssistantSourceSchema = z.enum(['panel', 'web']);

export const AssistantPageSchema = z.object({ title: z.string(), url: z.string() });

export const AssistantMessageSchema = z.object({
    id: z.number(),
    role: z.enum(['user', 'assistant']),
    status: z.enum(['pending', 'done', 'failed']),
    text: z.string().nullable(),
    /** What is being read right now («Читаю залишки складу…»); null otherwise. */
    reading: z.string().nullable(),
    error_code: z.string().nullable(),
    /** A question's «Де шукати»; null on answers and on questions asked before it. */
    source: AssistantSourceSchema.nullable(),
    /** The pages a web answer cites, one to eight; null otherwise. */
    sources: z.array(AssistantPageSchema).nullable(),
    web_searches: z.number(),
    /** «Opus 5.5 · високий» under an answer made before the presets; null otherwise. */
    made_with: z.string().nullable(),
    /** «ПМ-3»: the preset an answer was asked with; null on a question and an older answer. */
    preset: z.string().nullable(),
    preset_name: z.string().nullable(),
    /** What the answer cost in dollars; null while it is made or when no price is known. */
    cost_usd: z.number().nullable(),
    /** How long the person waited, in whole seconds; null until it is answered. */
    seconds: z.number().nullable(),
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
    /** «Ліміт на місяць, $» for the whole plant. */
    monthly_usd_limit: z.number(),
    questions_per_day: z.number(),
    /** «Найскладніших задач за день», per person. */
    hardest_per_day: z.number(),
    keep_days: z.number(),
    updated_at: z.string().nullable(),
    updated_by: z.string().nullable(),
    web_search_enabled: z.boolean(),
    web_searches_per_day: z.number(),
});

const PricesSchema = z.object({
    input: z.number(),
    output: z.number(),
    cache_write: z.number(),
    cache_read: z.number(),
});

/** «ПМ-3d»: a newer model of a preset's family, waiting for «Перевірити і перейти». */
export const AssistantCandidateSchema = z.object({
    id: z.string(),
    name: z.string(),
    family: z.string(),
    preset: z.string().nullable(),
    preset_name: z.string().nullable(),
    /** The name of the model the preset runs on now. */
    current: z.string(),
    released_at: z.string().nullable(),
    trial_at: z.string().nullable(),
    /** Why the last trial did not move the preset; null before a trial. */
    trial_error: z.string().nullable(),
    /** The row's own prices, else the current model's, to confirm. */
    prices: PricesSchema,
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
        web_searches: z.number(),
        /** The month's dollars, what «Ліміт на місяць» is checked against. */
        cost_usd: z.number(),
    }),
    /** The plant's internet searches today, what «Пошуків на день» is checked against. */
    today_searches: z.number(),
    /** The three rows: the preset, its model now, this month's answers and money. */
    presets: z.array(
        z.object({
            id: z.string(),
            name: z.string(),
            model: z.string().nullable(),
            answers: z.number(),
            usd: z.number(),
        }),
    ),
    candidates: z.array(AssistantCandidateSchema),
});

const SwitchAnswerSchema = z.object({
    status: z.string(),
    switched: z.boolean(),
    message: z.string(),
    data: AssistantCardSchema,
});

export type AssistantStatus = z.infer<typeof AssistantStatusSchema>;
export type AssistantMessage = z.infer<typeof AssistantMessageSchema>;
export type AssistantThreadSummary = z.infer<typeof AssistantThreadSummarySchema>;
export type AssistantThread = z.infer<typeof AssistantThreadSchema>;
export type AssistantCard = z.infer<typeof AssistantCardSchema>;
export type AssistantSource = z.infer<typeof AssistantSourceSchema>;
export type AssistantPage = z.infer<typeof AssistantPageSchema>;
export type AssistantPreset = z.infer<typeof AssistantPresetSchema>;
export type AssistantCandidate = z.infer<typeof AssistantCandidateSchema>;
export type AssistantPrices = z.infer<typeof PricesSchema>;
export type AssistantSwitchAnswer = z.infer<typeof SwitchAnswerSchema>;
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

    /** `preset` is the composer's choice; the server alone turns it into a model. */
    ask: async (
        text: string,
        threadId: number | null,
        source: AssistantSource,
        preset: string,
    ) => {
        const data = await api.post<unknown>('/api/v1/assistant/questions', {
            text,
            thread_id: threadId,
            source,
            preset,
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

    /** «Перевірити і перейти»: the confirmed prices, one trial, the preset moved if answered. */
    switchModel: async (
        modelId: string,
        prices: AssistantPrices,
    ): Promise<AssistantSwitchAnswer> => {
        const data = await api.post<unknown>(
            `/api/v1/assistant/models/${encodeURIComponent(modelId)}/switch`,
            prices,
        );
        return validate(SwitchAnswerSchema, data, 'assistant/models/switch POST');
    },
};
