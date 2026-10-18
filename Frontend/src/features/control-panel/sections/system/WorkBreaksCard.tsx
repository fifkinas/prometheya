import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Coffee } from 'lucide-react';

import { doorApi, type NewWorkBreak, type WorkBreak, type WorkBreaks } from '@/api/door.api';
import { doorKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Skeleton, Switch, useToast } from '@/components/ui';
import { duration } from '@/features/control-panel/sections/door/doorLine';
import { breakLine } from './breakLine';

/**
 * «Перерви на заводі» («ХК-7», 18.10.2026): the plant's breaks as dated rows.
 *
 * The door's net time subtracts the breaks in force on that day, so a break is
 * never edited in place: «Зняти з …» closes it from today and a new row starts
 * from today. The days already computed keep the breaks they were computed
 * with — the server refuses anything dated in the past.
 *
 * «Зняти з …» asks nothing: it is reversible by adding the same break again,
 * and the row it closes stays listed under «Колишні перерви».
 */

const DAYS: readonly string[] = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'нд'];
const EVERY_DAY = 127;

const EMPTY: NewWorkBreak = {
    name: '',
    starts: '',
    ends: '',
    days_mask: EVERY_DAY,
    deducted: true,
};

const dottedDate = (iso: string) => iso.split('-').reverse().join('.');

export default function WorkBreaksCard() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [draft, setDraft] = useState<NewWorkBreak>(EMPTY);
    const [showRetired, setShowRetired] = useState(false);

    const { data, isLoading, isError } = useQuery({
        queryKey: doorKeys.breaks(),
        queryFn: doorApi.getBreaks,
    });

    const settle = (answer: WorkBreaks) => {
        queryClient.setQueryData(doorKeys.breaks(), answer);
        // Today's door figures were recomputed against the new list.
        void queryClient.invalidateQueries({ queryKey: doorKeys.all });
    };

    const add = useMutation({
        mutationFn: (body: NewWorkBreak) => doorApi.addBreak(body),
        onSuccess: (answer, body) => {
            settle(answer);
            setDraft(EMPTY);
            toast.success(`Перерву ${body.starts}–${body.ends} «${body.name}» додано з сьогодні`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося додати перерву', 6000),
    });

    const retire = useMutation({
        mutationFn: (row: WorkBreak) => doorApi.retireBreak(row.id),
        onSuccess: (answer, row) => {
            settle(answer);
            toast.success(`Перерву «${row.name}» знято з ${dottedDate(answer.today)}`);
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зняти перерву', 6000),
    });

    const toggleDay = (bit: number) =>
        setDraft((d) => ({ ...d, days_mask: d.days_mask ^ (1 << bit) }));

    const current = (data?.breaks ?? [])
        .filter((row) => row.current)
        .sort((a, b) => a.starts.localeCompare(b.starts));
    const retired = (data?.breaks ?? []).filter((row) => !row.current);

    const missing = !draft.name.trim()
        ? 'Вкажіть назву перерви'
        : !draft.starts || !draft.ends
          ? 'Вкажіть, з котрої до котрої години'
          : draft.ends <= draft.starts
            ? 'Кінець перерви має бути пізніше за початок'
            : draft.days_mask === 0
              ? 'Оберіть хоча б один день тижня'
              : null;

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Coffee size={16} aria-hidden="true" />
                        Перерви на заводі
                    </span>
                }
                subtitle="Прохідна віднімає ці перерви, коли рахує час на заводі «чисто»"
            />

            {isLoading && <Skeleton lines={4} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати перерви заводу: сервер не відповів. Оновіть сторінку.
                </p>
            )}

            {data && (
                <div className="flex flex-col gap-4">
                    {current.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            Перерв немає: прохідна рахує весь час між входом і виходом.
                        </p>
                    ) : (
                        <ul className="m-0 flex list-none flex-col gap-1 p-0">
                            {current.map((row) => (
                                <li
                                    key={row.id}
                                    className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-surface-raised px-3 py-1.5"
                                >
                                    <span className="min-w-0 flex-1 text-sm text-ink tabular-nums">
                                        {breakLine(row)}
                                        {row.valid_from > data.today && (
                                            <span className="text-ink-muted">
                                                {' '}
                                                (з {dottedDate(row.valid_from)})
                                            </span>
                                        )}
                                    </span>
                                    {row.retired_on ? (
                                        <span className="text-xs text-ink-muted">
                                            знято з {dottedDate(row.retired_on)}
                                        </span>
                                    ) : (
                                        <Button
                                            variant="secondary"
                                            size="sm"
                                            isLoading={
                                                retire.isPending && retire.variables?.id === row.id
                                            }
                                            onClick={() => retire.mutate(row)}
                                        >
                                            Зняти з {dottedDate(data.today)}
                                        </Button>
                                    )}
                                </li>
                            ))}
                        </ul>
                    )}

                    <p className="m-0 text-sm font-semibold text-ink">
                        Перерв на день: {duration(data.total_minutes)}, з них віднімається{' '}
                        {duration(data.deducted_minutes)}
                    </p>

                    <form
                        className="flex flex-col gap-3 rounded-lg border border-line p-4"
                        onSubmit={(e) => {
                            e.preventDefault();
                            if (missing) return;
                            add.mutate({ ...draft, name: draft.name.trim() });
                        }}
                    >
                        <h3 className="m-0 text-sm font-semibold text-ink">Додати перерву</h3>
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[2fr_1fr_1fr]">
                            <Input
                                label="Назва"
                                value={draft.name}
                                maxLength={40}
                                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                            />
                            <Input
                                label="З"
                                type="time"
                                value={draft.starts}
                                onChange={(e) => setDraft({ ...draft, starts: e.target.value })}
                            />
                            <Input
                                label="До"
                                type="time"
                                value={draft.ends}
                                onChange={(e) => setDraft({ ...draft, ends: e.target.value })}
                            />
                        </div>
                        <div
                            role="group"
                            aria-label="Дні тижня"
                            className="inline-flex flex-wrap gap-1 self-start rounded-md border border-line bg-surface p-1"
                        >
                            {DAYS.map((day, bit) => {
                                const on = (draft.days_mask & (1 << bit)) !== 0;
                                return (
                                    <button
                                        key={day}
                                        type="button"
                                        aria-pressed={on}
                                        onClick={() => toggleDay(bit)}
                                        className={[
                                            'min-w-[44px] rounded-sm px-3 py-2 text-sm font-semibold transition-colors',
                                            on
                                                ? 'bg-accent text-on-accent'
                                                : 'text-ink-muted hover:bg-surface-hover hover:text-ink',
                                        ].join(' ')}
                                    >
                                        {day}
                                    </button>
                                );
                            })}
                        </div>
                        <Switch
                            checked={draft.deducted}
                            onChange={(deducted) => setDraft({ ...draft, deducted })}
                            label="Віднімається з робочого часу"
                        />
                        <div className="flex flex-wrap items-center gap-3">
                            <Button
                                type="submit"
                                variant="success"
                                size="sm"
                                disabled={!!missing}
                                isLoading={add.isPending}
                            >
                                Додати з {dottedDate(data.today)}
                            </Button>
                            {missing && <span className="text-xs text-ink-muted">{missing}</span>}
                        </div>
                    </form>

                    {retired.length > 0 && (
                        <section>
                            <button
                                type="button"
                                aria-expanded={showRetired}
                                onClick={() => setShowRetired((v) => !v)}
                                className="text-sm font-semibold text-ink-muted hover:text-ink"
                            >
                                Колишні перерви ({retired.length})
                            </button>
                            {showRetired && (
                                <ul className="m-0 mt-2 flex list-none flex-col gap-1 p-0">
                                    {retired.map((row) => (
                                        <li
                                            key={row.id}
                                            className="text-sm text-ink-muted tabular-nums"
                                        >
                                            {breakLine(row)} · діяла з {dottedDate(row.valid_from)}
                                            {row.retired_on &&
                                                `, знято з ${dottedDate(row.retired_on)}`}
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </section>
                    )}

                    <p className="m-0 text-xs text-ink-muted">
                        Оголошення перерв — на вкладці «Звук»
                    </p>
                </div>
            )}
        </Card>
    );
}
