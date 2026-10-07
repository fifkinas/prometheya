import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import { REASON_LABELS } from '@/features/control-panel/sections/director.utils';

/**
 * What the dossier's attendance block needs and nothing else needs.
 *
 * Split out of WorkerDossierModal when that file passed 1300 lines: contacts,
 * pay rates, stealth, rights, passwords and the day's marks all lived in one
 * component, and any edit to one of them risked the other five.
 */

/** The absence-reason options, from the de-emoji'd REASON_LABELS. */
export const REASON_OPTIONS = (['sick', 'vacation', 'personal', 'truancy'] as const).map(
    (value) => ({
        value,
        label: REASON_LABELS[value] ?? value,
    }),
);

/** The attendance mark being rewritten by the director — for every foreman. */
export interface OverrideDraft {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string;
}

/**
 * The most recent mark, in editable form.
 *
 * `marks[0]` is deliberate: the board is ordered newest-first, so a correction
 * starts from what the last foreman entered, not the first.
 */
export function draftFromRecord(record: LiveAttendanceRow | undefined): OverrideDraft | null {
    const mark = record?.marks[0];
    return mark ? draftFromMark(mark) : null;
}

/**
 * One foreman's mark as the director's correction — what
 * «Закріпити цей варіант» writes into every shift of the day that holds
 * the person («Р-22», owner 25.09.2026; «Х-8», 07.10.2026).
 */
export function draftFromMark(mark: LiveAttendanceMark): OverrideDraft {
    return {
        is_present: mark.is_present,
        hours: mark.hours,
        minutes: mark.minutes,
        absence_reason: mark.absence_reason || '',
    };
}

/** One value on the table and every foreman who entered it. */
export interface MarkGroup {
    key: string;
    /** The newest mark of the group; it carries the value for all of them. */
    first: LiveAttendanceMark;
    /** Newest first, as the board sends them. */
    marks: LiveAttendanceMark[];
    /** The merge settles the day to this value — «У звіт піде». */
    wins: boolean;
}

// What a mark says, in the terms the merge compares: hours and minutes for a
// presence, the reason for an absence — a blank reason reads as «Прогул», as
// it does in the merge and in the export.
const valueKey = (value: {
    is_present: boolean;
    hours?: number | null | undefined;
    minutes?: number | null | undefined;
    absence_reason?: string | null | undefined;
}): string =>
    value.is_present
        ? `present:${value.hours ?? 0}:${value.minutes ?? 0}`
        : `absent:${value.absence_reason || 'truancy'}`;

/**
 * The day's marks, one row per distinct value («Р-22», owner #32).
 *
 * Two foremen who both entered 9 hours are one answer, not two: the conflict
 * view reads «Шпак Ж., Бражник С.: 9 год» against «Ковальова Н.: Лікарняний»,
 * and the group the server's `merged` matches is the one marked «У звіт піде».
 * Nothing is marked when every foreman agrees (there is nothing to choose
 * between) or when the backend sent no `merged` (an older build) — a mark the
 * screen cannot check against the rule is worse than none.
 */
export function groupMarks(record: LiveAttendanceRow | undefined): MarkGroup[] {
    if (!record) return [];
    const groups = new Map<string, MarkGroup>();
    for (const mark of record.marks) {
        const key = valueKey(mark);
        const group = groups.get(key);
        if (group) group.marks.push(mark);
        else groups.set(key, { key, first: mark, marks: [mark], wins: false });
    }
    const winner = record.merged ? valueKey(record.merged) : null;
    const choice = groups.size > 1;
    return [...groups.values()].map((group) => ({
        ...group,
        wins: choice && group.key === winner,
    }));
}

/** «05.08 14:30» from the entry's ISO timestamp — compact, dossier-style. */
export function formatHistoryStamp(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
    });
}
