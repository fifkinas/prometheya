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

/**
 * The employment wash behind a person's card — «офіційно» green,
 * «неофіційно» red, «стажер» amber.
 *
 * Deliberately weaker than anything else on the card — /8 against the card's
 * surface reads as a shade of the card, not as a status. It is background
 * information about the person, and it must never compete with the badge that
 * says whether they are here today. Shared by the HR calendar and the «Огляд»
 * roster so the same person is washed the same colour on both screens
 * (owner, 28.08.2026: «в огляді таке саме, як в ейчар-панелі»).
 *
 * Render it as its own absolutely-positioned `-z-10` layer inside a
 * `relative isolate overflow-hidden` card, never as a second `bg-*` class on
 * the card itself: the card already sets a background utility, and two
 * utilities for one property leave the winner to stylesheet order.
 */
export const EMPLOYMENT_TINT: Record<'official' | 'unofficial' | 'trainee', string> = {
    official: 'bg-success/8',
    unofficial: 'bg-danger/8',
    // Amber for the same reason it is amber everywhere else in this product:
    // a state that is neither settled nor wrong, and is expected to end.
    trainee: 'bg-warning/8',
};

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

/**
 * How sharp a disagreement is, for the «Конфлікти» band's ordering.
 *
 * Three kinds, and they are not equally urgent. Two foremen who disagree about
 * whether somebody was HERE are arguing about whether the day is paid at all;
 * two who agree they were here and differ on the hours are arguing about how
 * much; two who agree they were away and differ on the reason are arguing
 * about the paperwork. A director with four to settle before 17:40 should
 * meet them in that order.
 */
export type ConflictKind = 'presence' | 'hours' | 'reason' | 'unknown';

export const CONFLICT_LABELS: Record<ConflictKind, string> = {
    presence: 'Був чи не був',
    hours: 'Різні години',
    reason: 'Різні причини',
    // The server says these marks disagree and this side cannot see how. It
    // is still listed, and named no more precisely than it is known: the
    // server is the authority on whether there is a conflict, so dropping the
    // person would be hiding one, and guessing «різні години» would be
    // telling the director something nobody checked.
    unknown: 'Розбіжність у відмітках',
};

const CONFLICT_ORDER: Record<ConflictKind, number> = {
    presence: 0,
    hours: 1,
    reason: 2,
    unknown: 3,
};

/**
 * The marks somebody actually entered — `core.timesheet.manual_records`, to
 * the letter, including the tail nobody expects to reach.
 *
 * An auto row is written by a foreman submitting his own shift, and it must
 * not read as a second opinion. But when a row has ONLY auto marks they are
 * all there is, and the server compares them rather than comparing nothing.
 * Filtering unconditionally here would leave the band with an empty pool for
 * a day the server called a conflict.
 */
export const manualMarks = (marks: LiveAttendanceMark[]): LiveAttendanceMark[] => {
    const manual = marks.filter((m) => m.is_auto !== true);
    return manual.length > 0 ? manual : marks;
};

/**
 * What the foremen actually disagree about — or null when they do not.
 *
 * Reads the same pool `core.timesheet.records_disagree` does: the auto row a
 * foreman's own submit writes is the submit button, not a second opinion, so
 * it is left out. `has_conflict` from the server stays the authority on
 * WHETHER there is a conflict (it also knows about the director's lock); this
 * only names the kind, and answers null if the marks no longer show one.
 */
export const conflictKind = (record: LiveAttendanceRow): ConflictKind | null => {
    const pool = manualMarks(record.marks);
    if (pool.length < 2) return null;
    if (pool.some((m) => m.is_present) && pool.some((m) => !m.is_present)) return 'presence';
    if (pool.every((m) => m.is_present)) {
        const times = new Set(pool.map((m) => `${m.hours}:${m.minutes}`));
        return times.size > 1 ? 'hours' : null;
    }
    const reasons = new Set(pool.map((m) => m.absence_reason || DEFAULT_ABSENCE_REASON));
    return reasons.size > 1 ? 'reason' : null;
};

export interface ConflictEntry {
    record: LiveAttendanceRow;
    kind: ConflictKind;
}

/**
 * The day's open disagreements, sharpest first and then by name.
 *
 * Deliberately NOT a sort of the roster (invariant 28): a card that jumps to
 * the top while somebody is reading it is the fault this band exists instead
 * of. The list below keeps «посада → прізвище → id», and the conflicts
 * get a strip of their own above it.
 */
export const collectConflicts = (rows: LiveAttendanceRow[]): ConflictEntry[] =>
    rows
        .filter((row) => row.has_conflict)
        .map((row) => ({ record: row, kind: conflictKind(row) ?? 'unknown' }))
        .sort(
            (a, b) =>
                CONFLICT_ORDER[a.kind] - CONFLICT_ORDER[b.kind] ||
                a.record.worker_name.localeCompare(b.record.worker_name, 'uk'),
        );
