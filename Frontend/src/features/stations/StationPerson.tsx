import { useEffect, useRef } from 'react';

import type { StationDay, StationView } from '@/api/production.api';
import { Avatar } from '@/components/ui';
import { stationKindLabel } from '@/features/production/stageLabels';

import { decimalUk, tableDayText } from './stationDayText';
import { STATION_SCROLL } from './stationStyles';

/** «07:55» in Kyiv from the binding's ISO moment. */
function hmKyiv(iso: string): string {
    return new Date(iso).toLocaleTimeString('uk-UA', {
        timeZone: 'Europe/Kyiv',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/** «6,0 хв/шт» from the person's median seconds between scans. */
function tempoText(seconds: number): string {
    return `${(seconds / 60).toFixed(1).replace('.', ',')} хв/шт`;
}

/**
 * The two figures the owner asked to be seen first (07.11.2026): the percent
 * of the norm for the day at the display size, and beside it what is still
 * owed in pieces of the article in hand. Floor for the percent and ceiling
 * for what is left, so the two always add up to a hundred and a day at 99,6 %
 * never reads «100 %» beside «До норми 1 шт».
 */
function DayHero({ day }: { day: StationDay }) {
    if (day.percent === null && day.runs.length === 0) {
        return <p className="text-st-body text-ink-muted">Сьогодні ще немає сканувань</p>;
    }
    const percent = day.percent;
    const done = percent !== null && percent >= 100;
    return (
        <div className="flex min-w-0 items-end gap-[3vmin]" data-testid="station-day-hero">
            {percent !== null && (
                <div className="flex shrink-0 flex-col">
                    <span
                        className={`text-st-display font-extrabold tracking-tight tnum ${done ? 'text-accent-text' : 'text-ink'}`}
                    >
                        {`${Math.floor(percent)} %`}
                    </span>
                    <span className="text-st-body text-ink-muted">за день від норми</span>
                </div>
            )}
            <div className="flex min-w-0 flex-col pb-[0.4vmin]">
                {day.remaining ? (
                    <>
                        <span className="text-st-title font-bold tnum text-ink">
                            {/* A narrow column breaks after «До норми», never inside the number. */}
                            {`До\u00a0норми ${day.remaining.count}\u00a0шт`}
                        </span>
                        <span className="truncate text-st-body text-ink-muted">
                            {`цього виробу · ${Math.ceil(day.remaining.percent_left)} %`}
                        </span>
                    </>
                ) : done ? (
                    <span className="text-st-title font-bold tnum text-accent-text">
                        {`Норму виконано · ${Math.floor(percent)} %`}
                    </span>
                ) : day.norm_missing ? (
                    <span className="text-st-body text-ink-muted">
                        Норму для цього виробу не задано
                    </span>
                ) : null}
            </div>
        </div>
    );
}

/** The norm bar: the day in pieces of the article in hand, and the legend under it. */
function NormBar({ day }: { day: StationDay }) {
    if (day.norm === null || day.done === null || day.percent === null) return null;
    const fill = Math.max(0, Math.min(1, day.percent / 100));
    return (
        <div className="flex flex-col gap-[0.6vmin]">
            <span className="overline truncate">
                {`Норма дня · у перерахунку на ${day.article ?? ''}`}
            </span>
            <p className="text-st-body tnum text-ink">
                <span className="text-st-header font-bold">{day.done}</span>
                {` з ${day.norm} шт`}
            </p>
            <div
                aria-hidden="true"
                className="relative h-[clamp(8px,1.4vmin,16px)] overflow-hidden rounded-full bg-surface-raised"
            >
                <span
                    className="absolute inset-y-0 left-0 rounded-full bg-st-accent transition-[width] duration-300 ease-swift"
                    style={{ width: `${fill * 100}%` }}
                />
            </div>
            <div className="flex justify-between text-st-small tnum text-ink-subtle">
                <span>0</span>
                <span>{day.norm}</span>
            </div>
        </div>
    );
}

/** «Сьогодні»: the runs of one task and one article, the current one marked. */
function Runs({ day }: { day: StationDay }) {
    const box = useRef<HTMLOListElement | null>(null);
    // The current run is the last one; a long day keeps it in sight.
    useEffect(() => {
        const list = box.current;
        if (list) list.scrollTop = list.scrollHeight;
    }, [day.runs.length]);
    if (day.runs.length === 0) return null;
    return (
        <section
            aria-label="Сьогодні"
            className="flex min-h-0 flex-col gap-[0.6vmin] border-t border-line pt-[1vmin]"
        >
            <span className="overline">Сьогодні</span>
            <ol
                ref={box}
                className={`grid min-h-0 grid-cols-[auto_auto_minmax(0,1fr)_auto_auto] gap-y-[0.3vmin] text-st-body tnum ${STATION_SCROLL}`}
            >
                {day.runs.map((run, index) => {
                    const now = run.to === null;
                    return (
                        <li
                            key={`${run.from}-${String(index)}`}
                            aria-current={now ? 'true' : undefined}
                            className={`col-span-full grid grid-cols-subgrid items-baseline gap-x-[1vmin] rounded-sm px-[1vmin] py-[0.35vmin] ${
                                now
                                    ? 'bg-surface-raised font-semibold shadow-[inset_3px_0_0_var(--p-accent)]'
                                    : ''
                            }`}
                        >
                            <span
                                className={`whitespace-nowrap ${now ? 'text-ink' : 'text-ink-muted'}`}
                            >
                                {`${run.from}–${run.to ?? 'зараз'}`}
                            </span>
                            <span className="whitespace-nowrap">
                                {stationKindLabel(run.task) ?? run.task}
                            </span>
                            <span
                                className={`truncate text-st-small ${now ? 'text-ink' : 'text-ink-muted'}`}
                            >
                                {run.article}
                            </span>
                            <span className="whitespace-nowrap text-right">{`${run.count} шт`}</span>
                            <span className="whitespace-nowrap text-right">
                                {run.percent === null ? '—' : `${decimalUk(run.percent)} %`}
                            </span>
                        </li>
                    );
                })}
            </ol>
        </section>
    );
}

/**
 * «Людина за столом» («Р-27», pass 1): the right column of every station
 * screen while somebody holds the table — who, since when, the day's percent
 * and the remainder large, the norm bar, the tempo, the day in runs, and the
 * table's own count.
 *
 * Initials only, never the photograph: the photo route answers a signed-in
 * worker, and a station holds nothing but the kiosk cookie. Nothing about
 * money is drawn: this is a shared screen.
 */
export default function StationPerson({ view }: { view: StationView }) {
    const bound = view.binding;
    if (!bound) return null;
    const day = view.day ?? null;
    const tempo = day?.tempo_seconds ?? view.norm_clock?.tempo_seconds ?? null;
    return (
        <section
            aria-label="Людина за столом"
            data-testid="station-person"
            className="flex h-full min-h-0 min-w-0 flex-col gap-[1.6vmin] overflow-hidden rounded-lg border border-line bg-surface px-[2vmin] py-[1.8vmin]"
        >
            <div className="flex min-w-0 shrink-0 items-center gap-[1.6vmin]">
                <Avatar name={bound.full_name} size="lg" />
                <div className="min-w-0">
                    <p className="truncate text-st-header font-semibold text-ink">
                        {bound.full_name}
                    </p>
                    {bound.post_label && (
                        <p className="truncate text-st-body text-ink-muted">{bound.post_label}</p>
                    )}
                    <p className="text-st-body tnum text-ink-subtle">
                        {`за столом з ${hmKyiv(bound.bound_at)}`}
                    </p>
                </div>
            </div>

            {day && (
                <div className="flex shrink-0 flex-col gap-[1.4vmin]">
                    <DayHero day={day} />
                    <NormBar day={day} />
                </div>
            )}
            {tempo !== null && (
                <p className="shrink-0 text-st-body tnum text-ink-muted">{`Темп ${tempoText(tempo)}`}</p>
            )}
            {day && <Runs day={day} />}

            <p className="mt-auto flex shrink-0 flex-wrap gap-x-[1vmin] border-t border-line pt-[1vmin] text-st-body tnum">
                <span className="text-ink-muted">Стіл сьогодні</span>
                <span className="font-semibold text-ink">{tableDayText(view)}</span>
            </p>
        </section>
    );
}
