import type { BatteryColor } from '@/lib/batteryColor';
import { perPack, spanText, type TempoFamily } from '@/features/production/tempo';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';

/**
 * A person's day as a strip («КЯ-15», owner 28.10.2026): the server's day read
 * reshaped into what the drawing places. Nothing here counts or times
 * anything — the per-pack seconds, the break marks, the piles, the norms and
 * the day's percent all arrive computed (`Backend/core/tempo.py`,
 * `norms_service.day_norms`); this file only decides where each one sits.
 *
 * The x-axis is minutes of the Kyiv wall clock on the day drawn: a scan is a
 * fact on the floor's clock, and the plant's scheduled breaks are written in
 * that clock («12:00–12:30»), so both land on one axis without an offset.
 */

export interface TimelineEvent {
    id?: number | undefined;
    serial: string;
    battery_name: string;
    stage: string;
    workplace_code: string | null;
    scanned_at: string;
    interval_seconds?: number | null | undefined;
    is_break?: boolean | undefined;
    batch_size?: number | null | undefined;
    batch_head?: number | null | undefined;
    counted?: boolean | undefined;
    family?: TempoFamily | null | undefined;
    workplace_label?: string | null | undefined;
    battery_id?: number | undefined;
    battery_color?: BatteryColor | null | undefined;
}

export interface ScheduledBreak {
    name: string;
    start: string;
    end: string;
    deducted: boolean;
}

export interface DayAttendance {
    is_present: boolean | null;
    hours: number | null;
    minutes: number | null;
    start: string | null;
}

/** The fields of either day read the strip uses: management's and the phone's own. */
export interface DayInput {
    events: TimelineEvent[];
    tempo?:
        | {
              stage: TempoFamily;
              n: number;
              median_seconds: number;
              break_seconds: number;
              breaks: number;
          }
        | null
        | undefined;
    breaks_schedule?: ScheduledBreak[] | undefined;
    family_norms?: Record<string, number | null> | undefined;
    norm_articles?:
        | { family: TempoFamily; battery_name: string; count: number; norm: number | null }[]
        | undefined;
    day_norm?:
        | {
              percent: number | null;
              without_norm: number;
              delta_percent: number | null;
              source: string;
          }
        | undefined;
    attendance?: DayAttendance | null | undefined;
}

/** The margin before the first scan and after the last, in minutes. */
export const PAD_MINUTES = 15;

/** The line's order, as the server's `FAMILY_ORDER`. */
export const FAMILY_ORDER: readonly TempoFamily[] = ['assembled', 'welded', 'soldered', 'testing'];

const CLOCK = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
});

/** Minutes past Kyiv midnight of the moment, with seconds as a fraction. */
export function kyivMinute(iso: string): number | null {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return null;
    const parts = Object.fromEntries(CLOCK.formatToParts(at).map((p) => [p.type, p.value]));
    return Number(parts.hour) * 60 + Number(parts.minute) + Number(parts.second) / 60;
}

/** «12:30» as minutes past midnight; null for anything else. */
export function clockMinute(hm: string): number | null {
    const match = /^(\d{1,2}):(\d{2})/.exec(hm);
    if (!match) return null;
    return Number(match[1]) * 60 + Number(match[2]);
}

export interface Lane {
    key: string;
    /** «Зварка 1_0» — the table's own name, at 1440 px. */
    label: string;
    /** The table code, at 375 px. */
    short: string;
}

export interface Tick {
    event: TimelineEvent;
    lane: number;
    minute: number;
    family: TempoFamily | null;
    defect: boolean;
}

export interface Pile {
    head: number;
    lane: number;
    from: number;
    to: number;
    size: number;
    /** «7 шт · 35 хв · 5,0 хв/шт», or «7 шт» for a pile the tempo does not time. */
    text: string;
}

export interface BreakGap {
    lane: number;
    from: number;
    to: number;
    /** «перерва 32 хв». */
    text: string;
}

export interface Band {
    name: string;
    from: number;
    to: number;
}

export interface Step {
    family: TempoFamily;
    /** The cumulative count after each counted scan, in time order. */
    points: { minute: number; count: number }[];
    total: number;
    /** The article's norm for the family, or null when the day's articles differ. */
    norm: number | null;
}

export interface DayModel {
    from: number;
    to: number;
    hours: number[];
    lanes: Lane[];
    ticks: Tick[];
    piles: Pile[];
    gaps: BreakGap[];
    bands: Band[];
    steps: Step[];
    /** More than one article that day: the «Ж-8» colour goes under each tick. */
    manyArticles: boolean;
}

const OFF_TABLE = 'Поза столом';

/** «7 шт · 35 хв · 5,0 хв/шт» — a pile's size, the time it took and the per-pack time. */
export function pileText(head: TimelineEvent, size: number): string {
    if (head.interval_seconds == null || head.is_break) return `${size} шт`;
    return `${size} шт · ${spanText(head.interval_seconds * size)} · ${perPack(head.interval_seconds)}`;
}

/** The strip's layout for one day, or null for a day with nothing to draw. */
export function buildDay(input: DayInput): DayModel | null {
    const placed = input.events
        .map((event) => ({ event, minute: kyivMinute(event.scanned_at) }))
        .filter((row): row is { event: TimelineEvent; minute: number } => row.minute !== null)
        .sort((a, b) => a.minute - b.minute || (a.event.id ?? 0) - (b.event.id ?? 0));
    const first = placed[0];
    const last = placed[placed.length - 1];
    if (!first || !last) return null;

    let from = first.minute - PAD_MINUTES;
    const door = input.attendance?.start ? kyivMinute(input.attendance.start) : null;
    if (door !== null && door < from) from = door;
    from = Math.max(0, Math.floor(from));
    const to = Math.min(24 * 60, Math.ceil(last.minute + PAD_MINUTES));

    const hours: number[] = [];
    for (let h = Math.ceil(from / 60) * 60; h <= to; h += 60) hours.push(h);

    const lanes: Lane[] = [];
    const laneOf = new Map<string, number>();
    for (const { event } of placed) {
        const key = event.workplace_code ?? '';
        if (!laneOf.has(key)) {
            laneOf.set(key, lanes.length);
            lanes.push({
                key,
                label: event.workplace_label ?? event.workplace_code ?? OFF_TABLE,
                short: event.workplace_code ?? OFF_TABLE,
            });
        }
    }

    const ticks: Tick[] = placed.map(({ event, minute }) => ({
        event,
        lane: laneOf.get(event.workplace_code ?? '') ?? 0,
        minute,
        family: event.family ?? null,
        defect: event.stage === 'tested_defect',
    }));

    // A break is the gap before the scan that carries the mark, back to the
    // previous scan at the same table: that is the gap the tempo judged.
    const gaps: BreakGap[] = [];
    const previousAt = new Map<number, number>();
    for (const tick of ticks) {
        const before = previousAt.get(tick.lane);
        const seconds = tick.event.interval_seconds;
        if (tick.event.is_break && seconds != null && before !== undefined) {
            gaps.push({
                lane: tick.lane,
                from: before,
                to: tick.minute,
                text: `перерва ${spanText(seconds * (tick.event.batch_size ?? 1))}`,
            });
        }
        previousAt.set(tick.lane, tick.minute);
    }

    const members = new Map<number, Tick[]>();
    for (const tick of ticks) {
        const head = tick.event.batch_head;
        if (head == null) continue;
        const list = members.get(head) ?? [];
        list.push(tick);
        members.set(head, list);
    }
    const piles: Pile[] = [];
    for (const [head, list] of members) {
        const opening = list.find((tick) => tick.event.id === head) ?? list[0];
        const closing = list[list.length - 1];
        if (!opening || !closing || list.length < 2) continue;
        piles.push({
            head,
            lane: opening.lane,
            from: list[0]?.minute ?? opening.minute,
            to: closing.minute,
            size: list.length,
            text: pileText(opening.event, list.length),
        });
    }

    const bands: Band[] = [];
    for (const rule of input.breaks_schedule ?? []) {
        if (!rule.deducted) continue;
        const start = clockMinute(rule.start);
        const end = clockMinute(rule.end);
        if (start === null || end === null || end <= from || start >= to) continue;
        bands.push({ name: rule.name, from: Math.max(start, from), to: Math.min(end, to) });
    }

    const steps: Step[] = [];
    for (const family of FAMILY_ORDER) {
        const counted = ticks.filter(
            (tick) => tick.family === family && tick.event.counted !== false,
        );
        if (counted.length === 0) continue;
        steps.push({
            family,
            points: counted.map((tick, index) => ({ minute: tick.minute, count: index + 1 })),
            total: counted.length,
            norm: input.family_norms?.[family] ?? null,
        });
    }

    const articles = new Set(placed.map(({ event }) => event.battery_id ?? event.battery_name));
    return {
        from,
        to,
        hours,
        lanes,
        ticks,
        piles,
        gaps,
        bands,
        steps,
        manyArticles: articles.size > 1,
    };
}

/** «явка: 9 год», «явка: 8 год 30 хв», «явка: відсутність» — the mark, said on an empty day too. */
export function attendanceText(attendance: DayAttendance | null | undefined): string | null {
    if (attendance?.is_present == null) return null;
    if (!attendance.is_present) return 'явка: відсутність';
    const hours = attendance.hours ?? 0;
    const minutes = attendance.minutes ?? 0;
    return minutes ? `явка: ${hours} год ${minutes} хв` : `явка: ${hours} год`;
}

/** «+5 %», «−75 %» — the balance's Δ of the day, with a real minus. */
export function deltaText(delta: number): string {
    const value = Math.round(delta);
    if (value > 0) return `+${value} %`;
    if (value < 0) return `−${Math.abs(value)} %`;
    return '0 %';
}

/**
 * ‹ and › — the nearest day with scans before and after `day`, or null.
 * `days` are ISO dates; a lexical comparison of ISO dates is a date one.
 */
export function neighbourDays(
    days: readonly { day: string; count: number }[],
    day: string,
): { previous: string | null; next: string | null } {
    let previous: string | null = null;
    let next: string | null = null;
    for (const { day: d, count } of days) {
        if (count <= 0) continue;
        if (d < day && (previous === null || d > previous)) previous = d;
        if (d > day && (next === null || d < next)) next = d;
    }
    return { previous, next };
}

/**
 * How far either way the day picker's arrows look for a day with scans
 * («КЯ-15»): 45 days back and 45 forward is 91 days, inside the server's
 * 92-day range.
 */
export const DAYS_WINDOW = 45;

/** The range the days read is asked for around `day`, never past today. */
export function daysWindow(day: string): { from: string; to: string } {
    const today = todayKyivISO();
    const ahead = daysBeforeISO(day, -DAYS_WINDOW);
    return { from: daysBeforeISO(day, DAYS_WINDOW), to: ahead > today ? today : ahead };
}
