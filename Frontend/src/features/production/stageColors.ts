import type { TempoFamily } from './tempo';

/**
 * One colour per production stage («ЗВ-2a», owner 11.11.2026: «цветами каждого этапа»).
 * The only place a stage becomes a colour: the order's bar
 * and its rows, «Огляд»'s four icons, the stage series of «Графіки», a
 * person's day strip and the ETA table's keys all read this map, so a stage
 * is one colour on every screen. The words beside the bar live here too.
 *
 * The hues (tokens `--p-stage-*` in `index.css`, validated on every pair):
 * green is done, amber and sky are the hall plan's soldering and welding
 * zones, violet the holder — the one family the plan left free. They are not
 * the chart slots: a chart whose series are people, causes or refusal reasons
 * keeps `--p-chart-*`.
 *
 * Keyed by the route's stage names (`core/route.STAGE_RANK`; `ready` is
 * «ВТК»), so packing («ЗВ-3», plan P-127 §1: a fifth route stage on a neutral
 * token, no fifth hue) is one more line in the union and one in the map.
 */

/** The route stages the bar draws, in the line's order. */
export type BarStage = 'assembled' | 'welded' | 'soldered' | 'ready';

export const BAR_STAGES: readonly BarStage[] = ['assembled', 'welded', 'soldered', 'ready'];

export interface StageLook {
    /** The colour as a CSS value — for SVG and recharts, which take no class. */
    color: string;
    /** The fill as a Tailwind class (literal, so Tailwind generates it). */
    bg: string;
    /** The same colour as a text class — an icon drawn in `currentColor`. */
    text: string;
    /** The row's word on the order page: «Холдер», «Зварено», «Спаяно», «ВТК». */
    word: string;
    /** What a pack waits for when this stage is next: «чекають зварювання». */
    waitWord: string;
    /** A bar segment of packs past this stage and not past the next: «зварено». */
    segmentWord: string;
}

export const STAGE_LOOK: Record<BarStage, StageLook> = {
    assembled: {
        color: 'var(--color-stage-assembled)',
        bg: 'bg-stage-assembled',
        text: 'text-stage-assembled',
        word: 'Холдер',
        waitWord: 'збирання',
        segmentWord: 'у холдері',
    },
    welded: {
        color: 'var(--color-stage-welded)',
        bg: 'bg-stage-welded',
        text: 'text-stage-welded',
        word: 'Зварено',
        waitWord: 'зварювання',
        segmentWord: 'зварено',
    },
    soldered: {
        color: 'var(--color-stage-soldered)',
        bg: 'bg-stage-soldered',
        text: 'text-stage-soldered',
        word: 'Спаяно',
        waitWord: 'паяння',
        segmentWord: 'спаяно',
    },
    ready: {
        color: 'var(--color-stage-ready)',
        bg: 'bg-stage-ready',
        text: 'text-stage-ready',
        word: 'ВТК',
        waitWord: 'ВТК',
        segmentWord: 'готово',
    },
};

/** A code the server sent is a stage the bar knows — anything else draws nothing. */
export function isBarStage(code: string): code is BarStage {
    return Object.prototype.hasOwnProperty.call(STAGE_LOOK, code);
}

/** A tempo family (`core/tempo`) is a stage: both testing verdicts are «ВТК». */
export const FAMILY_STAGE: Record<TempoFamily, BarStage> = {
    assembled: 'assembled',
    welded: 'welded',
    soldered: 'soldered',
    testing: 'ready',
};

/** The colour of a stage, as a CSS value. */
export const stageColor = (stage: BarStage): string => STAGE_LOOK[stage].color;

/** The colour of a tempo family — a person's day strip, «Графіки». */
export const familyColor = (family: TempoFamily): string => stageColor(FAMILY_STAGE[family]);
