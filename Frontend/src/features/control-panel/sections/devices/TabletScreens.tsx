import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { devicesApi, type TabletScreens, type TabletScreensPlan } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Input, LoadFailed, Switch, useConfirm } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivDayClock } from '../production/kyivClock';

/** Bit 0 is Monday, as the server keeps `weekdays`. */
const DAYS = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'нд'] as const;

/** «на 1 столі», «на 3 столах»: the locative has one form past one. */
function onTables(n: number): string {
    return `на ${n} ${n % 10 === 1 && n % 100 !== 11 ? 'столі' : 'столах'}`;
}

function planOf(screens: TabletScreens): TabletScreensPlan {
    return {
        by_schedule: screens.by_schedule,
        on_at: screens.on_at,
        off_at: screens.off_at,
        weekdays: screens.weekdays,
    };
}

function samePlan(a: TabletScreensPlan, b: TabletScreensPlan): boolean {
    return (
        a.by_schedule === b.by_schedule &&
        a.on_at === b.on_at &&
        a.off_at === b.off_at &&
        a.weekdays === b.weekdays
    );
}

/**
 * The plan's fields. Mounted with the saved plan as its start, and remounted
 * (by `key`) when the saved plan changes, so somebody else's save on another
 * screen replaces an untouched form instead of being overwritten by it.
 */
function ScreensPlanForm({ saved }: { saved: TabletScreensPlan }) {
    const queryClient = useQueryClient();
    const [draft, setDraft] = useState(saved);
    const [refusal, setRefusal] = useState<string | null>(null);
    const save = useMutation({
        mutationFn: (plan: TabletScreensPlan) => devicesApi.saveTabletScreens(plan),
        onSuccess: (next) => {
            setRefusal(null);
            queryClient.setQueryData(staffKeys.tabletScreens(), next);
        },
        onError: (error) => setRefusal(stationErrorText(error)),
    });
    const dirty = !samePlan(draft, saved);

    const toggleDay = (index: number) =>
        setDraft((d) => ({ ...d, weekdays: d.weekdays ^ (1 << index) }));

    return (
        <form
            className="flex flex-col gap-3"
            onSubmit={(event) => {
                event.preventDefault();
                save.mutate(draft);
            }}
        >
            <Switch
                checked={draft.by_schedule}
                onChange={(on) => setDraft((d) => ({ ...d, by_schedule: on }))}
                label="За розкладом"
                description={
                    draft.by_schedule
                        ? 'Екрани вмикаються і гаснуть самі в робочі дні.'
                        : 'Екрани не гаснуть за годинником — лише кнопкою.'
                }
                className="max-w-md"
            />
            <div className="flex flex-wrap items-end gap-3">
                <div className="w-36">
                    <Input
                        label="Вмикати о"
                        type="time"
                        inputSize="sm"
                        value={draft.on_at}
                        onChange={(e) => setDraft((d) => ({ ...d, on_at: e.target.value }))}
                    />
                </div>
                <div className="w-36">
                    <Input
                        label="Вимикати о"
                        type="time"
                        inputSize="sm"
                        value={draft.off_at}
                        onChange={(e) => setDraft((d) => ({ ...d, off_at: e.target.value }))}
                    />
                </div>
            </div>
            <fieldset className="m-0 flex flex-wrap gap-x-4 gap-y-2 border-0 p-0">
                <legend className="mb-2 p-0 text-sm font-medium text-ink">Робочі дні</legend>
                {DAYS.map((day, index) => (
                    <label
                        key={day}
                        className="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-ink md:min-h-0"
                    >
                        <input
                            type="checkbox"
                            className="size-4 accent-accent"
                            checked={(draft.weekdays & (1 << index)) !== 0}
                            onChange={() => toggleDay(index)}
                        />
                        {day}
                    </label>
                ))}
            </fieldset>
            {refusal && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {refusal}
                </p>
            )}
            <div className="flex flex-wrap items-center gap-3">
                <Button
                    type="submit"
                    variant="outline"
                    size="sm"
                    disabled={!dirty}
                    isLoading={save.isPending}
                >
                    Зберегти розклад
                </Button>
                {dirty && (
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                            setDraft(saved);
                            setRefusal(null);
                        }}
                    >
                        Повернути збережений
                    </Button>
                )}
            </div>
        </form>
    );
}

/**
 * «Екрани планшетів» («Т-13», P-143 D6) above the tablets' list: what the
 * screens are now, in the server's words, the two buttons, and the plan.
 *
 * Every label says «екрани», never «планшети»: a dark screen is not a
 * power-off, the tablet keeps charging and stays on the line. A press answers
 * with a line that stays on the block and names only the tablets it reached
 * (P-143a) — a Fully tablet that has not proven it beats in the dark is lit
 * by its own clock, and the line says so instead of claiming it.
 */
export default function TabletScreensBlock() {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const [result, setResult] = useState<string | null>(null);
    const [refusal, setRefusal] = useState<string | null>(null);
    const screens = useQuery({
        queryKey: staffKeys.tabletScreens(),
        queryFn: devicesApi.getTabletScreens,
    });
    const press = useMutation({
        mutationFn: (action: 'on' | 'off') => devicesApi.pressTabletScreens(action),
        onSuccess: (next) => {
            setRefusal(null);
            setResult(next.result ?? null);
            queryClient.setQueryData(staffKeys.tabletScreens(), next);
        },
        onError: (error) => {
            setResult(null);
            setRefusal(stationErrorText(error));
        },
    });

    const askOff = async (data: TabletScreens) => {
        // Outside the working hours nothing stops: no question (P-143 D6).
        if (data.working_now) {
            const yes = await confirm({
                title: `Зараз робочий час: екрани згаснуть ${onTables(data.reach.can_darken)}. Вимкнути?`,
                message:
                    'Екрани повернуться о «Вмикати о» наступного робочого дня або кнопкою «Увімкнути всі екрани». Скан чи дотик вмикає свій екран на 30 хвилин.',
                confirmLabel: 'Вимкнути всі екрани',
                danger: true,
            });
            if (!yes) return;
        }
        press.mutate('off');
    };

    const data = screens.data;
    return (
        <section
            aria-label="Екрани планшетів"
            className="mb-3 flex flex-col gap-3 border-b border-line pb-4"
        >
            <h3 className="m-0 text-base font-semibold text-ink">Екрани планшетів</h3>
            {screens.isError && (
                <LoadFailed
                    text={
                        data
                            ? `Стан екранів не оновився, показано останній: ${stationErrorText(screens.error)}`
                            : `Стан екранів не завантажився: ${stationErrorText(screens.error)}`
                    }
                    onRetry={() => void screens.refetch()}
                    busy={screens.isFetching}
                />
            )}
            {!data && screens.isPending && (
                <p className="m-0 text-sm text-ink-muted">Читаю розклад екранів…</p>
            )}
            {data && (
                <>
                    <p className="m-0 text-base text-ink">{data.line}</p>
                    {data.updated_by_name && data.updated_at && (
                        <p className="m-0 text-xs text-ink-subtle">
                            Розклад змінено {kyivDayClock(data.updated_at)} — {data.updated_by_name}
                        </p>
                    )}
                    <div className="flex flex-wrap gap-2">
                        <Button
                            variant="outline"
                            size="sm"
                            isLoading={press.isPending && press.variables === 'on'}
                            disabled={press.isPending}
                            onClick={() => press.mutate('on')}
                        >
                            Увімкнути всі екрани
                        </Button>
                        <Button
                            variant="outline"
                            size="sm"
                            isLoading={press.isPending && press.variables === 'off'}
                            disabled={press.isPending}
                            onClick={() => void askOff(data)}
                        >
                            Вимкнути всі екрани
                        </Button>
                    </div>
                    {result && (
                        <p role="status" className="m-0 text-sm text-ink">
                            {result}
                        </p>
                    )}
                    {refusal && (
                        <p role="alert" className="m-0 text-sm font-semibold text-danger">
                            {refusal}
                        </p>
                    )}
                    <ScreensPlanForm
                        key={`${data.by_schedule}|${data.on_at}|${data.off_at}|${data.weekdays}`}
                        saved={planOf(data)}
                    />
                </>
            )}
        </section>
    );
}
