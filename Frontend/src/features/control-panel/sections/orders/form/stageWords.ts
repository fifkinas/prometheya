import type { OrderRoute } from '@/api/orders.api';
import type { StationKind } from '@/api/production.api';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';

/*
 * «ЗВ-5» (P-183 S6): the words of the order form's «Етапи зі сканером», apart
 * from the block so its tests read them too. They moved here from the plant
 * card («ЗВ-0a»), which left «Виробництво → Столи» with this row.
 */

/** The five kinds of table in the line's order — packing («ЗВ-3») after «ВТК». */
export const KINDS: readonly StationKind[] = [
    'assembly',
    'welding',
    'soldering',
    'testing',
    'packing',
];

/** The four work stages: an unticked «Пакування» is never listed as skipped. */
const WORK_KINDS: readonly StationKind[] = KINDS.slice(0, 4);

const words = (kinds: readonly StationKind[]): string =>
    kinds.map((kind) => STATION_KIND_LABELS[kind]).join(' · ');

/** "Збірка · ВТК" — the ticked stages in the line's order, as the server's revision line joins them. */
export function routeWords(route: OrderRoute): string {
    return words(KINDS.filter((kind) => route[kind]));
}

/** "Зварювання · Паяння" — the work stages left unticked; empty on the four. */
export function unscannedWords(route: OrderRoute): string {
    return words(WORK_KINDS.filter((kind) => !route[kind]));
}

/** The word of the last ticked stage; null when nothing is ticked. */
export function lastStageWord(route: OrderRoute): string | null {
    const last = [...KINDS].reverse().find((kind) => route[kind]);
    return last ? STATION_KIND_LABELS[last] : null;
}

/** How many stages are ticked — the last one cannot be taken off. */
export const tickedCount = (route: OrderRoute): number =>
    KINDS.filter((kind) => route[kind]).length;
