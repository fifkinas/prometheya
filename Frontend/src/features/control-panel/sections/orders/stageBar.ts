import type { OrderBar, OrderItem } from '@/api/orders.api';
import type { WorkStage } from '@/api/productivity.api';
import {
    BAR_STAGES,
    STAGE_LOOK,
    isBarStage,
    type BarStage,
} from '@/features/production/stageColors';

import { pieces } from './words';

/**
 * The order's bar by stage («ЗВ-2a»), as `core/eta.stage_bar` sends it. The
 * server's geometry is drawn as it comes — the segments already sum to the
 * quantity — and the one sum this file does is in pixels: the 3 px floor.
 */

/** A segment holding at least one pack is never narrower than this (P-99a §11). */
export const SEGMENT_FLOOR_PX = 3;
/** The gap in the surface colour between two segments. */
export const SEGMENT_GAP_PX = 2;

/**
 * Pixel widths of the segments on a bar `width` px wide.
 *
 * Each non-empty segment takes its share of the width left after the gaps; a
 * segment under the floor is raised to it, and the widest segment gives up
 * the difference, so the total never changes and the numbers beside the bar
 * stay exact. An empty segment is 0 and takes no gap.
 */
export function segmentWidths(
    packs: readonly number[],
    width: number,
    floor: number = SEGMENT_FLOOR_PX,
    gap: number = SEGMENT_GAP_PX,
): number[] {
    const total = packs.reduce((sum, n) => sum + Math.max(0, n), 0);
    const shown = packs.filter((n) => n > 0).length;
    if (total <= 0 || width <= 0) return packs.map(() => 0);
    const room = Math.max(0, width - gap * (shown - 1));
    const raw = packs.map((n) => (n > 0 ? (n / total) * room : 0));
    let widest = 0;
    raw.forEach((w, i) => {
        if (w > (raw[widest] ?? 0)) widest = i;
    });
    let owed = 0;
    const out = raw.map((w, i) => {
        if (w > 0 && w < floor && i !== widest) {
            owed += floor - w;
            return floor;
        }
        return w;
    });
    out[widest] = Math.max(0, (out[widest] ?? 0) - owed);
    return out;
}

export interface Segment {
    key: string;
    /** The colour's stage; null for «не розпочато», which is the track itself. */
    stage: BarStage | null;
    /** «ЗВ-1»: the sent packs are neutral, never a stage hue (P-99 §6). */
    tone?: 'shipped';
    packs: number;
    /** «готово», «спаяно, чекає ВТК» — read aloud, never drawn inside the segment. */
    words: string;
}

/**
 * The segments, most finished first: the sent packs («ЗВ-1», P-99 §6 — the
 * far-left part of done, the muted neutral), the packed ones not sent
 * («ЗВ-3», P-127 §1 — the neutral at the ink end), the rest of done (the done
 * green — a pack through «ВТК» or the last ticked stage is «готово»), one per
 * ticked boundary in the colour of the stage the packs are past, then idle.
 * Seven parts at most: sent, packed, done, three boundaries, idle with packing
 * unticked; sent, packed, four boundaries, idle with it ticked (done is then
 * all packed, so its green part is empty).
 *
 * `doneStage` is the colour of the rest of done: the board («ЗВ-9») draws it in
 * the order's own last stage, because its key under the table names stages.
 */
export function barSegments(bar: OrderBar, doneStage: BarStage = 'ready'): Segment[] {
    // A route that grew after a shipment leaves fewer packs done than sent
    // (P-106a): the sent part is then all of done, never more.
    const shipped = Math.min(Math.max(0, bar.shipped ?? 0), bar.done);
    // A truck takes packed packs first, so the sent ones come out of the packed part.
    const packed = Math.max(0, Math.min(bar.packed ?? 0, bar.done) - shipped);
    const shelf = shipped > 0 ? ', на полиці' : '';
    const out: Segment[] = [];
    if (shipped > 0) {
        out.push({
            key: 'shipped',
            stage: null,
            tone: 'shipped',
            packs: shipped,
            words: 'відправлено',
        });
    }
    if (packed > 0) {
        out.push({
            key: 'packed',
            stage: 'packed',
            packs: packed,
            words: `упаковано${shelf}`,
        });
    }
    out.push({
        key: 'done',
        stage: doneStage,
        packs: bar.done - shipped - packed,
        words: `готово${shelf}`,
    });
    for (const w of bar.waiting) {
        if (!isBarStage(w.stage) || !isBarStage(w.next)) continue;
        out.push({
            key: `past-${w.stage}`,
            stage: w.stage,
            packs: w.packs,
            words: `${STAGE_LOOK[w.stage].segmentWord}, чекає ${STAGE_LOOK[w.next].waitWord}`,
        });
    }
    out.push({ key: 'idle', stage: null, packs: bar.idle, words: 'не розпочато' });
    return out;
}

export interface StageRow {
    stage: BarStage;
    /** The key's colour: the last ticked stage's row is the done segment. */
    keyStage: BarStage;
    passed: number;
    percent: number;
    /** «чекають паяння 28»; «готово» on the last ticked stage; null when none wait. */
    tail: string | null;
}

export interface StagePassed {
    stage: BarStage;
    /** Packs past this stage, capped at the ordered quantity (`core/eta.stage_bar`). */
    passed: number;
}

/**
 * Packs past each ticked stage, in the line's order — the number of a row
 * beside the bar and of a stage column in the order page's table («ЗВ-2b»),
 * so the two can never disagree. The route's stages when the order names
 * them, else the bar's own keys; a code the bar does not know is skipped.
 */
export function passedByStage(bar: OrderBar, routeStages?: readonly string[]): StagePassed[] {
    return (routeStages ?? Object.keys(bar.passed))
        .filter(isBarStage)
        .map((stage) => ({ stage, passed: bar.passed[stage] ?? 0 }));
}

/** A route stage as the work stage `item.passed` names it (`core/eta.ROUTE_STAGE`). */
const WORK_STAGE: Partial<Record<BarStage, WorkStage>> = {
    assembled: 'assembled',
    welded: 'welded',
    soldered: 'soldered',
    ready: 'testing',
};

/**
 * The stages an order's table has a column for: the ticked ones as the bar
 * names them, else — an item from before «ЗВ-2a» — the four work stages the
 * route names (all four when it names none).
 */
export function itemStages(
    items: readonly Pick<OrderItem, 'bar'>[],
    routeStages?: readonly string[],
): BarStage[] {
    const withBar = items.find((item) => item.bar)?.bar;
    if (withBar) return passedByStage(withBar, routeStages).map((p) => p.stage);
    return BAR_STAGES.filter(
        (stage) => WORK_STAGE[stage] && (routeStages === undefined || routeStages.includes(stage)),
    );
}

/** «Упаковано» of one article: held under done as the bar's own packing row is («ЗВ-3»). */
export const itemPacked = (item: Pick<OrderItem, 'bar' | 'packed'>): number =>
    item.bar?.packed ?? item.packed ?? 0;

/**
 * Packs of one article past one stage — the ONE number «Холдер», «Зварено» …
 * mean on the order page's table («ЗВ-2b») and on the board «В роботі»
 * («ЗВ-2»): the bar's capped count, an older item's `passed` without one.
 */
export function itemPassed(
    item: Pick<OrderItem, 'bar' | 'passed' | 'packed'>,
    stage: BarStage,
    routeStages?: readonly string[],
): number {
    if (item.bar) {
        return passedByStage(item.bar, routeStages).find((p) => p.stage === stage)?.passed ?? 0;
    }
    if (stage === 'packed') return item.packed ?? 0;
    const work = WORK_STAGE[stage];
    return work ? (item.passed?.[work] ?? 0) : 0;
}

/** A row per ticked stage, in the line's order, read straight off the server's numbers. */
export function stageRows(
    bar: OrderBar,
    stagePercent: Record<string, number>,
    routeStages?: readonly string[],
): StageRow[] {
    const counts = passedByStage(bar, routeStages);
    return counts.map(({ stage, passed }, i) => {
        const last = i === counts.length - 1;
        const waiting = bar.waiting.find((w) => w.stage === stage);
        const next = counts[i + 1]?.stage;
        return {
            stage,
            // The last row's packs are the done part: green, or the packing neutral.
            keyStage: last && stage !== 'packed' ? 'ready' : stage,
            passed,
            percent: stagePercent[stage] ?? 0,
            tail: last
                ? 'готово'
                : waiting && waiting.packs > 0 && next
                  ? `чекають ${STAGE_LOOK[next].waitWord} ${pieces(waiting.packs)}`
                  : null,
        };
    });
}

/** Nothing past the first ticked stage: the order has not started. */
export const notStarted = (bar: OrderBar): boolean => bar.idle >= bar.quantity;

/** «готово 3 000; спаяно, чекає ВТК 200; …» — every shown segment with its packs. */
export function segmentsText(segments: readonly Segment[]): string {
    return segments
        .filter((s) => s.packs > 0)
        .map((s) => `${s.words} ${pieces(s.packs)}`)
        .join('; ');
}
