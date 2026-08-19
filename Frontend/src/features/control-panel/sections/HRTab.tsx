import { useMemo, useState } from 'react';
import { CalendarDays } from 'lucide-react';
import { Badge, Card, EmptyState, Input, StatCard, type BadgeTone } from '@/components/ui';
import {
    formatTime,
    resolveAttendanceStatus,
    shortenName,
    type AbsenceReasonId,
} from './director.utils';
import { getRoleLabel } from '@/lib/roles';
import type { DashboardData } from './useDirectorData';

interface HRTabProps {
    data: DashboardData;
    /** «Показати чернетки» is on — the numbers include unsubmitted shifts. */
    showDrafts: boolean;
}

/**
 * Which people the calendar lists.
 *
 * It used to list absentees and nothing else — `if (latestMark.is_present)
 * continue`, with no way to switch — which is half of why the panel looked
 * like it could only show who was missing. «Відсутні» stays the default
 * because that is what the tab is for; the other two are now reachable.
 */
type HRMode = 'absent' | 'present' | 'all';

const HR_MODES: { id: HRMode; label: string; title: string }[] = [
    { id: 'absent', label: 'Відсутні', title: 'Календар відсутностей' },
    { id: 'present', label: 'Присутні', title: 'Присутні на зміні' },
    { id: 'all', label: 'Всі', title: 'Усі відмічені' },
];

interface Person {
    kind: 'present' | 'absent';
    workerId: number;
    name: string;
    role: string;
    /** Ready-to-render: an absence reason, or the hours worked. */
    statusLabel: string;
    statusTone: BadgeTone;
    /** Set for an absentee — what the four counters tally. */
    reasonId: AbsenceReasonId | null;
    foreman: string;
    isPreliminary: boolean;
}

export default function HRTab({ data, showDrafts }: HRTabProps) {
    const { liveAttendance, workers } = data;
    const [searchQuery, setSearchQuery] = useState('');
    const [mode, setMode] = useState<HRMode>('absent');

    // Was a linear `workers.find(...)` inside a loop over attendance —
    // O(workers × attendance) on every keystroke in the search box.
    // Keyed by id, not full_name: two same-named workers used to share
    // whichever specialization the map kept last.
    const specById = useMemo(() => {
        const map = new Map<number, string>();
        for (const w of workers) map.set(w.id, w.specialization);
        return map;
    }, [workers]);

    /** Everyone with a mark today, absent or present, before the mode filter. */
    const marked = useMemo(() => {
        const result: Person[] = [];
        for (const record of liveAttendance) {
            const status = resolveAttendanceStatus(record);
            if (status.kind === 'unmarked') continue;
            const absent = status.kind === 'absent';

            result.push({
                kind: status.kind,
                workerId: record.worker_id,
                name: record.worker_name,
                role: specById.get(record.worker_id) || 'Різноробочий',
                statusLabel: absent
                    ? (status.reason?.label ?? 'Прогул')
                    : formatTime(status.hours, status.minutes),
                statusTone: absent ? (status.reason?.tone ?? 'danger') : 'success',
                reasonId: absent ? (status.reason?.id ?? 'truancy') : null,
                foreman: status.foreman ?? '',
                isPreliminary: status.isPreliminary,
            });
        }
        return result;
    }, [liveAttendance, specById]);

    const visible = useMemo(() => {
        let result = mode === 'all' ? marked : marked.filter((p) => p.kind === mode);
        if (searchQuery) {
            const q = searchQuery.toLowerCase();
            result = result.filter((r) => r.name.toLowerCase().includes(q));
        }
        return result;
    }, [marked, mode, searchQuery]);

    // The four reason counters describe absences and stay put in every mode —
    // switching to «Присутні» does not make today's sick leave stop existing.
    const stats = useMemo(() => {
        const absentees = marked.filter((p) => p.kind === 'absent');
        const count = (id: AbsenceReasonId) => absentees.filter((a) => a.reasonId === id).length;
        return {
            sick: count('sick'),
            vacation: count('vacation'),
            personal: count('personal'),
            truancy: count('truancy'),
            total: absentees.length,
        };
    }, [marked]);

    const activeTitle = HR_MODES.find((m) => m.id === mode)?.title ?? 'Календар відсутностей';

    return (
        <div className="animate-fade-in flex min-w-0 flex-col gap-5">
            {/* StatCard's tone set is default/success/danger — the old info
                («Лікарняні») and accent («Свій рахунок») values render default;
                the reason Badge on each absentee card still carries the tone. */}
            <div className="grid grid-cols-2 gap-3 md:gap-4 md:[grid-template-columns:repeat(auto-fit,minmax(180px,1fr))]">
                <StatCard label="Всього відсутніх" value={stats.total} />
                <StatCard label="Лікарняні" value={stats.sick} />
                <StatCard label="Відпустки" value={stats.vacation} tone="success" />
                <StatCard label="Свій рахунок" value={stats.personal} />
                <StatCard
                    label="Прогули"
                    value={stats.truancy}
                    tone={stats.truancy > 0 ? 'danger' : 'default'}
                />
            </div>

            <Card padding="md" className="min-w-0">
                <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
                    <h2 className="m-0 flex items-center gap-2 text-lg font-semibold tracking-tight text-ink">
                        <CalendarDays size={16} aria-hidden="true" />
                        {activeTitle} (Сьогодні)
                        <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                            {visible.length}
                        </span>
                    </h2>
                    <div className="w-full max-w-[300px]">
                        <Input
                            type="search"
                            inputSize="sm"
                            aria-label="Пошук за прізвищем"
                            placeholder="Пошук…"
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                        />
                    </div>
                </div>

                <div
                    role="group"
                    aria-label="Кого показувати"
                    className="mb-5 flex flex-wrap gap-2"
                >
                    {HR_MODES.map((m) => (
                        <button
                            key={m.id}
                            type="button"
                            onClick={() => setMode(m.id)}
                            aria-pressed={mode === m.id}
                            className={`rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 ${mode === m.id ? 'border-line-strong bg-surface-hover text-ink' : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'}`}
                        >
                            {m.label}
                        </button>
                    ))}
                </div>

                {/* Without this the counters look wrong rather than early: a
                    day that has not been submitted yet is legitimately empty. */}
                {showDrafts && (
                    <p className="mb-5 text-sm text-accent-text">
                        Показано разом із чернетками — бригади ще можуть змінити ці відмітки.
                    </p>
                )}

                {/* No scrollbar-hide here. The class removes the scrollbar
                    outright, so a list capped at 65vh looked like the whole
                    list — «простір виділяється, а карток не видно» (owner
                    report, 19.08.2026). The count above says how many there
                    are; the scrollbar says there are more below. */}
                <div className="-m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
                    {visible.length === 0 ? (
                        <div className="col-span-full">
                            <EmptyState
                                title={
                                    mode === 'absent'
                                        ? 'Сьогодні відсутніх немає'
                                        : 'Немає відміток за сьогодні'
                                }
                                description={
                                    showDrafts
                                        ? undefined
                                        : 'Відмітки з’являться, коли бригадир натисне «Зберегти зміну».'
                                }
                            />
                        </div>
                    ) : (
                        // Keyed by worker id, not by name: two people share a
                        // name often enough that ix_workers_full_name_lower is
                        // deliberately not unique, and a duplicate React key
                        // drops one of the two cards.
                        visible.map((person) => (
                            <Card
                                key={person.workerId}
                                surface="raised"
                                padding="sm"
                                className="flex min-h-[110px] min-w-0 flex-col overflow-hidden"
                            >
                                <div className="mb-3 flex w-full min-w-0 flex-nowrap items-start justify-between gap-2">
                                    <span className="min-w-0 flex-1 truncate text-base font-semibold leading-tight text-ink">
                                        {person.name}
                                    </span>
                                    <Badge tone={person.statusTone} size="sm" className="shrink-0">
                                        {person.statusLabel}
                                    </Badge>
                                </div>
                                <div className="mt-auto flex w-full min-w-0 flex-col gap-1 overflow-hidden">
                                    <span className="block w-full truncate overline">
                                        {getRoleLabel(person.role)}
                                    </span>
                                    <span className="block w-full truncate text-[0.7rem] text-ink-subtle">
                                        Відмітив:{' '}
                                        <span className="text-ink">
                                            {shortenName(person.foreman)}
                                        </span>
                                        {person.isPreliminary && (
                                            <span className="ml-1 text-accent-text">
                                                · попередньо
                                            </span>
                                        )}
                                    </span>
                                </div>
                            </Card>
                        ))
                    )}
                </div>
            </Card>
        </div>
    );
}
