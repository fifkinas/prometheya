import { StatCard } from '@/components/ui';
import type { RosterStatusFilter } from '@/features/control-panel/sections/director.utils';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

interface StatsRowProps {
    data: DashboardData;
    /** The push channel is up — the «На зміні» card gets the live dot. */
    live: boolean;
    /**
     * Filter the roster below to the people behind a number and scroll to it.
     * «На зміні» and «Відсутні» were figures with nobody attached — the panel
     * knew who they were and offered no way to ask.
     */
    onFocusRoster: (filter: RosterStatusFilter) => void;
}

/** The four top-level numbers of the «Огляд» section, all from DashboardData. */
export default function StatsRow({ data, live, onFocusRoster }: StatsRowProps) {
    const { liveAttendance, workers, analytics, liveShifts } = data;

    const present = liveAttendance.filter((r) => r.marks.some((m) => m.is_present)).length;
    const listed = workers.filter((w) => !w.is_hidden).length;
    const absent = liveAttendance.filter(
        (r) => r.marks.length > 0 && !r.marks.some((m) => m.is_present),
    ).length;
    const activeShifts = liveShifts.filter((s) => s.status === 'draft').length;

    return (
        <section className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4">
            <StatCard
                label="На зміні"
                value={present}
                hint={`з ${listed} за списком`}
                live={live}
                onClick={() => onFocusRoster('present')}
                ariaLabel="Показати присутніх у списку персоналу"
            />
            <StatCard
                label="Друк сьогодні"
                value={analytics?.global_trends?.today ?? 0}
                hint="шт."
            />
            <StatCard
                label="Відсутні"
                value={absent}
                tone={absent > 0 ? 'danger' : 'default'}
                onClick={() => onFocusRoster('absent')}
                ariaLabel="Показати відсутніх у списку персоналу"
            />
            <StatCard
                label="Активні зміни"
                value={activeShifts}
                hint={`з ${liveShifts.length} бригад`}
            />
        </section>
    );
}
