import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, Scale } from 'lucide-react';

import { directorApi, type HoursRule, type MergeSettings } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Skeleton, useToast } from '@/components/ui';
import { findAbsenceReason } from '@/features/control-panel/sections/director.utils';

/**
 * «Правила злиття явки» — how a day two foremen marked differently is paid
 * («Р-22», owner #32, 20.09.2026).
 *
 * Both halves used to be code: the smaller figure paid, and the most recently
 * submitted statement chose an absence's reason. The owner fixed the order of
 * the reasons and asked for the rule as a setting. Every export, the payments
 * grid, the cabinet and the live board read the one row this card writes, so
 * the dossier's «У звіт піде» and the evening file cannot disagree.
 *
 * The order is moved with two buttons per row rather than dragged: four rows
 * do not need a drag library, and a button is reachable from the keyboard and
 * from a phone without a long-press. «Зберегти» stays disabled until something
 * moved — the retention card's rule.
 */

interface Draft {
    hours_rule: HoursRule;
    absence_order: string[];
}

const HOURS_OPTIONS: readonly { value: HoursRule; label: string; meaning: string }[] = [
    {
        value: 'lowest',
        label: 'Менше',
        meaning:
            'Платиться менша цифра. Відсутність - це нуль годин, тому одна відмітка «відсутній» перекриває будь-яку присутність.',
    },
    {
        value: 'highest',
        label: 'Більше',
        meaning: 'Платиться більша цифра. Будь-яка відмітка «присутній» перекриває відсутність.',
    },
];

const draftOf = (settings: MergeSettings): Draft => ({
    hours_rule: settings.hours_rule,
    absence_order: [...settings.absence_order],
});

const sameOrder = (a: string[], b: string[]) =>
    a.length === b.length && a.every((code, i) => code === b[i]);

export default function MergeRulesPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const { data, isLoading, isError } = useQuery({
        queryKey: directorKeys.mergeSettings(),
        queryFn: directorApi.getMergeSettings,
    });

    // Null until somebody changes something; what is on screen is the
    // server's answer until then, and again after a save.
    const [draft, setDraft] = useState<Draft | null>(null);

    const save = useMutation({
        mutationFn: (patch: Parameters<typeof directorApi.saveMergeSettings>[0]) =>
            directorApi.saveMergeSettings(patch),
        onSuccess: (answer) => {
            setDraft(null);
            queryClient.setQueryData(directorKeys.mergeSettings(), answer);
            // The live board's «У звіт піде» and the payments grid are
            // settled by this rule; neither may keep yesterday's answer.
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            toast.success(
                answer.changed
                    ? 'Правила злиття явки збережено'
                    : 'Правила злиття явки не змінилися',
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти правила злиття явки', 6000),
    });

    const saved = data ? draftOf(data) : null;
    const shown = draft ?? saved;

    const hoursMoved = !!shown && !!saved && shown.hours_rule !== saved.hours_rule;
    const orderMoved = !!shown && !!saved && !sameOrder(shown.absence_order, saved.absence_order);

    const move = (from: number, to: number) => {
        if (!shown) return;
        const order = [...shown.absence_order];
        const [code] = order.splice(from, 1);
        if (code === undefined) return;
        order.splice(to, 0, code);
        setDraft({ ...shown, absence_order: order });
    };

    const meaning = HOURS_OPTIONS.find((o) => o.value === shown?.hours_rule)?.meaning;

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Scale size={16} aria-hidden="true" />
                        Правила злиття явки
                    </span>
                }
                subtitle="Як рахується день, який бригадири відмітили по-різному"
                action={
                    <Button
                        variant="success"
                        size="sm"
                        disabled={!hoursMoved && !orderMoved}
                        isLoading={save.isPending}
                        onClick={() => {
                            if (!shown) return;
                            // Only the half that moved: a browser open since
                            // the morning must not write back the other one.
                            save.mutate({
                                ...(hoursMoved ? { hours_rule: shown.hours_rule } : {}),
                                ...(orderMoved ? { absence_order: shown.absence_order } : {}),
                            });
                        }}
                    >
                        Зберегти
                    </Button>
                }
            />

            {isLoading && <Skeleton lines={4} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати правила злиття явки: сервер не відповів. Оновіть сторінку.
                </p>
            )}

            {shown && (
                <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
                    <section className="flex flex-col gap-3">
                        <div>
                            <h3 className="m-0 text-sm font-semibold text-ink">
                                Години при розбіжності
                            </h3>
                            <p className="m-0 mt-0.5 text-xs text-ink-muted">{meaning}</p>
                        </div>
                        <div
                            role="radiogroup"
                            aria-label="Години при розбіжності"
                            className="inline-flex gap-1 self-start rounded-md border border-line bg-surface p-1"
                        >
                            {HOURS_OPTIONS.map((option) => {
                                const selected = shown.hours_rule === option.value;
                                return (
                                    <button
                                        key={option.value}
                                        type="button"
                                        role="radio"
                                        aria-checked={selected}
                                        onClick={() =>
                                            setDraft({ ...shown, hours_rule: option.value })
                                        }
                                        className={[
                                            'rounded-sm px-4 py-2 text-sm font-semibold transition-colors',
                                            selected
                                                ? 'bg-accent/10 text-accent-text ring-1 ring-accent ring-inset'
                                                : 'text-ink-muted hover:bg-surface-hover hover:text-ink',
                                        ].join(' ')}
                                    >
                                        {option.label}
                                    </button>
                                );
                            })}
                        </div>
                    </section>

                    <section className="flex flex-col gap-3">
                        <div>
                            <h3 className="m-0 text-sm font-semibold text-ink">
                                Порядок причин відсутності
                            </h3>
                            <p className="m-0 mt-0.5 text-xs text-ink-muted">
                                Якщо людину відмітили відсутньою з різних причин, у звіт піде та, що
                                вище.
                            </p>
                        </div>
                        <ol className="m-0 flex list-none flex-col gap-1 p-0">
                            {shown.absence_order.map((code, index) => {
                                const label = findAbsenceReason(code)?.label ?? code;
                                return (
                                    <li
                                        key={code}
                                        className="flex items-center gap-2 rounded-md border border-line bg-surface-raised px-3 py-1.5"
                                    >
                                        <span className="w-5 text-sm text-ink-muted tabular-nums">
                                            {index + 1}
                                        </span>
                                        <span className="min-w-0 flex-1 text-sm font-medium text-ink">
                                            {label}
                                        </span>
                                        <button
                                            type="button"
                                            aria-label={`Підняти «${label}»`}
                                            disabled={index === 0}
                                            onClick={() => move(index, index - 1)}
                                            className="flex h-9 w-9 items-center justify-center rounded-sm text-ink-muted hover:bg-surface-hover hover:text-ink disabled:opacity-30"
                                        >
                                            <ArrowUp size={16} aria-hidden="true" />
                                        </button>
                                        <button
                                            type="button"
                                            aria-label={`Опустити «${label}»`}
                                            disabled={index === shown.absence_order.length - 1}
                                            onClick={() => move(index, index + 1)}
                                            className="flex h-9 w-9 items-center justify-center rounded-sm text-ink-muted hover:bg-surface-hover hover:text-ink disabled:opacity-30"
                                        >
                                            <ArrowDown size={16} aria-hidden="true" />
                                        </button>
                                    </li>
                                );
                            })}
                        </ol>
                    </section>

                    <p className="m-0 rounded-lg border border-line bg-surface-raised/40 px-4 py-3 text-sm text-ink-muted md:col-span-2">
                        Явка, закріплена кнопкою «Перезаписати явку в усіх бригадирів», стоїть вище
                        за ці правила: день платиться так, як його закріпили.
                    </p>
                </div>
            )}
        </Card>
    );
}
