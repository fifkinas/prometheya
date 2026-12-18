import { useLayoutEffect, useRef, useState } from 'react';

import type { StationDay, StationView } from '@/api/production.api';
import { Avatar } from '@/components/ui';
import { stationKindLabel } from '@/features/production/stageLabels';
import { perPack } from '@/features/production/tempo';

import { decimalUk, overNormPieces, segmentFill, tableDayText } from './stationDayText';
import { STATION_SCROLL } from './stationStyles';

/** «07:55» in Kyiv from the binding's ISO moment. */
function hmKyiv(iso: string): string {
    return new Date(iso).toLocaleTimeString('uk-UA', {
        timeZone: 'Europe/Kyiv',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/**
 * The gauge's geometry: one 27vmin block holds a cap (6 px), the stack gap
 * (8 px), two cans' frames (2 × 12 px) and eleven 4 px gaps, and the thirteen
 * segments share the rest — ten in the main cell, three in the over-norm one,
 * all of one height, so the cell never moves when the second one appears.
 */
const CHARGE_BLOCK =
    'flex h-[27vmin] shrink-0 items-stretch gap-[2vmin] [--charge-seg:calc((27vmin-82px)/13)]';
const CHARGE_CAN = 'flex w-14 flex-col-reverse gap-1 rounded-[6px] border-2 border-line-strong p-1';
const CHARGE_FILL_TINT = {
    norm: 'bg-st-accent',
    done: 'bg-accent',
    over: 'bg-success',
} as const;

function Segments({
    count,
    percent,
    tint,
}: {
    count: number;
    percent: number;
    tint: keyof typeof CHARGE_FILL_TINT;
}) {
    return (
        <div className={CHARGE_CAN}>
            {Array.from({ length: count }, (_, index) => {
                const part = segmentFill(percent, index);
                return (
                    <div
                        key={index}
                        data-testid="charge-segment"
                        data-fill={part}
                        className="relative h-(--charge-seg) overflow-hidden rounded-[2px] bg-surface-raised"
                    >
                        {part > 0 && (
                            <i
                                className={`absolute inset-x-0 bottom-0 transition-[height] duration-300 ease-swift motion-reduce:transition-none ${CHARGE_FILL_TINT[tint]}`}
                                style={{ height: `${part * 100}%` }}
                            />
                        )}
                    </div>
                );
            })}
        </div>
    );
}

/**
 * «Заряд» (the owner's pick of 13.11.2026): the day's percent fills like a
 * cell — ten segments of 10 % — and past 100 % a short second cell of three
 * segments stands above it, its room kept in every state. Drawn from the
 * figure's own whole percent, so the gauge and the digits never disagree; the
 * level reads at a glance, the digits are for whoever looks closer.
 */
function ChargeGauge({ percent }: { percent: number }) {
    const whole = Math.floor(percent);
    const done = whole >= 100;
    return (
        <div
            aria-hidden="true"
            data-testid="station-charge"
            className="flex w-14 shrink-0 flex-col items-center justify-end"
        >
            <div className="mb-2 h-[calc(3*var(--charge-seg)+20px)] shrink-0">
                {whole > 100 && (
                    <div data-testid="charge-over">
                        <Segments count={3} percent={whole - 100} tint="over" />
                    </div>
                )}
            </div>
            <div data-testid="charge-main" className="flex flex-col items-center">
                <div className="h-1.5 w-6 rounded-t-[2px] bg-line-strong" />
                <Segments count={10} percent={Math.min(whole, 100)} tint={done ? 'done' : 'norm'} />
            </div>
        </div>
    );
}

/**
 * The lines under the figure. Their box is as tall as the tallest state (a
 * title line and a body line), so the figure stands at one place whatever
 * the day comes to.
 */
function ChargeLines({ day }: { day: StationDay }) {
    const percent = day.percent ?? 0;
    const pieces = overNormPieces(day);
    return (
        <div className="flex min-h-[calc(1.2*var(--text-st-title)+1.35*var(--text-st-body))] min-w-0 flex-col">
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
            ) : percent >= 100 ? (
                <>
                    {/* The figure already says how much; the line says only that it is done. */}
                    <span className="text-st-title font-bold text-accent-text">Норму виконано</span>
                    {pieces !== null && (
                        <span className="text-st-body font-semibold tnum text-success">
                            {`+${pieces}\u00a0шт понад норму`}
                        </span>
                    )}
                </>
            ) : day.norm === null ? (
                <NoNormLine />
            ) : null}
        </div>
    );
}

/**
 * The article in hand carries no norm — a welding or soldering card without
 * one, or an assembly or testing run, which has none at all («У-5b»). The day's
 * percent still stands (it comes from the runs that have a norm); this line
 * says why it does not grow. «у» is tied to the next word: a one-letter word
 * never ends a line on the station.
 */
function NoNormLine() {
    return (
        <span className="text-st-body text-balance text-ink-muted">
            {'Цей виріб без норми - у\u00a0відсоток дня не входить.'}
        </span>
    );
}

/**
 * The day's percent as «Заряд» («Р-27g»): the gauge, the figure as large as
 * the column allows at one size in every state, «за день від норми», and the
 * remainder in pieces of the article in hand — or «Норму виконано» with what
 * was made past it, or the sentence for an article without a norm. Floor for
 * the percent and ceiling for what is left, so the two always add up to a
 * hundred and a day at 99,6 % never reads «100 %» beside «До норми 1 шт».
 * A day with no percent at all draws no figure: never a «0 %» that nobody
 * earned or could earn.
 */
function DayHero({ day }: { day: StationDay }) {
    if (day.percent === null && day.runs.length === 0) {
        return <p className="text-st-body text-ink-muted">Сьогодні ще немає сканувань</p>;
    }
    const percent = day.percent;
    if (percent === null) {
        // No norm in any run of the day: only a welding or soldering card that
        // could carry one says so; assembly and testing have the header's line.
        return day.norm_missing ? (
            <div data-testid="station-day-hero">
                <NoNormLine />
            </div>
        ) : null;
    }
    const done = percent >= 100;
    return (
        <div className={CHARGE_BLOCK} data-testid="station-day-hero">
            <ChargeGauge percent={percent} />
            <div className="@container flex min-w-0 flex-1 flex-col justify-end gap-[0.8vmin]">
                <div className="flex min-w-0 flex-col gap-[0.5vmin]">
                    <span
                        data-testid="station-day-percent"
                        className={`block text-st-charge font-extrabold tracking-tight whitespace-nowrap tnum ${done ? 'text-accent-text' : 'text-ink'}`}
                    >
                        {Math.floor(percent)}
                        <span className="text-[max(0.5em,16px)] tracking-normal">{' %'}</span>
                    </span>
                    <span className="text-st-body text-ink-muted">за день від норми</span>
                </div>
                <ChargeLines day={day} />
            </div>
        </div>
    );
}

/**
 * «Сьогодні»: the runs of one task and one article, the current one marked.
 *
 * The `@max-[520px]:` classes are written out at every call site: Tailwind
 * reads class names from the source text, so a prefix kept in a constant
 * would generate nothing.
 *
 * In a column under 520 px a run is two lines — the time and the task, then
 * the article in the row's own size (whole, or ending in «…») with the count
 * and the percent — so two articles of one scheme never read alike. The list
 * shows whole rows only and keeps the current run in sight; scrolled away
 * from its top it draws one hairline there, never a fade over a row.
 */
function Runs({ day, fitKey }: { day: StationDay; fitKey: string }) {
    const box = useRef<HTMLOListElement | null>(null);
    const [scrolled, setScrolled] = useState(false);
    const count = day.runs.length;
    useLayoutEffect(() => {
        const list = box.current;
        if (!list) return undefined;
        const fit = () => {
            const rows = Array.from(list.children) as HTMLElement[];
            list.style.height = '';
            list.style.flex = '';
            for (const row of rows) row.style.height = '';
            const first = rows[0];
            if (first && list.scrollHeight > list.clientHeight + 1) {
                const gap = parseFloat(getComputedStyle(list).rowGap) || 0;
                // Whole pixels for every row, so the scroll end lands on a row's top.
                const rowH = Math.ceil(first.getBoundingClientRect().height);
                if (rowH > 0) {
                    for (const row of rows) row.style.height = `${rowH}px`;
                    const n = Math.max(1, Math.floor((list.clientHeight + gap) / (rowH + gap)));
                    list.style.flex = '0 0 auto';
                    list.style.height = `${n * rowH + (n - 1) * gap}px`;
                }
            }
            // The current run is the last one; a long day keeps it in sight.
            list.scrollTop = list.scrollHeight;
            setScrolled(list.scrollTop > 0);
        };
        fit();
        window.addEventListener('resize', fit);
        return () => window.removeEventListener('resize', fit);
    }, [count, fitKey]);
    if (count === 0) return null;
    return (
        <section
            aria-label="Сьогодні"
            className="flex min-h-0 flex-col gap-[6px] border-t border-line pt-[1vmin]"
        >
            <span className="overline">Сьогодні</span>
            <ol
                ref={box}
                onScroll={(event) => setScrolled(event.currentTarget.scrollTop > 0)}
                className={`grid min-h-0 grid-cols-[auto_auto_minmax(0,1fr)_auto_auto] gap-y-[6px] text-st-body tnum @max-[520px]:grid-cols-[auto_minmax(0,1fr)_auto_auto] ${STATION_SCROLL} ${
                    scrolled ? 'shadow-[inset_0_1px_0_var(--p-line)]' : ''
                }`}
            >
                {day.runs.map((run, index) => {
                    const now = run.to === null;
                    return (
                        <li
                            key={`${run.from}-${String(index)}`}
                            aria-current={now ? 'true' : undefined}
                            className={`col-span-full grid grid-cols-subgrid items-baseline gap-x-[0.5vmin] rounded-sm px-[0.6vmin] py-[0.35vmin] @max-[520px]:py-0 @max-[520px]:leading-[1.15] ${
                                now
                                    ? 'bg-surface-raised font-semibold shadow-[inset_3px_0_0_var(--p-accent)]'
                                    : ''
                            }`}
                        >
                            <span
                                className={`whitespace-nowrap @max-[520px]:col-start-1 @max-[520px]:row-start-1 ${now ? 'text-ink' : 'text-ink-muted'}`}
                            >
                                {`${run.from}-${run.to ?? 'зараз'}`}
                            </span>
                            <span
                                className={`whitespace-nowrap @max-[520px]:col-[2/-1] @max-[520px]:row-start-1`}
                            >
                                {stationKindLabel(run.task) ?? run.task}
                            </span>
                            <span
                                className={`truncate text-st-small @max-[520px]:col-[1/3] @max-[520px]:row-start-2 @max-[520px]:mr-3 @max-[520px]:text-[length:inherit] @max-[520px]:leading-[inherit] ${now ? 'text-ink' : 'text-ink-muted'}`}
                            >
                                {run.article}
                            </span>
                            <span
                                className={`whitespace-nowrap text-right @max-[520px]:col-start-3 @max-[520px]:row-start-2`}
                            >{`${run.count} шт`}</span>
                            <span
                                className={`whitespace-nowrap text-right @max-[520px]:col-start-4 @max-[520px]:row-start-2`}
                            >
                                {run.percent === null ? '-' : `${decimalUk(run.percent)} %`}
                            </span>
                        </li>
                    );
                })}
            </ol>
        </section>
    );
}

/**
 * «Людина за столом» («Р-27», pass 1; the day as «Заряд» since «Р-27g»): the
 * right column of every station screen while somebody holds the table — who,
 * since when, the day's percent as a gauge and a figure with the remainder
 * under it, the tempo, the day in runs, and the table's own count.
 *
 * Initials only, never the photograph: the photo route answers a signed-in
 * worker, and a station holds nothing but the kiosk cookie. Nothing about
 * money is drawn: this is a shared screen.
 *
 * The card keeps at least 12 px clear of the «Інструкції» edge tab. The work
 * area's 44 px gutter is narrower than the tab: the tab sets its word in two
 * vertical lines, 2 × 1.35 × `--text-st-body` + 17 px of padding and border
 * (64.7 px at 1280×800, 62.2 at 1024×768). The card's right edge already sits
 * 44 px + the page's 2vmin in, so its right margin is the rest: tab + 12.5 −
 * 44 − 2vmin. To win the width back it reaches 1vmin into the 2vmin gap on its
 * left, which keeps «Норму виконано» on one line at 1024×768 (251 px wide).
 * The work column keeps its width. Landscape only: in portrait the card is the
 * bottom row, below the tab's middle of the glass.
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
            className="@container flex h-full min-h-0 min-w-0 flex-col gap-[1.6vmin] overflow-hidden rounded-lg border border-line bg-surface px-[2vmin] py-[1.8vmin] landscape:-ml-[1vmin] landscape:mr-[calc(2.7*var(--text-st-body)_-_14.5px_-_2vmin)]"
        >
            <div className="flex min-w-0 shrink-0 items-center gap-[1.6vmin]">
                {/* «Р-27x»: beside an open confirm card the column is narrow;
                    the whole name outranks its initials. */}
                <div className="shrink-0 @max-[230px]:hidden">
                    <Avatar name={bound.full_name} size="lg" />
                </div>
                <div className="min-w-0">
                    <p className="truncate text-st-header font-semibold text-ink @max-[230px]:line-clamp-2 @max-[230px]:whitespace-normal">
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

            {day && <DayHero day={day} />}
            {tempo !== null && (
                <p className="shrink-0 text-st-body tnum text-ink-muted">{`Темп ${perPack(tempo)}`}</p>
            )}
            {day && (
                <Runs
                    day={day}
                    fitKey={`${String(day.percent === null)}:${String(day.norm_missing)}:${String(tempo === null)}`}
                />
            )}

            <p className="mt-auto flex shrink-0 flex-wrap gap-x-[1vmin] border-t border-line pt-[1vmin] text-st-body tnum">
                <span className="text-ink-muted">Стіл сьогодні</span>
                <span className="font-semibold text-ink">{tableDayText(view)}</span>
            </p>
        </section>
    );
}
