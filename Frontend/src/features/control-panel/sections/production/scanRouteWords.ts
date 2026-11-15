import type { ScanRoute, StationKind } from '@/api/production.api';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';

/* «ЗВ-0a»: the words of «Етапи зі сканером», apart from the card so its tests read them too. */

/** The five kinds of table in the line's order — packing («ЗВ-3») after «ВТК». */
export const KINDS: readonly StationKind[] = [
    'assembly',
    'welding',
    'soldering',
    'testing',
    'packing',
];

/** «ЗВ-3»: the line under the fifth tick, shown only while it is ticked. */
export const PACKING_LAST_WORDS =
    'Упаковані — останній етап: готовність, відсоток і відправка рахуються по ньому.';

/** "Збірка · ВТК" — the ticked stages in the line's order, as the backend journal joins them. */
export function routeWords(route: ScanRoute): string {
    return KINDS.filter((kind) => route[kind])
        .map((kind) => STATION_KIND_LABELS[kind])
        .join(' · ');
}

/** The word of the last ticked stage; null when nothing is ticked. */
export function lastStageWord(route: ScanRoute): string | null {
    const last = [...KINDS].reverse().find((kind) => route[kind]);
    return last ? STATION_KIND_LABELS[last] : null;
}

export const sameRoute = (a: ScanRoute, b: ScanRoute): boolean =>
    KINDS.every((kind) => a[kind] === b[kind]);
