import type { ArticleTimes, EtaStageCode, OrderEta } from '@/api/orders.api';
import type { WorkStage } from '@/api/productivity.api';
import { formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';

/**
 * How far an order is and when it will be through «ВТК» («У-3», «У-3a»,
 * 02.10.2026), as `core/eta.py` computes it. The screen formats; it never
 * recomputes — the date, the bottleneck and the queue come from the server.
 */

/** The four work stages in the line's order, as the ETA names them. */
export const WORK_STAGES: readonly WorkStage[] = ['assembled', 'welded', 'soldered', 'testing'];

/** «темп паяння», «вузьке місце — паяння»; packing («ЗВ-3») when it is ticked. */
export const WORK_STAGE_WORDS: Record<EtaStageCode, string> = {
    assembled: 'збирання',
    welded: 'зварювання',
    soldered: 'паяння',
    testing: 'ВТК',
    packed: 'пакування',
};

/**
 * The columns of the minutes per article: the four work stages, and packing
 * when the server times it — it names packing only while packing is ticked.
 */
export function timedStages(articles: readonly ArticleTimes[]): EtaStageCode[] {
    const packing = articles.some((a) => a.stages.packed !== undefined);
    return packing ? [...WORK_STAGES, 'packed'] : [...WORK_STAGES];
}

/** The line under the bar: packs past each stage. «Холдер» is the owner's word for assembled. */
export const PASSED_WORDS: Record<WorkStage, string> = {
    assembled: 'холдер',
    welded: 'зварено',
    soldered: 'спаяно',
    testing: 'ВТК',
};

/** The packs outside the bar, named beside it — only the ones that are not zero. */
export const SPOILED_WORDS: Record<string, string> = {
    defect: 'брак',
    scrapped: 'списано',
    discarded: 'викинуто етикеток',
};

// `core/eta.ETA_HOURS_A_DAY`: the plant has no shift-hours setting, so the
// server counts a working day as eight hours and so does this sentence.
const HOURS_A_DAY = 8;

/** «62,5 %». */
export const percentWords = (percent: number): string =>
    `${percent.toLocaleString('uk-UA', { maximumFractionDigits: 1 })} %`;

/** «3 дні 4 год», «5 год», «менше години» — working time, eight hours a day. */
export function durationWords(hours: number): string {
    const whole = Math.round(hours);
    if (whole < 1) return 'менше години';
    const days = Math.floor(whole / HOURS_A_DAY);
    const rest = whole % HOURS_A_DAY;
    const parts: string[] = [];
    if (days > 0) parts.push(`${days} ${plural(days, 'день', 'дні', 'днів')}`);
    if (rest > 0) parts.push(`${rest} год`);
    return parts.join(' ');
}

/**
 * The date in one sentence — the list row and the head of the order page.
 *
 * `unknown` says no date at all: a stage nobody has scanned has no tempo, and
 * a guessed date would be read as a promise to Dnipro.
 */
export function etaSentence(eta: OrderEta): string {
    if (eta.state === 'done') return `Усе пройшло ${WORK_STAGE_WORDS[eta.last ?? 'testing']}`;
    if (eta.state === 'unknown') {
        return `Термін ще не порахувати: темп ${WORK_STAGE_WORDS[eta.unknown_stage]} ще не виміряно`;
    }
    return `≈ ${durationWords(eta.hours)} — до ${formatFullDate(eta.at)} · вузьке місце — ${
        WORK_STAGE_WORDS[eta.bottleneck]
    }`;
}

/** «№ 11, № 9» — the orders that stand before this one. */
export const aheadWords = (ids: number[]): string => ids.map((id) => `№ ${id}`).join(', ');

export const hoursOf = (seconds: number): string =>
    `${(seconds / 3600).toLocaleString('uk-UA', { maximumFractionDigits: 1 })} год`;
