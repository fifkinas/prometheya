import { useEffect, useId, useRef, useState, type RefObject } from 'react';

import { chartColor } from '@/features/control-panel/sections/production/chartSeries';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { stepText } from '@/features/control-panel/sections/production/rackAge';
import {
    attendanceText,
    buildDay,
    deltaText,
    FAMILY_ORDER,
    type DayInput,
    type DayModel,
    type Tick,
} from '@/features/production/dayStrip';
import { eventStageLabel } from '@/features/production/stageLabels';
import {
    perPack,
    spanText,
    TEMPO_FAMILY_LABELS,
    type TempoFamily,
} from '@/features/production/tempo';
import { formatFullDate } from '@/lib/date';
import { serialForPeople } from '@/lib/serial';

/**
 * A person's day as a strip («КЯ-15», owner 28.10.2026: the whole day,
 * drawn). Hand-written SVG and not a chart: the day is a row of moments
 * per table, and every mark on it is a fact the server sent.
 *
 * - one lane per table the person worked, labelled by the table's name (its
 *   code under 560 px, where the label sits above the lane);
 * - each scan a tick in its stage family's colour — the slots «Графіки» give
 *   assembly, welding, soldering and testing (`chartColor`, the same order as
 *   the output chart), a defect verdict in the danger token; on a day of
 *   several articles a thin «Ж-8» colour line under each tick;
 * - a «КЯ-11» pile one bracket with its size, the time it took and the
 *   per-pack time; a break the tempo marked a hatched gap with its length;
 *   the plant's deducted breaks grey bands behind everything, named;
 * - above, the cumulative count per family as a step line against the
 *   article's norm («норма 40»); below, the day's figures as computed.
 *
 * Motion: a 200 ms fade when the day changes, none under reduced motion.
 */

/** The family's colour: the slot «Графіки» gives the same stage. */
function familyColor(family: TempoFamily | null): string {
    if (family === null) return 'var(--color-ink-subtle)';
    return chartColor(FAMILY_ORDER.indexOf(family));
}

function prefersReducedMotion(): boolean {
    try {
        return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    } catch {
        return false;
    }
}

/** The container's width in CSS pixels; a fixed guess where nothing measures (tests). */
function useWidth(): [RefObject<HTMLDivElement | null>, number] {
    const ref = useRef<HTMLDivElement | null>(null);
    const [width, setWidth] = useState(720);
    useEffect(() => {
        const node = ref.current;
        if (!node || typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver((entries) => {
            const next = Math.round(entries[0]?.contentRect.width ?? 0);
            if (next > 0) setWidth(next);
        });
        observer.observe(node);
        return () => observer.disconnect();
    }, []);
    return [ref, width];
}

const NARROW = 560;
const LABEL_W = 128;
const STEP_H = 76;
const LANE_H = 50;
const LANE_LABEL_H = 16;
const AXIS_H = 22;
const CHAR_W = 6.4;

function hourLabel(minute: number): string {
    return `${String(Math.floor(minute / 60)).padStart(2, '0')}:00`;
}

function tickTitle(tick: Tick): string {
    const e = tick.event;
    return [
        kyivClock(e.scanned_at),
        serialForPeople(e.serial),
        eventStageLabel(e.stage),
        e.battery_name,
        e.interval_seconds != null && !e.is_break
            ? `${stepText(Math.round(e.interval_seconds))} на виріб`
            : null,
    ]
        .filter(Boolean)
        .join(' · ');
}

interface StripProps {
    model: DayModel;
    width: number;
    selected: number | null;
    onSelect: (index: number) => void;
}

function Strip({ model, width, selected, onSelect }: StripProps) {
    const hatch = useId().replace(/:/g, '');
    const narrow = width < NARROW;
    const x0 = narrow ? 4 : LABEL_W + 8;
    const x1 = width - 12;
    const span = Math.max(1, model.to - model.from);
    const x = (minute: number) => x0 + ((minute - model.from) / span) * (x1 - x0);

    const hasSteps = model.steps.length > 0;
    const stepTop = 8;
    const lanesTop = hasSteps ? stepTop + STEP_H + 10 : 4;
    const laneH = LANE_H + (narrow ? LANE_LABEL_H : 0);
    const lanesBottom = lanesTop + model.lanes.length * laneH;
    const height = lanesBottom + AXIS_H;

    const yMax = Math.max(1, ...model.steps.map((s) => Math.max(s.total, s.norm ?? 0)));
    const y = (count: number) => stepTop + STEP_H - (count / yMax) * (STEP_H - 12);

    // Hour labels thin out when they would touch.
    const hourPx = (60 / span) * (x1 - x0);
    const hourEvery = hourPx < 40 ? 2 : 1;

    const laneTop = (lane: number) => lanesTop + lane * laneH + (narrow ? LANE_LABEL_H : 0);

    // Two counts that end close together would print their totals over each
    // other: the lower label moves down until the two are a line apart.
    const endLabelY = new Map<TempoFamily, number>();
    const ends = model.steps
        .map((step) => ({ family: step.family, at: y(step.total) - 4 }))
        .sort((a, b) => a.at - b.at);
    let previous = -Infinity;
    for (const end of ends) {
        const at = Math.max(end.at, previous + 12);
        endLabelY.set(end.family, at);
        previous = at;
    }
    const withNorm = model.steps.filter((s) => s.norm !== null).map((s) => s.family);
    const normIndex = (family: TempoFamily) => Math.max(0, withNorm.indexOf(family));

    return (
        <svg
            viewBox={`0 0 ${width} ${height}`}
            width="100%"
            height={height}
            role="img"
            aria-label="Стрічка дня: сканування за столами, пачки, перерви й рахунок проти норми"
            className="block select-none"
        >
            <defs>
                <pattern
                    id={hatch}
                    width="6"
                    height="6"
                    patternUnits="userSpaceOnUse"
                    patternTransform="rotate(45)"
                >
                    <line
                        x1="0"
                        y1="0"
                        x2="0"
                        y2="6"
                        style={{ stroke: 'var(--color-ink-subtle)' }}
                        strokeWidth="1.5"
                    />
                </pattern>
            </defs>

            {/* The plant's deducted breaks, behind everything. */}
            {model.bands.map((band) => {
                const bx = x(band.from);
                const bw = Math.max(1, x(band.to) - bx);
                return (
                    <g key={`${band.name}-${band.from}`} data-testid="schedule-band">
                        <rect
                            x={bx}
                            y={stepTop}
                            width={bw}
                            height={lanesBottom - stepTop}
                            style={{ fill: 'var(--color-surface-hover)' }}
                        />
                        {bw > band.name.length * CHAR_W && (
                            <text
                                x={bx + bw / 2}
                                y={lanesBottom - 4}
                                textAnchor="middle"
                                fontSize="11"
                                style={{ fill: 'var(--color-ink-muted)' }}
                            >
                                {band.name}
                            </text>
                        )}
                        <title>{`${band.name}, перерва за розкладом`}</title>
                    </g>
                );
            })}

            {/* The count so far per family, against the article's norm. */}
            {model.steps.map((step) => {
                const color = familyColor(step.family);
                let d = `M ${x(model.from)} ${y(0)}`;
                for (const point of step.points) {
                    d += ` H ${x(point.minute)} V ${y(point.count)}`;
                }
                d += ` H ${x(model.to)}`;
                return (
                    <g key={step.family} data-testid={`step-${step.family}`}>
                        {step.norm !== null && (
                            <g data-testid={`norm-${step.family}`}>
                                <line
                                    x1={x0}
                                    x2={x1}
                                    y1={y(step.norm)}
                                    y2={y(step.norm)}
                                    strokeDasharray="4 3"
                                    strokeWidth="1"
                                    style={{ stroke: color }}
                                />
                                <text
                                    x={x0 + 4}
                                    y={
                                        y(step.norm) +
                                        (normIndex(step.family) === 0
                                            ? -3
                                            : 12 * normIndex(step.family))
                                    }
                                    textAnchor="start"
                                    fontSize="11"
                                    style={{ fill: 'var(--color-ink-muted)' }}
                                >
                                    {withNorm.length > 1
                                        ? `${TEMPO_FAMILY_LABELS[step.family]}: норма ${step.norm}`
                                        : `норма ${step.norm}`}
                                </text>
                            </g>
                        )}
                        <path d={d} fill="none" strokeWidth="2" style={{ stroke: color }} />
                        {(() => {
                            const end = step.points[step.points.length - 1];
                            if (!end) return null;
                            const ex = x(end.minute);
                            const late = ex > x0 + (x1 - x0) * 0.7;
                            return (
                                <text
                                    x={late ? ex - 4 : ex + 4}
                                    y={endLabelY.get(step.family) ?? y(end.count) - 4}
                                    textAnchor={late ? 'end' : 'start'}
                                    fontSize="11"
                                    style={{ fill: 'var(--color-ink)' }}
                                >
                                    {`${TEMPO_FAMILY_LABELS[step.family]}: ${step.total}`}
                                </text>
                            );
                        })()}
                    </g>
                );
            })}
            {hasSteps && !narrow && (
                <text
                    x={LABEL_W}
                    y={stepTop + STEP_H / 2}
                    textAnchor="end"
                    fontSize="11"
                    style={{ fill: 'var(--color-ink-muted)' }}
                >
                    Рахунок за день
                </text>
            )}

            {model.lanes.map((lane, index) => {
                const top = laneTop(index);
                return (
                    <g key={lane.key || 'off'} data-testid="lane">
                        <line
                            x1={x0}
                            x2={x1}
                            y1={top + LANE_H - 6}
                            y2={top + LANE_H - 6}
                            strokeWidth="1"
                            style={{ stroke: 'var(--color-line)' }}
                        />
                        <text
                            x={narrow ? x0 : LABEL_W}
                            y={narrow ? top - 4 : top + 34}
                            textAnchor={narrow ? 'start' : 'end'}
                            fontSize="12"
                            style={{ fill: 'var(--color-ink)' }}
                        >
                            {narrow ? lane.short : lane.label}
                        </text>
                    </g>
                );
            })}

            {model.gaps.map((gap) => {
                const top = laneTop(gap.lane);
                const gx = x(gap.from);
                const gw = Math.max(1, x(gap.to) - gx);
                return (
                    <g key={`gap-${gap.lane}-${gap.from}`} data-testid="break-gap">
                        <rect x={gx} y={top + 20} width={gw} height={20} fill={`url(#${hatch})`} />
                        {gw > gap.text.length * CHAR_W && (
                            <text
                                x={gx + gw / 2}
                                y={top + 12}
                                textAnchor="middle"
                                fontSize="11"
                                style={{ fill: 'var(--color-ink-muted)' }}
                            >
                                {gap.text}
                            </text>
                        )}
                        <title>{gap.text}</title>
                    </g>
                );
            })}

            {model.piles.map((pile) => {
                const top = laneTop(pile.lane);
                const px = x(pile.from) - 3;
                const pw = Math.max(6, x(pile.to) - x(pile.from) + 6);
                const fits = pile.text.length * CHAR_W < Math.max(pw, 120);
                return (
                    <g key={`pile-${pile.head}`} data-testid="pile">
                        <path
                            d={`M ${px} ${top + 19} V ${top + 15} H ${px + pw} V ${top + 19}`}
                            fill="none"
                            strokeWidth="1.5"
                            style={{ stroke: 'var(--color-ink-muted)' }}
                        />
                        <text
                            x={px}
                            y={top + 11}
                            fontSize="11"
                            style={{ fill: 'var(--color-ink)' }}
                        >
                            {fits ? pile.text : `${pile.size} шт`}
                        </text>
                        <title>{pile.text}</title>
                    </g>
                );
            })}

            {model.ticks.map((tick, index) => {
                const top = laneTop(tick.lane);
                const tx = x(tick.minute);
                const active = index === selected;
                const color = tick.defect ? 'var(--color-danger)' : familyColor(tick.family);
                return (
                    <g
                        key={tick.event.id ?? `${tick.event.serial}-${tick.event.scanned_at}`}
                        data-testid="tick"
                        role="button"
                        tabIndex={0}
                        aria-label={tickTitle(tick)}
                        onMouseEnter={() => onSelect(index)}
                        onFocus={() => onSelect(index)}
                        onClick={() => onSelect(index)}
                        className="cursor-pointer outline-none"
                    >
                        <rect
                            x={tx - 5}
                            y={top + 18}
                            width={10}
                            height={26}
                            style={{ fill: 'transparent' }}
                        />
                        <line
                            x1={tx}
                            x2={tx}
                            y1={tick.defect ? top + 18 : top + 22}
                            y2={top + 40}
                            strokeWidth={active ? 4 : 2}
                            style={{ stroke: active ? 'var(--color-ink)' : color }}
                        />
                        {model.manyArticles && (
                            <line
                                data-testid="article-underline"
                                x1={tx - 2}
                                x2={tx + 2}
                                y1={top + 42}
                                y2={top + 42}
                                strokeWidth="3"
                                style={{
                                    stroke:
                                        tick.event.battery_color?.bg ?? 'var(--color-line-strong)',
                                }}
                            />
                        )}
                    </g>
                );
            })}

            <line
                x1={x0}
                x2={x1}
                y1={lanesBottom + 2}
                y2={lanesBottom + 2}
                strokeWidth="1"
                style={{ stroke: 'var(--color-line-strong)' }}
            />
            {model.hours.map((minute, i) => (
                <g key={minute}>
                    <line
                        x1={x(minute)}
                        x2={x(minute)}
                        y1={lanesBottom + 2}
                        y2={lanesBottom + 6}
                        strokeWidth="1"
                        style={{ stroke: 'var(--color-line-strong)' }}
                    />
                    {i % hourEvery === 0 && (
                        <text
                            x={Math.min(Math.max(x(minute), 16), width - 16)}
                            y={lanesBottom + 18}
                            textAnchor="middle"
                            fontSize="11"
                            className="tnum"
                            style={{ fill: 'var(--color-ink-muted)' }}
                        >
                            {hourLabel(minute)}
                        </text>
                    )}
                </g>
            ))}
        </svg>
    );
}

function Figures({ data, model }: { data: DayInput; model: DayModel }) {
    const units = model.ticks.filter((t) => t.family !== null && t.event.counted !== false).length;
    const tempo = data.tempo;
    const dayNorm = data.day_norm;
    const mixed = (data.norm_articles ?? []).filter(
        (a) => data.family_norms?.[a.family] === null && a.norm !== null,
    );
    const rows: [string, string][] = [
        ['Виробів за сканами', String(units)],
        [
            'Темп, медіана',
            tempo
                ? `${perPack(tempo.median_seconds)} (${TEMPO_FAMILY_LABELS[tempo.stage].toLowerCase()}, з ${tempo.n})`
                : 'менше двох інтервалів — темпу немає',
        ],
        [
            'Перерви',
            tempo && tempo.breaks > 0
                ? `${tempo.breaks}, разом ${spanText(tempo.break_seconds)}`
                : 'не було',
        ],
        [
            'Норма дня',
            dayNorm?.percent != null ? `${Math.round(dayNorm.percent)} %` : 'норму не задано',
        ],
        [
            'Баланс дня',
            dayNorm?.delta_percent != null ? deltaText(dayNorm.delta_percent) : 'без норми',
        ],
    ];
    return (
        <div className="flex flex-col gap-2">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-3 lg:grid-cols-5">
                {rows.map(([label, value]) => (
                    <div key={label} className="flex flex-col">
                        <dt className="text-xs text-ink-muted">{label}</dt>
                        <dd className="tnum text-sm font-semibold text-ink">{value}</dd>
                    </div>
                ))}
            </dl>
            {mixed.length > 0 && (
                <p className="text-xs text-ink-muted">
                    {`Норма різна для виробів, лінії норми немає: ${mixed
                        .map((a) => `${a.battery_name} — ${a.norm}`)
                        .join(', ')}`}
                </p>
            )}
        </div>
    );
}

function Legend({ model }: { model: DayModel }) {
    const families = [...new Set(model.ticks.filter((t) => !t.defect).map((t) => t.family))].filter(
        (f): f is TempoFamily => f !== null,
    );
    const hasDefect = model.ticks.some((t) => t.defect);
    return (
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted">
            {families.map((family) => (
                <li key={family} className="flex items-center gap-1.5">
                    <span
                        aria-hidden="true"
                        className="inline-block h-3 w-0.5"
                        style={{ backgroundColor: familyColor(family) }}
                    />
                    {TEMPO_FAMILY_LABELS[family]}
                </li>
            ))}
            {hasDefect && (
                <li className="flex items-center gap-1.5">
                    <span aria-hidden="true" className="inline-block h-3 w-0.5 bg-danger" />
                    Брак
                </li>
            )}
            {model.bands.length > 0 && (
                <li className="flex items-center gap-1.5">
                    <span aria-hidden="true" className="inline-block h-3 w-3 bg-surface-hover" />
                    Перерва за розкладом
                </li>
            )}
        </ul>
    );
}

interface DayTimelineProps {
    data: DayInput;
    /** The ISO day drawn — the empty sentence names it, and a new day replays the fade. */
    day: string;
}

/** The strip, its legend, the tapped scan's line and the day's figures. */
export default function DayTimeline({ data, day }: DayTimelineProps) {
    const [ref, width] = useWidth();
    // The tapped tick belongs to its day: a new day starts with none.
    const [picked, setPicked] = useState<{ day: string; index: number } | null>(null);
    const selected = picked?.day === day ? picked.index : null;
    const setSelected = (index: number | null) => setPicked(index === null ? null : { day, index });
    const model = buildDay(data);
    const fade = prefersReducedMotion() ? '' : 'animate-day-fade';

    if (!model) {
        const mark = attendanceText(data.attendance);
        const door = data.attendance?.start ? `прохід о ${kyivClock(data.attendance.start)}` : null;
        return (
            <div key={day} className={fade} data-testid="day-empty">
                <p className="text-sm text-ink-muted">
                    {[`Сканів за ${formatFullDate(day)} немає`, mark, door]
                        .filter(Boolean)
                        .join(' · ')}
                </p>
            </div>
        );
    }

    const tick = selected !== null ? model.ticks[selected] : undefined;
    return (
        <div key={day} ref={ref} className={`flex flex-col gap-3 ${fade}`} data-testid="day-strip">
            <Legend model={model} />
            <Strip model={model} width={width} selected={selected} onSelect={setSelected} />
            <p className="tnum min-h-5 text-sm text-ink" aria-live="polite">
                {tick ? (
                    tickTitle(tick)
                ) : (
                    <span className="text-ink-muted">
                        Наведіть на позначку скану або торкніться її — тут з’явиться час, номер,
                        етап і виріб.
                    </span>
                )}
            </p>
            <Figures data={data} model={model} />
        </div>
    );
}
