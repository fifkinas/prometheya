import { useQuery, type UseQueryResult } from '@tanstack/react-query';

import { authApi, type MyProduction } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import type { NormClock } from '@/api/production.api';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { clockLines } from '@/features/production/normClock';
import { stationErrorText } from '@/features/stations/stationErrors';
import { todayKyivISO } from '@/lib/date';

import { DONE_WORDS, shortDay } from './cabinetWords';

type Task = NormClock['task'];

/** «норма зварювання» — the task the norm is counted in. */
const NORM_WORDS: Record<Task, string> = {
    assembly: 'збирання',
    welding: 'зварювання',
    soldering: 'паяння',
    testing: 'перевірки',
};

/** What the person's own scans of a task came to today. */
function doneOf(data: MyProduction, task: Task): number {
    const c = data.counts;
    if (task === 'assembly') return c.assembled;
    if (task === 'welding') return c.welded;
    if (task === 'soldering') return c.soldered;
    return c.tested_ok + c.tested_defect;
}

/** The task the day is about: the clock's, or the one with the most scans. */
function mainTask(data: MyProduction): Task | null {
    if (data.norm.clock) return data.norm.clock.task;
    const tasks: Task[] = ['assembly', 'welding', 'soldering', 'testing'];
    let best: Task | null = null;
    for (const task of tasks) {
        if (doneOf(data, task) > 0 && (best === null || doneOf(data, task) > doneOf(data, best))) {
            best = task;
        }
    }
    return best;
}

/**
 * «Сьогодні» on the phone («Р-27» pass 2, S3b): the day in one card.
 *
 * Always today, Kyiv's — the day picker lives on «Табель». Every figure is the
 * same `authKeys.myProduction(today)` payload the station and «Табель» read:
 * the hero is the units credited against the norm of the task in hand
 * (`norm − packs_left` of the «У-5» clock), the line under it is the clock's
 * own sentence (`normClock.ts`), and the counts are the day's scans. A card
 * with no norm says so instead of «з N»; a day with no scan says so instead
 * of zeros.
 */
export function TodayCard() {
    const today = todayKyivISO();
    const production = useQuery({
        queryKey: authKeys.myProduction(today),
        queryFn: () => authApi.getMyProduction(today),
        staleTime: 30_000,
    });

    return (
        <section
            aria-label="Сьогодні"
            data-card="today"
            className="flex min-w-0 flex-col gap-2.5 rounded-lg border border-line bg-surface px-4 py-3.5"
        >
            <h2 className="m-0 flex items-baseline justify-between text-[11px] leading-tight font-semibold tracking-[0.08em] text-ink-subtle uppercase">
                Сьогодні
                <span className="font-medium tracking-normal tabular-nums normal-case">
                    {shortDay(today)}
                </span>
            </h2>
            <TodayBody production={production} />
        </section>
    );
}

function TodayBody({ production }: { production: UseQueryResult<MyProduction> }) {
    if (production.isPending) {
        return <p className="m-0 text-[15px] text-ink-muted">Рахуємо день…</p>;
    }
    if (production.isError) {
        return (
            <p role="alert" className="m-0 text-[15px] font-semibold text-danger">
                {stationErrorText(production.error)}
            </p>
        );
    }
    const data = production.data;
    const task = mainTask(data);
    if (data.events.length === 0 || task === null) {
        return <p className="m-0 text-[15px] text-ink-muted">Сьогодні ще без сканів</p>;
    }

    const clock = data.norm.clock ?? null;
    const done = doneOf(data, task);
    const normed = clock !== null && clock.norm !== null;
    const credited = normed ? Math.max(0, (clock.norm ?? 0) - (clock.packs_left ?? 0)) : done;
    const share = normed && clock.norm ? Math.min(1, credited / clock.norm) : null;
    const lines = clock && normed ? clockLines(clock, true) : null;
    const first = data.events.reduce<string | null>(
        (min, event) => (min === null || event.scanned_at < min ? event.scanned_at : min),
        null,
    );

    return (
        <>
            <p
                data-hero
                className="m-0 flex items-baseline gap-1.5 text-[44px] leading-none font-extrabold tracking-[-0.025em] text-ink tabular-nums"
            >
                {credited}
                <small className="text-base font-semibold tracking-normal text-ink-muted">
                    {normed
                        ? `з ${clock.norm} · норма ${NORM_WORDS[clock.task]}`
                        : 'Норму для цього виробу не задано'}
                </small>
            </p>
            {share !== null && (
                <div
                    aria-hidden="true"
                    className="h-2.5 overflow-hidden rounded-sm bg-surface-raised"
                >
                    <i
                        className="block h-full origin-left rounded-sm bg-accent"
                        style={{ transform: `scaleX(${share})` }}
                    />
                </div>
            )}
            {lines && (
                <>
                    <p
                        data-norm-line
                        className="m-0 text-[15px] leading-snug font-semibold break-words text-ink tabular-nums"
                    >
                        {lines.main}
                    </p>
                    {lines.details.map((line) => (
                        <p
                            key={line}
                            className="m-0 text-sm leading-snug text-ink-muted tabular-nums"
                        >
                            {line}
                        </p>
                    ))}
                </>
            )}
            <div className="flex gap-2">
                <Count value={String(done)} label={DONE_WORDS[task]} />
                <Count value={String(data.defects_made?.length ?? 0)} label="брак" />
                <Count value={first ? kyivClock(first) : '-'} label="перший скан" />
            </div>
        </>
    );
}

function Count({ value, label }: { value: string; label: string }) {
    return (
        <div className="min-w-0 flex-1 rounded-sm bg-surface-raised px-3 py-2">
            <b className="block text-[22px] leading-tight font-extrabold text-ink tabular-nums">
                {value}
            </b>
            <span className="text-xs text-ink-muted">{label}</span>
        </div>
    );
}
