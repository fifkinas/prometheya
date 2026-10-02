/**
 * «До норми» in the floor's words («У-5», «У-5a», 02.10.2026).
 *
 * The server counts the norm down for the task the person is on now
 * (`Backend/core/norms.py::norm_clock`): what is left in units of the article
 * in hand, that many units at the person's own median between scans, and the
 * hour that lands on. These are the sentences every screen reads it in — the
 * cabinet, the seat header on a station and the people board — so a number
 * never says one thing on the phone and another on the wall.
 *
 * Nothing here guesses. A card without a norm for the task says so; a day with
 * fewer than two intervals has no tempo and says that; the premium is a
 * display the payroll does not pay, and its sentence says that too.
 */

import { spanText, tempoText } from './tempo';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import type { NormClock } from '@/api/production.api';

const TASK_WORDS: Record<NormClock['task'], string> = {
    assembly: 'збирання',
    welding: 'зварювання',
    soldering: 'паяння',
    testing: 'ВТК',
};

/** «≈ 1 год 05 хв» — the time left, whole minutes; under a minute is «менше хвилини». */
function leftText(seconds: number): string {
    if (seconds < 60) return 'менше хвилини';
    return `≈ ${spanText(seconds)}`;
}

/** «0,40 норми» — a segment's share of the day, two decimals, the comma the floor writes. */
export function fractionText(fraction: number): string {
    return `${fraction.toFixed(2).replace('.', ',')} норми`;
}

/** Hryvnias from kopecks, the plant's way: «₴1 500» or «₴37,50». */
function money(kopecks: number): string {
    const whole = Math.floor(kopecks / 100);
    const rest = kopecks % 100;
    const grouped = whole.toLocaleString('uk-UA').replace(/\u00a0/g, ' ');
    return rest ? `₴${grouped},${String(rest).padStart(2, '0')}` : `₴${grouped}`;
}

export interface ClockLines {
    /** The headline: what is left, or that the norm is closed, or why there is no clock. */
    main: string;
    /** Smaller lines under it, in reading order. */
    details: string[];
}

/**
 * The clock as sentences. `own` is the cabinet («за вашим темпом»); the wall
 * and the board speak of the person in the third person and never carry money
 * (the server leaves it off the wall, and `own: false` drops it here too).
 */
export function clockLines(clock: NormClock, own: boolean): ClockLines {
    const article = clock.battery_name;
    const task = TASK_WORDS[clock.task];
    if (clock.norm === null) {
        return { main: `Норму ${task} для ${article} не задано`, details: [] };
    }
    const details: string[] = [];
    const left = clock.packs_left ?? 0;
    let main: string;
    if (left > 0) {
        if (clock.seconds_left !== null && clock.tempo_seconds !== null) {
            const at = clock.finish_at ? ` — о ${kyivClock(clock.finish_at)}` : '';
            main = `До норми ${leftText(clock.seconds_left)}${at}`;
            details.push(
                `ще ${left} шт ${article} · ${own ? 'ваш темп' : 'темп'} ${tempoText(clock.tempo_seconds)}/шт`,
            );
        } else {
            main = `До норми ще ${left} шт ${article}`;
            details.push('темп ще не виміряно — потрібно щонайменше три сканування');
        }
    } else {
        main = 'Норму виконано';
        if (clock.packs_to_premium !== null) {
            details.push(`до премії ще ${clock.packs_to_premium} шт`);
        }
    }
    if ((clock.over_norm_units ?? 0) > 0) {
        details.push(`понад норму: ${clock.over_norm_units} шт`);
        if (own && clock.rate_missing) {
            details.push(`ставку для ${article} не задано`);
        } else if (own && (clock.bonus_kopecks ?? 0) > 0) {
            details.push(`премія ≈ ${money(clock.bonus_kopecks ?? 0)} — показ, не нарахування`);
        }
    }
    return { main, details };
}

/** «08:05–14:30 · 3S4P × 60 · 0,40 норми» — one segment of the day. */
export function segmentText(segment: NormClock['segments'][number]): string {
    const span = `${kyivClock(segment.start)}–${kyivClock(segment.end)}`;
    const share = segment.fraction === null ? 'норму не задано' : fractionText(segment.fraction);
    return `${span} · ${segment.battery_name} × ${segment.packs} · ${share}`;
}

/** The board's cell: «≈ 1 год 05 хв», «12 шт», «виконано», or a dash with nothing to count. */
export function boardCell(clock: NormClock | null | undefined): string {
    if (!clock) return '—';
    if (clock.norm === null) return '—';
    const left = clock.packs_left ?? 0;
    if (left === 0) return 'виконано';
    if (clock.seconds_left !== null) return leftText(clock.seconds_left);
    return `${left} шт`;
}
