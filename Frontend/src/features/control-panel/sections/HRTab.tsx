import { useMemo, useState } from 'react';
import { CalendarDays } from 'lucide-react';
import { Badge, Card, Input, type BadgeTone } from '@/components/ui';
import { shortenName } from './director.utils';
import { getRoleLabel } from '@/lib/roles';
import type { DashboardData } from './useDirectorData';

interface HRTabProps {
    data: DashboardData;
}

/** One summary cell at the top. */
function Metric({ title, value, tone }: { title: string; value: number; tone: string }) {
    return (
        <Card padding="sm" className="flex flex-col items-center justify-center gap-1">
            <span className="overline">
                {title}
            </span>
            <strong className={`text-3xl font-semibold leading-none ${tone}`}>{value}</strong>
        </Card>
    );
}

/** Absence reason -> badge label and colour. */
const REASONS: Record<string, { label: string; tone: BadgeTone }> = {
    sick: { label: 'Лікарняний', tone: 'info' },
    vacation: { label: 'Відпустка', tone: 'success' },
    personal: { label: 'Відгул', tone: 'warning' },
    truancy: { label: 'Прогул', tone: 'danger' },
};

interface Absentee {
    name: string;
    role: string;
    reason: string;
    foreman: string;
}

export default function HRTab({ data }: HRTabProps) {
    const { liveAttendance, workers } = data;
    const [searchQuery, setSearchQuery] = useState('');

    // Was a linear `workers.find(...)` inside a loop over attendance —
    // O(workers × attendance) on every keystroke in the search box.
    // Keyed by id, not full_name: two same-named workers used to share
    // whichever specialization the map kept last.
    const specById = useMemo(() => {
        const map = new Map<number, string>();
        for (const w of workers) map.set(w.id, w.specialization);
        return map;
    }, [workers]);

    const absentees = useMemo(() => {
        let result: Absentee[] = [];
        for (const record of liveAttendance) {
            const latestMark = record.marks[0];
            if (!latestMark || latestMark.is_present) continue;

            result.push({
                name: record.worker_name,
                role: specById.get(record.worker_id) || 'Різноробочий',
                reason: latestMark.absence_reason || 'truancy',
                foreman: latestMark.foreman,
            });
        }

        if (searchQuery) {
            result = result.filter((r) => r.name.toLowerCase().includes(searchQuery.toLowerCase()));
        }

        return result;
    }, [liveAttendance, specById, searchQuery]);

    const stats = useMemo(() => {
        return {
            sick: absentees.filter((a) => a.reason === 'sick').length,
            vacation: absentees.filter((a) => a.reason === 'vacation').length,
            personal: absentees.filter((a) => a.reason === 'personal').length,
            truancy: absentees.filter((a) => a.reason === 'truancy').length,
            total: absentees.length,
        };
    }, [absentees]);

    return (
        <div className="animate-fade-in flex min-w-0 flex-col gap-5">
            <div className="grid grid-cols-2 gap-3 md:gap-4 md:[grid-template-columns:repeat(auto-fit,minmax(180px,1fr))]">
                <Metric title="Всього" value={stats.total} tone="text-ink" />
                <Metric title="Лікарняні" value={stats.sick} tone="text-info" />
                <Metric title="Відпустки" value={stats.vacation} tone="text-success" />
                <Metric title="Свій рахунок" value={stats.personal} tone="text-accent-text" />
                <Metric title="Прогули" value={stats.truancy} tone="text-danger" />
            </div>

            <Card padding="md" className="min-w-0">
                <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
                    <h2 className="m-0 flex items-center gap-2 text-lg font-semibold tracking-tight text-ink">
                        <CalendarDays size={16} aria-hidden="true" />
                        Календар відсутностей (Сьогодні)
                    </h2>
                    <div className="w-full max-w-[300px]">
                        <Input
                            type="search"
                            inputSize="sm"
                            aria-label="Пошук за прізвищем"
                            placeholder="Пошук..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                        />
                    </div>
                </div>

                <div className="scrollbar-hide -m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
                    {absentees.length === 0 ? (
                        <div className="col-span-full w-full p-5 text-center font-semibold text-ink-subtle">
                            Сьогодні відсутніх немає. Усі на заводі!
                        </div>
                    ) : (
                        // Keyed by name, not by `workerObj?.id || Math.random()`:
                        // a random key is a different key on every render, so
                        // React threw away and rebuilt every card each time the
                        // list recomputed — losing focus and restarting animations.
                        // Attendance is one row per worker, so the name is unique here.
                        absentees.map((person) => {
                            const reason = REASONS[person.reason] ?? {
                                label: 'Невідомо',
                                tone: 'danger' as const,
                            };
                            return (
                                <Card
                                    key={person.name}
                                    surface="raised"
                                    padding="sm"
                                    className="flex min-h-[110px] min-w-0 flex-col overflow-hidden"
                                >
                                    <div className="mb-3 flex w-full min-w-0 flex-nowrap items-start justify-between gap-2">
                                        <span className="min-w-0 flex-1 truncate text-base font-semibold leading-tight text-ink">
                                            {person.name}
                                        </span>
                                        <Badge tone={reason.tone} size="sm" className="shrink-0">
                                            {reason.label}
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
                                        </span>
                                    </div>
                                </Card>
                            );
                        })
                    )}
                </div>
            </Card>
        </div>
    );
}
