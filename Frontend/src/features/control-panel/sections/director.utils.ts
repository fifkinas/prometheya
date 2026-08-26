// Role dictionaries (ROLE_PRIORITY, SPECIALIZATIONS, normalizeRoleKey,
// getRoleLabel) live in @/lib/roles — this file keeps only the director
// screens' presentation helpers.

import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';
import type { BadgeTone } from '@/components/ui';

/** The values the backend stores in `Attendance.absence_reason`. */
export type AbsenceReasonId = 'sick' | 'vacation' | 'personal' | 'truancy';

export interface AbsenceReason {
    id: AbsenceReasonId;
    label: string;
    /** For the roster's inline chip, which is dot + text, not a Badge. */
    color: string;
    bg: string;
    border: string;
    dot: string;
    /** For the HR calendar, which renders the same reason as a Badge. */
    tone: BadgeTone;
}

/**
 * The four absence reasons, once.
 *
 * The roster's filter chips and the HR calendar's badges are the same four
 * facts in two visual dialects, and they used to be two independent literals —
 * one keyed by id with Tailwind classes, one keyed by id with Badge tones. Two
 * copies of a dictionary drift; this one carries both dialects instead.
 */
export const ABSENCE_REASONS: AbsenceReason[] = [
    {
        id: 'sick',
        label: 'Лікарняний',
        color: 'text-info',
        bg: 'bg-info/10',
        border: 'border-info/30',
        dot: 'bg-info',
        tone: 'info',
    },
    {
        id: 'vacation',
        label: 'Відпустка',
        color: 'text-success',
        bg: 'bg-success/10',
        border: 'border-success/30',
        dot: 'bg-success',
        tone: 'success',
    },
    {
        id: 'personal',
        label: 'Відгул',
        color: 'text-accent-text',
        bg: 'bg-accent/10',
        border: 'border-accent/30',
        dot: 'bg-accent',
        tone: 'warning',
    },
    {
        id: 'truancy',
        label: 'Прогул',
        color: 'text-danger',
        bg: 'bg-danger/15',
        border: 'border-danger/30',
        dot: 'bg-danger',
        tone: 'danger',
    },
];

/** An absent mark with no reason set counts as «Прогул» — the backend's own default. */
export const DEFAULT_ABSENCE_REASON = 'truancy';

export const findAbsenceReason = (id: string | null | undefined): AbsenceReason | undefined =>
    ABSENCE_REASONS.find((r) => r.id === (id || DEFAULT_ABSENCE_REASON));

export const REASON_LABELS: Record<string, string> = Object.fromEntries(
    ABSENCE_REASONS.map((r) => [r.id, r.label]),
);

/**
 * What the board says about one person today.
 *
 * `unmarked` is a state of its own and not a kind of absence: nobody has
 * decided about this person yet. Collapsing it into «Прогул» is exactly the
 * mistake that made the panel look like it only knew about absentees.
 */
export type AttendanceStatusKind = 'present' | 'absent' | 'unmarked';

export interface AttendanceStatus {
    kind: AttendanceStatusKind;
    /** The mark that decides the row — the board sorts the freshest first. */
    mark: LiveAttendanceMark | null;
    /** Set only when `kind === 'absent'`. */
    reason: AbsenceReason | null;
    /** Who made the deciding mark, for «Відмітив: …». */
    foreman: string | null;
    /**
     * When that mark was made, ISO — the second half of «хто і коли відмітив».
     *
     * Null for rows written before `attendances.marked_at` existed
     * (e4a9c7b2f651 backfills what the shift could tell it and invents nothing
     * for the rest), and the card then names the marker without an hour.
     */
    markedAt: string | null;
    /** Every foreman's note on this person, one per line. */
    commentTip: string | null;
    /** Hours as they stand right now — capped to the time actually elapsed. */
    hours: number;
    minutes: number;
    /** A full day by the plant's reckoning; below that the chip goes accent. */
    isStandard: boolean;
    /** From a shift still in draft — «Показати чернетки» is on. */
    isPreliminary: boolean;
}

const UNMARKED: AttendanceStatus = {
    kind: 'unmarked',
    mark: null,
    reason: null,
    foreman: null,
    markedAt: null,
    commentTip: null,
    hours: 0,
    minutes: 0,
    isStandard: false,
    isPreliminary: false,
};

/**
 * Read one board row into something both the roster and the HR calendar can
 * render. Neither screen may re-derive this: they disagreed about what an
 * unmarked person is, and that disagreement was visible to the director.
 */
export const resolveAttendanceStatus = (
    record: LiveAttendanceRow | undefined,
): AttendanceStatus => {
    const mark = record?.marks[0];
    if (!record || !mark) return { ...UNMARKED, commentTip: collectComments(record) };

    const commentTip = collectComments(record);
    const isPreliminary = mark.is_preliminary === true;

    if (!mark.is_present) {
        return {
            kind: 'absent',
            mark,
            reason: findAbsenceReason(mark.absence_reason) ?? null,
            foreman: mark.foreman,
            markedAt: mark.marked_at ?? null,
            commentTip,
            hours: 0,
            minutes: 0,
            isStandard: false,
            isPreliminary,
        };
    }

    return {
        kind: 'present',
        mark,
        reason: null,
        foreman: mark.foreman,
        markedAt: mark.marked_at ?? null,
        commentTip,
        // `??`, not a bare read: validate() lets a payload through when it
        // fails the schema, so a backend that stopped sending live_hours
        // would land here as undefined and render «NaNг».
        hours: mark.live_hours ?? mark.hours,
        minutes: mark.live_minutes ?? mark.minutes,
        isStandard: mark.hours >= 9,
        isPreliminary,
    };
};

/**
 * The roster's filter chips.
 *
 * This row used to hold the four absence reasons and a reset button labelled
 * «Всі відсутні» — so the whole card read as a list of absentees, and there was
 * no way to ask for the people who *are* here. The three states come first,
 * then the reasons refine «Відсутні».
 */
export type RosterStatusFilter = AttendanceStatusKind | 'all' | AbsenceReasonId;

export const ROSTER_STATE_FILTERS: { id: RosterStatusFilter; label: string }[] = [
    { id: 'all', label: 'Всі' },
    { id: 'present', label: 'Присутні' },
    { id: 'absent', label: 'Відсутні' },
    { id: 'unmarked', label: 'Не відмічені' },
];

export const matchesStatusFilter = (
    status: AttendanceStatus,
    filter: RosterStatusFilter,
): boolean => {
    switch (filter) {
        case 'all':
            return true;
        case 'present':
            return status.kind === 'present';
        case 'absent':
            return status.kind === 'absent';
        case 'unmarked':
            return status.kind === 'unmarked';
        default:
            // One of the four reasons: an absentee whose reason matches.
            return (
                status.kind === 'absent' &&
                (status.mark?.absence_reason || DEFAULT_ABSENCE_REASON) === filter
            );
    }
};

/** Every foreman's note on this person, for the comment icon on the card. */
function collectComments(record: LiveAttendanceRow | undefined): string | null {
    if (!record) return null;
    const comments = record.marks
        .filter((m) => m.comment)
        .map((m) => `${shortenName(m.foreman)}: ${m.comment}`);
    return comments.length > 0 ? comments.join('\n') : null;
}

/**
 * «09:14» out of the `marked_at` the board sends — plant time, always.
 *
 * Read out of the string rather than through `new Date()`: the backend has
 * already converted the stamp to Europe/Kyiv, so the hour in the text is the
 * hour on the shop floor. Re-parsing it would re-render it in the browser's own
 * zone, and a director looking from anywhere else would be told that a foreman
 * marked the morning shift at a time nobody was in the building.
 *
 * Returns '' for anything that isn't an ISO stamp — the caller then prints the
 * marker's name alone rather than «Відмітив: Бражник С. · Invalid Date».
 */
export const formatMarkClock = (iso: string | null | undefined): string => {
    return /T(\d{2}:\d{2})/.exec(iso ?? '')?.[1] ?? '';
};

export const formatTime = (h: number, m: number) => {
    if (h > 0 && m > 0) return `${h}г ${m}хв`;
    if (h > 0) return `${h}г`;
    if (m > 0) return `${m}хв`;
    return '0г';
};

// Aggressive name shortening ("Бражник Станіслав" -> "Бражник С.")
export const shortenName = (fullName: string) => {
    const [first, second, third] = fullName.trim().split(/\s+/);
    if (!first) return '';
    if (!second) return first;
    if (!third) return `${first} ${second.charAt(0)}.`;
    return `${first} ${second.charAt(0)}. ${third.charAt(0)}.`;
};
