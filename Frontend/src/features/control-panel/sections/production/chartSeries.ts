import type { PersonNormBalance, ProductionCharts } from '@/api/productionCharts.api';
import { REFUSAL_REASONS, REFUSAL_WORDS } from '@/features/production/refusals';
import { stageColor, type BarStage } from '@/features/production/stageColors';
import { EVENT_STAGE_LABELS } from '@/features/production/stageLabels';
import { TEMPO_FAMILY_LABELS, tempoText } from '@/features/production/tempo';
import { daysBeforeISO, formatStartDate } from '@/lib/date';

/**
 * «Графіки» («КЯ-6», 25.10.2026): the server's series reshaped into the rows
 * a chart and its table both draw from. Nothing here counts anything — every
 * value is a number the read sent; this file only decides which row it sits
 * in, which colour stands for which entity, and what an empty answer is.
 *
 * Colours are the eight `--p-chart-*` tokens in their fixed order. A refusal
 * class, a person keeps its slot for as long as the answer lists it, so a
 * colour names the entity and never its rank. A series that is a stage takes
 * the stage's own token instead («ЗВ-2a», `features/production/stageColors`).
 */

/** Past the eighth a series folds into a table; a ninth hue is never invented. */
export const MAX_SERIES = 8;

/** The token of a slot, 0-based; a slot outside the eight falls back to the first. */
export function chartColor(slot: number): string {
    const n = slot >= 0 && slot < MAX_SERIES ? slot + 1 : 1;
    return `var(--p-chart-${n})`;
}

export interface ChartSeries {
    key: string;
    label: string;
    color: string;
}

/** One x position: its label and a value per series key (null = nothing that day). */
export type ChartRow = { x: string } & Record<string, number | string | null>;

export interface ChartSpec {
    kind: 'bars' | 'lines';
    /** Read aloud to a screen reader in place of the drawing. */
    label: string;
    rows: ChartRow[];
    series: ChartSeries[];
    /** Bars only: the series stand on top of each other. */
    stacked?: boolean;
    /** Bars only: categories down the side, values across («Брак» by cause). */
    horizontal?: boolean;
    /** A level drawn across the plot, the 100 % of a norm. */
    reference?: number;
    /** How a value is said in the tooltip and on the axis. */
    unit: 'count' | 'percent' | 'minutes';
}

/** «12», «84 %», «4,2 хв» — the tooltip and the table say a value the same way. */
export function valueText(value: number, unit: ChartSpec['unit']): string {
    if (unit === 'percent') return `${Math.round(value)} %`;
    if (unit === 'minutes') return tempoText(value * 60);
    return String(value);
}

/**
 * An axis tick: «84 %» on a percent axis, and a number in Ukrainian otherwise —
 * a decimal comma, «0,5», never «0.5» («КЯ-10»: the tempo axis printed «0.0012»).
 */
export function axisTick(value: unknown, unit: ChartSpec['unit']): string {
    if (typeof value !== 'number') return String(value);
    if (unit === 'percent') return `${value} %`;
    return String(value).replace('.', ',');
}

/**
 * Where the 100 % line is drawn («КЯ-10»): recharts drops a reference line
 * that falls outside the axis it computed from the data, so a month under the
 * norm drew no line at all. `extendDomain` stretches the axis to reach it.
 */
export const REFERENCE_OVERFLOW = 'extendDomain' as const;

const OUTPUT_KEYS = ['assembled', 'welded', 'soldered', 'tested_ok'] as const;

/**
 * «ЗВ-2a»: a series that IS a stage takes the stage's colour, not a slot —
 * the order's bar, «Огляд» and a person's day strip say the same colour.
 */
export const OUTPUT_STAGE: Record<(typeof OUTPUT_KEYS)[number], BarStage> = {
    assembled: 'assembled',
    welded: 'welded',
    soldered: 'soldered',
    tested_ok: 'ready',
};

/** (1) Output per day, stacked by stage — every day of the period, a quiet day a zero. */
export function outputSpec(charts: ProductionCharts): ChartSpec | null {
    const total = charts.output_by_day.reduce(
        (sum, day) => sum + OUTPUT_KEYS.reduce((s, key) => s + day[key], 0),
        0,
    );
    if (total === 0) return null;
    return {
        kind: 'bars',
        stacked: true,
        unit: 'count',
        label: 'Виготовлено по днях за етапами',
        series: OUTPUT_KEYS.map((key) => ({
            key,
            label: EVENT_STAGE_LABELS[key],
            color: stageColor(OUTPUT_STAGE[key]),
        })),
        rows: charts.output_by_day.map((day) => ({
            x: formatStartDate(day.date),
            date: day.date,
            assembled: day.assembled,
            welded: day.welded,
            soldered: day.soldered,
            tested_ok: day.tested_ok,
        })),
    };
}

type NormPerson = ProductionCharts['norm_by_person_by_day'][number];

/** The days anyone in the answer had a norm, oldest first. */
export function normDates(charts: ProductionCharts): string[] {
    const dates = new Set<string>();
    for (const person of charts.norm_by_person_by_day) {
        for (const day of person.days) dates.add(day.date);
    }
    return [...dates].sort();
}

/** The eight drawn as lines, in the plant's order of people the server kept. */
export function topPeople(charts: ProductionCharts): NormPerson[] {
    return charts.norm_by_person_by_day.filter((person) => person.top).slice(0, MAX_SERIES);
}

function personColor(charts: ProductionCharts, workerId: number): string {
    const index = topPeople(charts).findIndex((person) => person.worker_id === workerId);
    return chartColor(index);
}

/** (2a) The top eight's norm % per day over the period, one line each. */
export function normLinesSpec(charts: ProductionCharts): ChartSpec | null {
    const people = topPeople(charts);
    const dates = normDates(charts);
    if (people.length === 0 || dates.length === 0) return null;
    return {
        kind: 'lines',
        unit: 'percent',
        reference: 100,
        label: 'Відсоток норми по днях, вісім людей з найбільшою кількістю сканів',
        series: people.map((person) => ({
            key: `w${person.worker_id}`,
            label: person.full_name,
            color: personColor(charts, person.worker_id),
        })),
        rows: dates.map((date) => {
            const row: ChartRow = { x: formatStartDate(date), date };
            for (const person of people) {
                row[`w${person.worker_id}`] =
                    person.days.find((day) => day.date === date)?.percent ?? null;
            }
            return row;
        }),
    };
}

export interface PersonPercent {
    worker_id: number;
    full_name: string;
    post_label: string | null;
    percent: number;
}

/** Everyone who had a norm on `date`, in the server's order of people. */
export function normOnDay(charts: ProductionCharts, date: string): PersonPercent[] {
    const out: PersonPercent[] = [];
    for (const person of charts.norm_by_person_by_day) {
        const day = person.days.find((d) => d.date === date);
        if (day) {
            out.push({
                worker_id: person.worker_id,
                full_name: person.full_name,
                post_label: person.post_label,
                percent: day.percent,
            });
        }
    }
    return out;
}

/** (2b) The chosen day's bars for the top eight; everyone else stands in the table under it. */
export function normDaySpec(charts: ProductionCharts, date: string): ChartSpec | null {
    const top = new Set(topPeople(charts).map((person) => person.worker_id));
    const people = normOnDay(charts, date).filter((person) => top.has(person.worker_id));
    if (people.length === 0) return null;
    return {
        kind: 'bars',
        horizontal: true,
        unit: 'percent',
        reference: 100,
        label: `Відсоток норми за ${formatStartDate(date)}`,
        series: [{ key: 'percent', label: 'Норма', color: chartColor(0) }],
        rows: people.map((person) => ({ x: person.full_name, percent: person.percent })),
    };
}

/** «Без причини» — a defect the tester filed without saying why. */
export const NO_REASON = 'Без причини';
/** The producer's column for a defect that names nobody («П-5»). */
export const NOBODY = 'Нікого не названо';

/** (3a) Defects by cause, the most first. */
export function defectsByReasonSpec(charts: ProductionCharts): ChartSpec | null {
    const rows = charts.defects_by_reason.filter((row) => row.count > 0);
    if (rows.length === 0) return null;
    return {
        kind: 'bars',
        horizontal: true,
        unit: 'count',
        label: 'Брак за причинами',
        series: [{ key: 'count', label: 'Брак', color: chartColor(1) }],
        rows: rows.map((row) => ({ x: row.reason ?? NO_REASON, count: row.count })),
    };
}

/** (3b) Defects by whoever made the unit, the nameless last. */
export function defectsByProducerSpec(charts: ProductionCharts): ChartSpec | null {
    const { people, unattributed } = charts.defects_by_producer;
    const rows: ChartRow[] = people
        .filter((person) => person.count > 0)
        .map((person) => ({ x: person.full_name, count: person.count }));
    if (unattributed > 0) rows.push({ x: NOBODY, count: unattributed });
    if (rows.length === 0) return null;
    return {
        kind: 'bars',
        horizontal: true,
        unit: 'count',
        label: 'Брак за тими, хто робив виріб',
        series: [{ key: 'count', label: 'Брак', color: chartColor(1) }],
        rows,
    };
}

/** (4) Refusals per day by class, the last seven days, stacked. */
export function refusalsSpec(charts: ProductionCharts): ChartSpec | null {
    const block = charts.refusals_by_day;
    if (!block.available) return null;
    const merged = block.days.map((day) => {
        const counts: Record<string, number> = {};
        for (const [reason, n] of Object.entries(day.by_reason)) {
            const key = reason in REFUSAL_WORDS ? reason : 'other';
            counts[key] = (counts[key] ?? 0) + n;
        }
        return { date: day.date, counts };
    });
    const present = REFUSAL_REASONS.filter((reason) =>
        merged.some((day) => (day.counts[reason] ?? 0) > 0),
    );
    if (present.length === 0) return null;
    return {
        kind: 'bars',
        stacked: true,
        unit: 'count',
        label: 'Відмови сканера по днях за причинами',
        // The slot is the class's place in the server's list, so «дублікат»
        // is the same colour whichever classes happened this week.
        series: present.map((reason) => ({
            key: reason,
            label: REFUSAL_WORDS[reason],
            color: chartColor(REFUSAL_REASONS.indexOf(reason)),
        })),
        rows: merged.map((day) => {
            const row: ChartRow = { x: formatStartDate(day.date), date: day.date };
            for (const reason of present) row[reason] = day.counts[reason] ?? 0;
            return row;
        }),
    };
}

type TempoLine = ProductionCharts['tempo_by_article_by_week'][number];

/** «PRO-6S3P · Зварювання» — one tempo line. */
export function tempoLabel(line: TempoLine): string {
    return `${line.battery_name} · ${TEMPO_FAMILY_LABELS[line.stage]}`;
}

/** The lines drawn: the eight with the most intervals, kept in the server's order. */
export function tempoLines(charts: ProductionCharts): { drawn: TempoLine[]; rest: TempoLine[] } {
    const all = charts.tempo_by_article_by_week.filter((line) => line.points.length > 0);
    const chosen = new Set(
        [...all]
            .sort((a, b) => b.n - a.n)
            .slice(0, MAX_SERIES)
            .map((line) => `${line.battery_id}:${line.stage}`),
    );
    return {
        drawn: all.filter((line) => chosen.has(`${line.battery_id}:${line.stage}`)),
        rest: all.filter((line) => !chosen.has(`${line.battery_id}:${line.stage}`)),
    };
}

/** (5) The median minutes a pack per article and stage, week by week. */
export function tempoSpec(charts: ProductionCharts): ChartSpec | null {
    const { drawn } = tempoLines(charts);
    if (drawn.length === 0) return null;
    const weeks = [...new Set(drawn.flatMap((line) => line.points.map((p) => p.week)))].sort();
    return {
        kind: 'lines',
        unit: 'minutes',
        label: 'Темп — медіана хвилин на виріб по тижнях',
        series: drawn.map((line, i) => ({
            key: `t${line.battery_id}_${line.stage}`,
            label: tempoLabel(line),
            color: chartColor(i),
        })),
        rows: weeks.map((week) => {
            const row: ChartRow = { x: `з ${formatStartDate(week)}`, week };
            for (const line of drawn) {
                const point = line.points.find((p) => p.week === week);
                row[`t${line.battery_id}_${line.stage}`] = point ? point.median_seconds / 60 : null;
            }
            return row;
        }),
    };
}

/** The person's chart spans a month back from the card's last day, whatever range the card shows. */
export const CHART_DAYS = 30;

/** A person's norm % per day of the last thirty, one bar a day, the 100 % across. */
export function personChartSpec(balance: PersonNormBalance, end: string): ChartSpec | null {
    if (balance.days.length === 0) return null;
    const byDate = new Map(balance.days.map((day) => [day.date, day.percent]));
    return {
        kind: 'bars',
        unit: 'percent',
        reference: 100,
        label: `Відсоток норми по днях за ${CHART_DAYS} днів`,
        series: [{ key: 'percent', label: 'Норма', color: chartColor(0) }],
        rows: Array.from({ length: CHART_DAYS }, (_, i) => {
            const date = daysBeforeISO(end, CHART_DAYS - 1 - i);
            return { x: formatStartDate(date), percent: byDate.get(date) ?? null };
        }),
    };
}

/** (6) Packs sent back through a stage, week by week. */
export function reworksSpec(charts: ProductionCharts): ChartSpec | null {
    if (!charts.reworks_by_week.some((week) => week.count > 0)) return null;
    return {
        kind: 'bars',
        unit: 'count',
        label: 'Повторні проходи по тижнях',
        series: [{ key: 'count', label: 'Повторні проходи', color: chartColor(0) }],
        rows: charts.reworks_by_week.map((week) => ({
            x: `з ${formatStartDate(week.week)}`,
            count: week.count,
        })),
    };
}
