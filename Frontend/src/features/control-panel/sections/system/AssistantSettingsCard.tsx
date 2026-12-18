import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    assistantApi,
    type AssistantCandidate,
    type AssistantCard,
    type AssistantPrices,
    type AssistantSettingsInput,
} from '@/api/assistant.api';
import { assistantKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, Switch, useToast } from '@/components/ui';
import { usd } from '@/features/assistant/presets';

/**
 * «Асистент» on «Система › Стан» (`manage_assistant`, the right its routes
 * check; `SystemTab` draws it only for a holder).
 *
 * «ПМ-3» A9 (plan P-214): three rows, one per preset (the model it runs on
 * now, this month's answers and money), the month in dollars against
 * «Ліміт на місяць, $», then the settings: the limit, questions a person a
 * day, «Найскладніших задач за день», how long conversations are kept, and
 * «ПМ-2b»'s internet search with its daily cap. «Ціна за мільйон», «Модель»,
 * «Моделі для всіх» and «Найвищий рівень» are gone with «ПМ-2e»'s pickers.
 *
 * «ПМ-3d» A4: a newer model of a preset's family, found by the morning's
 * check, stands above the settings with the prices of the current model to
 * confirm and «Перевірити і перейти»: one trial question, and the preset
 * moves only if it was answered; otherwise the server's sentence says why.
 */

type Field = 'limit' | 'questions' | 'hardest' | 'keep' | 'perDay';

const NBSP = ' ';

function grouped(value: number): string {
    return String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

/** The limit as the picture says it: «$60», or «$75,50» with cents. */
function limitText(value: number): string {
    return Number.isInteger(value) ? `$${grouped(value)}` : usd(value);
}

/** «60», «60,5»: the limit as typed, with the Ukrainian comma. */
function typedMoney(value: number): string {
    return String(value).replace('.', ',');
}

function initial(card: AssistantCard): Record<Field, string> {
    const s = card.settings;
    return {
        limit: typedMoney(s.monthly_usd_limit),
        questions: String(s.questions_per_day),
        hardest: String(s.hardest_per_day),
        keep: String(s.keep_days),
        perDay: String(s.web_searches_per_day),
    };
}

/** A typed amount: a number with a comma or a point, NaN otherwise. */
function amount(text: string): number {
    const plain = text.trim().replace(',', '.');
    return /^\d+(\.\d+)?$/.test(plain) ? Number(plain) : Number.NaN;
}

const PRICE_FIELDS: { key: keyof AssistantPrices; label: string }[] = [
    { key: 'input', label: 'Вхід' },
    { key: 'output', label: 'Вихід' },
    { key: 'cache_read', label: 'Кеш: читання' },
    { key: 'cache_write', label: 'Кеш: запис' },
];

interface CandidateProps {
    candidate: AssistantCandidate;
    /** The preset moved: the box leaves with the redrawn card, the card says so. */
    onSwitched: (message: string) => void;
}

function Candidate({ candidate, onSwitched }: CandidateProps) {
    const queryClient = useQueryClient();
    const [typed, setTyped] = useState<Partial<Record<keyof AssistantPrices, string>>>({});
    const [failure, setFailure] = useState<string | null>(null);
    const preset = candidate.preset_name ?? candidate.family;

    const trial = useMutation({
        mutationFn: (prices: AssistantPrices) => assistantApi.switchModel(candidate.id, prices),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(assistantKeys.settings(), answer.data);
            void queryClient.invalidateQueries({ queryKey: assistantKeys.status() });
            if (answer.switched) onSwitched(answer.message);
            else setFailure(answer.message);
        },
        onError: (error: Error) =>
            setFailure(error.message || 'Сервер не прийняв перевірку. Спробуйте ще раз.'),
    });

    const value = (key: keyof AssistantPrices) => typed[key] ?? typedMoney(candidate.prices[key]);

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        const prices = {
            input: amount(value('input')),
            output: amount(value('output')),
            cache_read: amount(value('cache_read')),
            cache_write: amount(value('cache_write')),
        };
        if (Object.values(prices).some((one) => Number.isNaN(one))) {
            setFailure('Ціни: числа, наприклад 4 або 0,20.');
            return;
        }
        trial.mutate(prices);
    };

    const failed = failure ?? candidate.trial_error;

    return (
        <form
            onSubmit={submit}
            className="flex flex-col gap-3 rounded-lg border border-line px-4 py-4"
            aria-label={`Вийшла новіша модель: ${candidate.name}`}
        >
            <h3 className="m-0 text-base font-semibold text-ink">
                Вийшла новіша модель: {candidate.name}
            </h3>
            <p className="m-0 text-sm text-ink-muted">
                Ціни сервіс не повідомляє: вони заповнені з {candidate.current}, звірте їх. Після
                натискання піде один пробний запит. «{preset}» перейдуть на нову модель, лише якщо
                вона відповість; інакше лишиться {candidate.current}, і тут буде сказано чому.
            </p>
            <p className="m-0 text-sm font-semibold text-ink">
                Ціна нової моделі, $ за мільйон токенів
            </p>
            <div className="grid gap-3 sm:grid-cols-4">
                {PRICE_FIELDS.map((field) => (
                    <Input
                        key={field.key}
                        label={field.label}
                        inputMode="decimal"
                        value={value(field.key)}
                        onChange={(event) =>
                            setTyped((was) => ({ ...was, [field.key]: event.target.value }))
                        }
                    />
                ))}
            </div>
            {failed && (
                <p role="alert" className="m-0 text-sm text-danger">
                    {failed}
                </p>
            )}
            <div>
                <Button type="submit" isLoading={trial.isPending}>
                    Перевірити і перейти
                </Button>
            </div>
        </form>
    );
}

export default function AssistantSettingsCard() {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [typed, setTyped] = useState<Partial<Record<Field, string>>>({});
    const [typedWeb, setTypedWeb] = useState<boolean | null>(null);
    const [failure, setFailure] = useState<string | null>(null);
    const [switched, setSwitched] = useState<string | null>(null);

    const { data, isLoading, isError } = useQuery({
        queryKey: assistantKeys.settings(),
        queryFn: assistantApi.settings,
    });

    const save = useMutation({
        mutationFn: (input: AssistantSettingsInput) => assistantApi.saveSettings(input),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(assistantKeys.settings(), answer);
            // A new limit may stop or free a preset at the composer.
            void queryClient.invalidateQueries({ queryKey: assistantKeys.status() });
            setTyped({});
            setTypedWeb(null);
            toast.success('Налаштування асистента збережено');
        },
        onError: (error: Error) =>
            setFailure(error.message || 'Сервер не зберіг налаштування. Спробуйте ще раз.'),
    });

    const values = data ? { ...initial(data), ...typed } : null;
    const web = typedWeb ?? data?.settings.web_search_enabled ?? false;
    const whole = (text: string) => (/^\d+$/.test(text.trim()) ? Number(text) : null);

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        if (!values) return;
        const limit = amount(values.limit);
        const questions = whole(values.questions);
        const hardest = whole(values.hardest);
        const keep = whole(values.keep);
        const perDay = whole(values.perDay);
        if (Number.isNaN(limit)) {
            setFailure('Ліміт на місяць: сума в доларах, наприклад 60 або 75,5.');
            return;
        }
        if (questions === null || hardest === null || keep === null || perDay === null) {
            setFailure('Питання, задачі, дні й пошуки: цілі числа, наприклад 40.');
            return;
        }
        save.mutate({
            monthly_usd_limit: limit,
            questions_per_day: questions,
            hardest_per_day: hardest,
            keep_days: keep,
            web_search_enabled: web,
            web_searches_per_day: perDay,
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
                <div className="flex flex-col gap-4">
                    {!data.configured && (
                        <p className="m-0 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                            Асистента не налаштовано: немає ключа API. Розділ «Асистент» бачите лише
                            ви та інші, хто може змінювати систему.
                        </p>
                    )}
                    <div className="overflow-x-auto">
                        <table className="w-full min-w-[32rem] border-collapse text-sm sm:max-w-4xl">
                            <thead>
                                <tr className="border-b border-line text-left text-ink-muted">
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Набір
                                    </th>
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Модель зараз
                                    </th>
                                    <th scope="col" className="py-2 pr-4 text-right font-semibold">
                                        Відповідей цього місяця
                                    </th>
                                    <th scope="col" className="py-2 text-right font-semibold">
                                        Витрачено
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                {data.presets.map((preset) => (
                                    <tr key={preset.id} className="border-b border-line">
                                        <th
                                            scope="row"
                                            className="py-2 pr-4 text-left font-semibold text-ink"
                                        >
                                            {preset.name}
                                        </th>
                                        <td className="py-2 pr-4 text-ink">
                                            {preset.model ?? 'не вибрано'}
                                        </td>
                                        <td className="py-2 pr-4 text-right tabular-nums text-ink">
                                            {grouped(preset.answers)}
                                        </td>
                                        <td className="py-2 text-right tabular-nums text-ink">
                                            {usd(preset.usd)}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                    <p className="m-0 text-sm text-ink">
                        Цього місяця:{' '}
                        <span className="font-semibold tabular-nums">
                            {usd(data.month.cost_usd)}
                        </span>{' '}
                        з {limitText(data.settings.monthly_usd_limit)}. Пошуків в інтернеті сьогодні{' '}
                        <span className="tabular-nums">{grouped(data.today_searches)}</span> із{' '}
                        {grouped(data.settings.web_searches_per_day)}.
                    </p>

                    {switched && (
                        <p role="status" className="m-0 text-sm text-ink">
                            {switched}
                        </p>
                    )}
                    {data.candidates.map((candidate) => (
                        <Candidate
                            key={candidate.id}
                            candidate={candidate}
                            onSwitched={setSwitched}
                        />
                    ))}

                    <form onSubmit={submit} className="flex flex-col gap-4">
                        <div className="grid gap-3 sm:max-w-2xl sm:grid-cols-2">
                            <Input
                                label="Ліміт на місяць, $"
                                inputMode="decimal"
                                hint="На 80 % прийде повідомлення в Telegram. На 100 % зупиняться «Інженерні рішення» і «Найскладніші задачі»; «Повсякденні задачі» працюють до 120 %."
                                {...field('limit')}
                            />
                            <Input
                                label="Питань на людину за день"
                                inputMode="numeric"
                                {...field('questions')}
                            />
                            <Input
                                label="Найскладніших задач за день"
                                inputMode="numeric"
                                hint="На одну людину."
                                {...field('hardest')}
                            />
                            <Input
                                label="Зберігати розмови, днів"
                                inputMode="numeric"
                                {...field('keep')}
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
                            </div>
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
                                disabled={Object.keys(typed).length === 0 && typedWeb === null}
                            >
                                Зберегти налаштування
                            </Button>
                        </div>
                    </form>
                </div>
            )}
        </Card>
    );
}
