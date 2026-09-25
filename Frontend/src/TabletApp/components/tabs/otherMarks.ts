import type { OtherForemanMark } from '@/types';

/**
 * The comparison behind «{бригадир} відмітив(ла) інакше» («Р-23»), kept apart
 * from the component so the row and its tests read one rule.
 */

/** The draft the row holds, as far as a comparison needs it. */
export interface DraftMark {
    isPresent: boolean;
    hours: number | string;
    minutes: number;
    absence_reason: string | null;
}

const REASON_WORDS: Record<string, string> = {
    sick: 'лікарняний',
    vacation: 'відпустка',
    personal: 'відгул',
    truancy: 'прогул',
};

/** «присутній, 8 год 30 хв» / «відсутній, лікарняний». */
export function markWords(mark: {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
}): string {
    if (mark.is_present) {
        return mark.minutes
            ? `присутній, ${String(mark.hours)} год ${String(mark.minutes)} хв`
            : `присутній, ${String(mark.hours)} год`;
    }
    const reason = mark.absence_reason ? REASON_WORDS[mark.absence_reason] : undefined;
    return reason ? `відсутній, ${reason}` : 'відсутній';
}

/**
 * The other foremen's marks that say something else than this draft.
 *
 * The server's comparison (`conflict_watch._normal`): an absence's hours never
 * count, a presence's reason never does. A half-typed hours field is no claim
 * yet, so nothing is compared until it holds a number.
 */
export function differingMarks(
    draft: DraftMark | undefined,
    marks: OtherForemanMark[] | undefined,
): OtherForemanMark[] {
    if (!draft || !marks?.length) return [];
    if (draft.isPresent && typeof draft.hours !== 'number') return [];
    return marks.filter((m) =>
        draft.isPresent
            ? !m.is_present || m.hours !== draft.hours || m.minutes !== draft.minutes
            : m.is_present || (m.absence_reason ?? null) !== (draft.absence_reason ?? null),
    );
}
