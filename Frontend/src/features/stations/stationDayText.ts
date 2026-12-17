import type { NextBreak, StationBatch, StationDay, StationView } from '@/api/production.api';
import { plural } from '@/lib/plural';
import { shortSerial } from '@/lib/serial';

/*
 * The words of the station's day («Р-27», pass 1): the person column's
 * figures and the header strip's lines, kept apart from the components so
 * both can be tested as plain functions.
 */

/** «68,3» — one decimal with the Ukrainian comma; a whole number without it. */
export function decimalUk(value: number): string {
    return Number.isInteger(value) ? String(value) : value.toFixed(1).replace('.', ',');
}

/**
 * How much of one «Заряд» segment is filled, 0…1 («Р-27g»): segment `index`
 * holds the percent from index × 10 to index × 10 + 10, so the segment in
 * progress fills partly and every scan moves it (89 % is eight full segments
 * and the ninth nine tenths).
 */
export function segmentFill(percent: number, index: number): number {
    return Math.max(0, Math.min(1, percent / 10 - index));
}

/**
 * Pieces of the article in hand made past the norm: the whole part of
 * (percent − 100) / 100 × its norm. Null under one piece and when the article
 * has no norm — the line is then not drawn at all.
 */
export function overNormPieces(day: StationDay): number | null {
    if (day.percent === null || day.percent <= 100 || day.norm === null) return null;
    // A hair over the whole, so 125,0 % of 4 reads one piece and not a float's 0,999….
    const pieces = Math.floor(((day.percent - 100) / 100) * day.norm + 1e-9);
    return pieces >= 1 ? pieces : null;
}

/** «ЗВ-3»: the free packing table's one figure — the packs packed at it today. */
export const PACKED_TODAY = 'Упаковано на цьому столі сьогодні';

/** The table's own count for today, in the words of its stage. */
export function tableDayText(view: StationView): string {
    const t = view.today;
    switch (view.effective_kind) {
        case 'packing':
            return `${t.packed ?? 0} упаковано`;
        case 'assembly':
            return `${t.assembled} зібрано · ${t.printed} ${plural(t.printed, 'етикетка', 'етикетки', 'етикеток')}`;
        case 'welding':
            return `${t.welded} зварено`;
        case 'soldering':
            return `${t.soldered} спаяно`;
        case 'testing':
            return `${t.tested_ok} готово · ${t.tested_defect} брак`;
        default:
            return '-';
    }
}

/** «1 год 5 хв», «42 хв» — the minutes a break is away. */
export function minutesText(minutes: number): string {
    if (minutes < 60) return `${minutes} хв`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest === 0 ? `${hours} год` : `${hours} год ${rest} хв`;
}

/**
 * The break on the strip («Р-27», the owner's note 2 of 07.11.2026): how long
 * until the next one, the end of the one in progress, or that none is left.
 */
export function breakText(next: NextBreak | null | undefined): string {
    if (!next) return 'Перерв сьогодні більше немає';
    if (next.now) return `Перерва до ${next.ends} · сканування працює`;
    return `До перерви ${minutesText(next.minutes_left)}`;
}

/** «Останній друк 11:52 — № 2893–2912, 20 етикеток»: the last print job, read off the batch. */
export function lastPrintText(batch: StationBatch): string {
    const numbers = batch.labels.map((label) => shortSerial(label.serial));
    const sorted = [...numbers].sort((a, b) => Number(a) - Number(b));
    const range =
        sorted.length === 0
            ? ''
            : sorted.length === 1
              ? ` - № ${sorted[0]}`
              : ` - № ${sorted[0]}-${sorted[sorted.length - 1]}`;
    return `Останній друк ${batch.printed_at}${range}, ${batch.printed} ${plural(batch.printed, 'етикетка', 'етикетки', 'етикеток')}`;
}
