import type { LiveAttendanceRow } from '@/api/director.api';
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
    if (!mark) return null;
    return {
        is_present: mark.is_present,
        hours: mark.hours,
        minutes: mark.minutes,
        absence_reason: mark.absence_reason || '',
    };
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
