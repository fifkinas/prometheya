import type { BatteryInsight, TempoStage } from '@/api/orderInsight.api';
import type { StockAnswer } from '@/api/orders.api';
import {
    ETA_STAGE,
    isBarStage,
    STAGE_LOOK,
    type BarStage,
} from '@/features/production/stageColors';

import { kyivClock } from '../../production/kyivClock';
import type { Direction } from '../insight/trendWords';
import { pieces } from '../words';

/** The sentences and the small sums of the battery's page («ЗВ-14»). */

type Made = NonNullable<BatteryInsight['made']['data']>;

const DAY_WORDS = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'] as const;

/** «вт» under a column of the week. */
export const dayWord = (iso: string): string =>
    DAY_WORDS[new Date(`${iso}T12:00:00Z`).getUTCDay()] ?? '';

/** «сьогодні до 14:05», and what stands beside it. */
export function madeWords(made: Made, at: string): { today: string; rest: string } {
    const week = made.days.reduce((sum, day) => sum + day.count, 0);
    const before = made.days.at(-2)?.count ?? 0;
    const clock = kyivClock(at);
    const yesterday =
        before === 0
            ? 'Вчора не робили.'
            : `Вчора до ${clock} було ${pieces(made.yesterday_same_time)}.`;
    return {
        today: `сьогодні до ${clock}.`,
        rest: `${yesterday} За ${made.days.length} днів ${pieces(week)}.`,
    };
}

/** The stage of the tempo, of an order or of a person, as the bar names and colours it. */
export function lookOf(stage: string): BarStage | null {
    if (stage === 'testing') return ETA_STAGE.testing;
    return isBarStage(stage) ? stage : null;
}

/** «▲ 11 %» of the pace against the norm; null where either of them is missing. */
export function againstNorm(
    stage: Pick<TempoStage, 'per_hour' | 'norm'>,
): { text: string; direction: Direction; spoken: string } | null {
    if (stage.per_hour === null || stage.norm === null || stage.norm <= 0) return null;
    const percent = Math.round((100 * (stage.per_hour - stage.norm)) / stage.norm);
    if (percent === 0) return { text: 'як норма', direction: 'none', spoken: 'як норма' };
    const up = percent > 0;
    return {
        text: `${up ? '▲' : '▼'} ${Math.abs(percent)} %`,
        direction: up ? 'up' : 'down',
        spoken: `на ${Math.abs(percent)} % ${up ? 'вище' : 'нижче'} норми`,
    };
}

/** The stages nobody scanned in the window, in one sentence instead of a row each. */
export function unscannedWords(stages: readonly TempoStage[]): string | null {
    const words = stages
        .filter((one) => one.why === 'no_scans')
        .map((one) => STAGE_LOOK[lookOf(one.stage) ?? 'ready'].waitWord);
    const last = words.pop();
    if (last === undefined) return null;
    const list = words.length > 0 ? `${words.join(', ')} і ${last}` : last;
    return `За останні робочі дні не сканували: ${list}. Темпу там ще немає.`;
}

/**
 * How many packs the free stock is enough for, and the component it stops at.
 * The answer is the order check's, asked for one pack: `needed` is one pack's
 * share, and what the orders in work still take is not free.
 */
export function stockFor(answer: StockAnswer): { packs: number; stops: string } | null {
    let least: { packs: number; stops: string } | null = null;
    for (const line of answer.lines) {
        if (line.needed <= 0) continue;
        const free = Math.max(0, line.in_stock - line.reserved);
        // 10 / 0.1 is 99.999… in floats: a hair under a whole pack is the pack.
        const packs = Math.floor(free / line.needed + 1e-9);
        if (least === null || packs < least.packs) least = { packs, stops: line.name };
    }
    return least;
}
