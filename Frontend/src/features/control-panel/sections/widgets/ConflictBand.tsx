import { AlertTriangle } from 'lucide-react';
import {
    CONFLICT_LABELS,
    collectConflicts,
    formatTime,
    manualMarks,
    shortenName,
    REASON_LABELS,
} from '@/features/control-panel/sections/director.utils';
import type { LiveAttendanceMark, LiveAttendanceRow } from '@/api/director.api';

interface ConflictBandProps {
    /** The day's board, as it came from the server. */
    liveAttendance: LiveAttendanceRow[];
    /** Opens the person — the same click the card below the band performs. */
    onSelect: (workerId: number) => void;
}

/** «Присутній 9г» / «Відгул» — one foreman's answer, short enough for a line. */
const describeMark = (mark: LiveAttendanceMark): string =>
    mark.is_present
        ? formatTime(mark.hours, mark.minutes)
        : (REASON_LABELS[mark.absence_reason || 'truancy'] ?? 'Прогул');

/**
 * The day's unsettled disagreements, above the list rather than inside it.
 *
 * A conflict used to be a red border on a card somewhere in fifty of them, and
 * the only way to find the four that mattered was to read the whole grid. The
 * obvious fix — sorting conflicts to the top — is the one thing this must not
 * do: the roster's order is «посада → прізвище → id» (invariant 28), and
 * a card that moves while somebody is reading it was a fault of its own. So the
 * conflicts get a band, and the list underneath does not change at all.
 *
 * Drawn from the WHOLE board, not from what the filters left: a filtered
 * roster hiding a disagreement is exactly how one reaches 17:40 unresolved.
 * Nothing here is a count of the list below, so the two numbers cannot
 * contradict each other.
 */
export default function ConflictBand({ liveAttendance, onSelect }: ConflictBandProps) {
    const conflicts = collectConflicts(liveAttendance);
    if (conflicts.length === 0) return null;

    return (
        <section
            aria-label="Конфлікти явки"
            className="mb-6 rounded-lg border border-danger/30 bg-danger/5 p-4"
        >
            <h3 className="mb-1 flex items-center gap-2 text-sm font-bold text-danger">
                <AlertTriangle size={16} aria-hidden="true" />
                Конфлікти ({conflicts.length})
            </h3>
            {/* Says what happens if nobody acts, because that is the reason to
                act now: the merge takes the smallest figure at 17:40 and the
                day is settled by arithmetic instead of by somebody who knows. */}
            <p className="mb-3 text-xs font-semibold text-ink-muted">
                Бригадири відмітили цих людей по-різному. До вивантаження о 17:40 залишиться менша
                цифра - відкрийте картку й запишіть правильну.
            </p>
            <ul className="flex flex-col gap-1">
                {conflicts.map(({ record, kind }) => (
                    <li key={record.worker_id}>
                        <button
                            type="button"
                            onClick={() => onSelect(record.worker_id)}
                            className="flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-md px-2 py-1.5 text-left text-sm transition-colors duration-100 hover:bg-danger/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger md:min-h-0"
                        >
                            <span className="font-bold text-ink">{record.worker_name}</span>
                            <span className="font-semibold text-danger">
                                {CONFLICT_LABELS[kind]}
                            </span>
                            {/* Both answers, with the names on them. A director
                                who can see «Шпак Ж.: 9г · Бражник С.: Відгул»
                                often knows which is right without opening
                                anything. */}
                            <span className="text-ink-muted">
                                {manualMarks(record.marks)
                                    .map((m) => `${shortenName(m.foreman)}: ${describeMark(m)}`)
                                    .join(' · ')}
                            </span>
                        </button>
                    </li>
                ))}
            </ul>
        </section>
    );
}
