import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { assistantApi, type AssistantCard } from '@/api/assistant.api';
import { assistantKeys } from '@/api/queryKeys';
import {
    Button,
    Card,
    CardHeader,
    Input,
    Select,
    Skeleton,
    Switch,
    useToast,
} from '@/components/ui';

/**
 * «Асистент» on «Система › Стан» («ПМ-1a» D7): the month's questions and
 * tokens, the money only when a price per million is typed, and the five
 * settings. `manage_assistant`, the right its routes check (`SystemTab`
 * draws it only for a holder).
 *
 * The budget counts input, cache writes and output; cache reads are shown
 * beside it and not counted (`services/assistant_settings.py` says why). The
 * money is that count times the typed price: an approximation, since input
 * and output are priced differently, and in whatever currency the price was
 * typed in. Nothing is hard-coded about prices.
 *
 * «ПМ-2b» (P-195.5): the switch «Пошук в інтернеті» (off as shipped), the
 * plant's searches a day, an optional price per 1000 searches that the money
 * line then adds, today's and the month's searches, and how many answers with
 * a search the budget typed here would carry at about 40 000 tokens each (a
 * hypothesis until measured, `docs/assistant.md`).
 *
 * «ПМ-2e» (P-198 D2): «Модель» is a choice from the server's table, and two
 * fields say what everybody else may pick at the composer: «Моделі для всіх»
 * (the card's own model is always among them) and «Найвищий рівень для всіх».
 * The price is the card's model's, so once the month holds answers of other
 * models the money line gives way to a sentence (`MIXED_MODELS`).
 */

export const MIXED_MODELS =
    'Цього місяця відповідали різні моделі: суму дивіться в консолі сервісу.';

const NBSP = ' ';

function grouped(value: number): string {
    return String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

function decimal(value: number): string {
    return value.toFixed(2).replace('.', ',');
}

type Field =
    | 'model'
    | 'topLevel'
    | 'questions'
    | 'budget'
    | 'keep'
    | 'price'
    | 'perDay'
    | 'searchPrice';

/** What one answer with a search reads, by the design's estimate (P-195.1 item 9). */
export const TOKENS_PER_WEB_ANSWER = 40_000;

function money(value: number | null): string {
    return value === null ? '' : String(value).replace('.', ',');
}

function initial(card: AssistantCard): Record<Field, string> {
    const s = card.settings;
    return {
        model: s.model,
        topLevel: s.public_max_effort,
        questions: String(s.questions_per_day),
        budget: String(s.monthly_token_budget),
        keep: String(s.keep_days),
        price: money(s.price_per_million),
        perDay: String(s.web_searches_per_day),
        searchPrice: money(s.price_per_thousand_searches),
    };
}

/** A typed price: null when empty, NaN when it is not a positive number. */
function price(text: string): number | null {
    const plain = text.trim().replace(',', '.');
    if (plain === '') return null;
    const value = Number(plain);
    return value > 0 ? value : Number.NaN;
}

export default function AssistantSettingsCard() {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [typed, setTyped] = useState<Partial<Record<Field, string>>>({});
    const [typedWeb, setTypedWeb] = useState<boolean | null>(null);
    const [typedPublic, setTypedPublic] = useState<string[] | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const { data, isLoading, isError } = useQuery({
        queryKey: assistantKeys.settings(),
        queryFn: assistantApi.settings,
    });

    const save = useMutation({
        mutationFn: assistantApi.saveSettings,
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(assistantKeys.settings(), answer);
            setTyped({});
            setTypedWeb(null);
            setTypedPublic(null);
            toast.success('Налаштування асистента збережено');
        },
        onError: (error: Error) =>
            setFailure(error.message || 'Сервер не зберіг налаштування. Спробуйте ще раз.'),
    });

    const values = data ? { ...initial(data), ...typed } : null;
    const web = typedWeb ?? data?.settings.web_search_enabled ?? false;
    const ticked = typedPublic ?? data?.settings.public_models ?? [];
    const tick = (id: string, on: boolean) =>
        setTypedPublic(on ? [...ticked, id] : ticked.filter((one) => one !== id));
    const whole = (text: string) => (/^\d+$/.test(text.trim()) ? Number(text) : null);
    const budgetNow = (values && whole(values.budget)) ?? data?.settings.monthly_token_budget ?? 0;

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        if (!values) return;
        const questions = whole(values.questions);
        const budget = whole(values.budget);
        const keep = whole(values.keep);
        const perDay = whole(values.perDay);
        if (questions === null || budget === null || keep === null || perDay === null) {
            setFailure('Питання, токени, дні й пошуки: цілі числа, наприклад 40.');
            return;
        }
        const tokenPrice = price(values.price);
        const searchPrice = price(values.searchPrice);
        if (Number.isNaN(tokenPrice) || Number.isNaN(searchPrice)) {
            setFailure('Ціна: додатне число, наприклад 3,5; або залиште поле порожнім.');
            return;
        }
        save.mutate({
            model: values.model,
            // The card's own model is always open to everybody; the list holds the others.
            public_models: ticked.filter((id) => id !== values.model),
            public_max_effort: values.topLevel,
            questions_per_day: questions,
            monthly_token_budget: budget,
            keep_days: keep,
            price_per_million: tokenPrice,
            web_search_enabled: web,
            web_searches_per_day: perDay,
            price_per_thousand_searches: searchPrice,
        });
    };

    const field = (key: Field) => ({
        value: values?.[key] ?? '',
        onChange: (event: { target: { value: string } }) =>
            setTyped((was) => ({ ...was, [key]: event.target.value })),
    });

    return (
        <Card padding="lg">
            <CardHeader title="Асистент" />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати налаштування асистента: сервер не відповів. Оновіть
                    сторінку.
                </p>
            )}

            {data && values && (
                <form onSubmit={submit} className="flex flex-col gap-4">
                    {!data.configured && (
                        <p className="m-0 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                            Асистента не налаштовано: немає ключа API. Розділ «Асистент» бачите лише
                            ви та інші, хто може змінювати систему.
                        </p>
                    )}
                    <p className="m-0 text-sm text-ink">
                        Цього місяця:{' '}
                        <span className="font-semibold tabular-nums">
                            {grouped(data.month.questions)}
                        </span>{' '}
                        питань,{' '}
                        <span className="font-semibold tabular-nums">
                            {grouped(data.month.billed_tokens)}
                        </span>{' '}
                        із {grouped(data.settings.monthly_token_budget)} токенів ліміту (ще{' '}
                        <span className="tabular-nums">
                            {grouped(data.month.cache_read_tokens)}
                        </span>{' '}
                        прочитано з кешу, вони в ліміт не входять). Пошуків в інтернеті сьогодні{' '}
                        <span className="font-semibold tabular-nums">
                            {grouped(data.today_searches)}
                        </span>{' '}
                        із {grouped(data.settings.web_searches_per_day)}, цього місяця{' '}
                        <span className="font-semibold tabular-nums">
                            {grouped(data.month.web_searches)}
                        </span>
                        .
                        {data.mixed_models && data.settings.price_per_million !== null && (
                            <> {MIXED_MODELS}</>
                        )}
                        {data.money !== null && (
                            <>
                                {' '}
                                Приблизно{' '}
                                <span className="font-semibold tabular-nums">
                                    {decimal(data.money)}
                                </span>{' '}
                                у валюті вказаної ціни.
                            </>
                        )}
                    </p>
                    <div className="grid gap-3 sm:max-w-2xl sm:grid-cols-2">
                        <Select
                            label="Модель"
                            options={data.table.models.map((row) => ({
                                value: row.id,
                                label: row.name,
                            }))}
                            {...field('model')}
                        />
                        <Input
                            label="Питань на людину за день"
                            inputMode="numeric"
                            {...field('questions')}
                        />
                        <Input
                            label="Токенів на місяць на весь завод"
                            inputMode="numeric"
                            {...field('budget')}
                        />
                        <Input
                            label="Зберігати розмови, днів"
                            inputMode="numeric"
                            {...field('keep')}
                        />
                        <Input
                            label="Ціна за мільйон токенів"
                            inputMode="decimal"
                            hint="Порожньо: гроші не показуються."
                            {...field('price')}
                        />
                    </div>
                    <div className="grid gap-3 sm:max-w-2xl sm:grid-cols-2">
                        <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
                            <legend className="pl-2 overline">Моделі для всіх</legend>
                            {data.table.models.map((row) => (
                                <label
                                    key={row.id}
                                    className="flex min-h-[44px] items-center gap-2 text-base text-ink"
                                >
                                    <input
                                        type="checkbox"
                                        className="h-5 w-5 accent-accent"
                                        checked={row.id === values.model || ticked.includes(row.id)}
                                        disabled={row.id === values.model}
                                        onChange={(event) => tick(row.id, event.target.checked)}
                                    />
                                    {row.name}
                                </label>
                            ))}
                        </fieldset>
                        <Select
                            label="Найвищий рівень для всіх"
                            hint="Хто налаштовує асистента, вибирає будь-яку модель і рівень."
                            options={data.table.levels.map((row) => ({
                                value: row.id,
                                label: row.name,
                            }))}
                            {...field('topLevel')}
                        />
                    </div>
                    <div className="flex flex-col gap-3 sm:max-w-2xl">
                        <Switch
                            checked={web}
                            onChange={setTypedWeb}
                            label="Пошук в інтернеті"
                            description="Питання з «В інтернеті» бачить і пошуковий сервіс; кожен пошук оплачується окремо."
                        />
                        <div className="grid gap-3 sm:grid-cols-2">
                            <Input
                                label="Пошуків на день, увесь завод"
                                inputMode="numeric"
                                hint="Від 1 до 500; одна відповідь шукає до 3 разів."
                                {...field('perDay')}
                            />
                            <Input
                                label="Ціна за 1000 пошуків"
                                inputMode="decimal"
                                hint="Порожньо: пошуки до грошей не додаються."
                                {...field('searchPrice')}
                            />
                        </div>
                        <p className="m-0 text-sm text-ink-muted">
                            Відповідь із пошуком читає близько 40 000 токенів: місячного бюджету
                            вистачить приблизно на{' '}
                            {grouped(Math.floor(budgetNow / TOKENS_PER_WEB_ANSWER))} таких
                            відповідей.
                        </p>
                    </div>
                    {failure && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {failure}
                        </p>
                    )}
                    <div>
                        <Button
                            type="submit"
                            isLoading={save.isPending}
                            disabled={
                                Object.keys(typed).length === 0 &&
                                typedWeb === null &&
                                typedPublic === null
                            }
                        >
                            Зберегти налаштування
                        </Button>
                    </div>
                </form>
            )}
        </Card>
    );
}
