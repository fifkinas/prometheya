import { useMemo, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import HRTab from '@/features/control-panel/sections/HRTab';
import TraineePromotionsPanel, {
    TraineeStagesPanel,
} from '@/features/control-panel/sections/people/TraineePromotionsPanel';
import { EmptyState, Skeleton, TabPanel, Tabs } from '@/components/ui';
import { todayLocalISO } from '@/lib/date';
import { compareWorkers } from '@/lib/roles';

/**
 * What is left of the HR page's body: «Календар» (the tab «Люди › Явка»)
 * and the trainees' panels (on «Люди › Стажування»), for a reader of «Люди»
 * without the panel's door — HR and the group leader.
 *
 * Since «Р-27d» 3d-1 the rest dissolved into the section: «Список» and
 * «До заповнення» are the one list and its chip (`PeopleRoster`), «Посади»
 * and «Оплати» are tabs of their own, and «Картка працівника» folded into the
 * person page. The session is the panel's; this draws what it is handed.
 *
 * The ids carry `hr-`: the panel around this body names its own tabs, and two
 * tabs with one id are one tab to a screen reader.
 */
export type HrTab = 'hr-calendar' | 'hr-trainees';

interface HRDashboardBodyProps {
    /** The viewer's payroll number, from the session. */
    workerCode: string | null;
    /** The viewer's system role code. */
    viewerRole: string | null;
    rank: number | null;
    permissions: string[];
    mayEndTrial: boolean;
    /** The inner sections this mount draws; one section draws no strip. */
    only?: readonly HrTab[] | undefined;
    /** Open a person from the calendar — the panel's one card (R4). */
    onOpenPerson?: ((workerId: number) => void) | undefined;
}

export default function HRDashboardBody({
    workerCode,
    viewerRole: role,
    rank,
    permissions,
    mayEndTrial,
    only,
    onOpenPerson,
}: HRDashboardBodyProps) {
    const [stored, setActive] = useState<HrTab>('hr-calendar');

    // Was read-only, so this screen was permanently nailed to today. The
    // calendar owns the control now; the state stays here because the
    // dashboard query is keyed on it.
    const [attDate, setAttDate] = useState<string>(todayLocalISO());
    const {
        data: dashboardData,
        isLoading: isDataLoading,
        isError,
        refetch,
    } = useDirectorData(workerCode ?? null, attDate, permissions);

    // The staff as the trainee stages read it: the order partner («У-1») is
    // not on it, and the order is «посада → прізвище → id» (invariant 28).
    const staff = useMemo(() => {
        const rows = (dashboardData?.workers ?? []).filter((w) => !w.is_hidden && !w.is_external);
        return [...rows].sort(compareWorkers);
    }, [dashboardData]);

    if (isDataLoading && !dashboardData) return <Skeleton lines={8} />;

    const allTabs: { id: HrTab; label: string }[] = [
        { id: 'hr-calendar', label: 'Календар' },
        // The trial questions and the running stages, behind the right their
        // routes ask for.
        ...(permissions.includes('register_workers')
            ? [{ id: 'hr-trainees' as const, label: 'Стажування' }]
            : []),
    ];
    const tabs = only ? allTabs.filter((tab) => only.includes(tab.id)) : allTabs;
    // A remembered tab the rights no longer open falls back to the first.
    const active: HrTab = tabs.some((tab) => tab.id === stored)
        ? stored
        : (tabs[0]?.id ?? 'hr-calendar');
    const nested = tabs.length <= 1;

    return (
        <div className="flex min-w-0 flex-col gap-5">
            {!nested && (
                <Tabs
                    tabs={tabs}
                    active={active}
                    onChange={(id) => setActive(id as HrTab)}
                    label="Розділи кадрів"
                    scrollHint
                />
            )}

            {isError && (
                <div className="text-danger mb-5 flex items-center justify-center gap-2 font-semibold">
                    <AlertTriangle size={16} aria-hidden="true" />
                    Втрачено зв'язок із сервером.
                </div>
            )}

            {/* No «Показати чернетки» here: this screen is a fixed HR view with
                no controls of its own, so it reads submitted statements only —
                the same thing the backend returns by default. */}
            <TabPanel id="hr-calendar" active={active} nested={nested}>
                {dashboardData && (
                    <HRTab
                        data={dashboardData}
                        showDrafts={false}
                        attDate={attDate}
                        setAttDate={setAttDate}
                        canDownload={permissions.includes('download_excel')}
                        viewerRole={role || ''}
                        viewerRank={rank}
                        viewerCode={workerCode ?? null}
                        onOpenPerson={onOpenPerson}
                    />
                )}
            </TabPanel>

            <TabPanel id="hr-trainees" active={active} nested={nested}>
                <div className="flex min-w-0 flex-col gap-5">
                    {/* «Э» (the review of 18.10.2026): HR reaches the trial
                        questions and «Завершити стажування зараз» here — the
                        control panel's own two components, not copies. Both
                        render nothing on a day nobody is interning, and both
                        sit behind the right their routes ask for. */}
                    {permissions.includes('register_workers') && (
                        <>
                            <TraineePromotionsPanel
                                workers={dashboardData?.workers ?? []}
                                loadData={() => void refetch()}
                                mayEndTrial={mayEndTrial}
                            />
                            <TraineeStagesPanel workers={staff} loadData={() => void refetch()} />
                        </>
                    )}
                    {/* Both panels draw nothing on a day nobody is interning;
                        the tab says so rather than standing blank. */}
                    {!(dashboardData?.workers ?? []).some((w) => w.trial) && (
                        <EmptyState
                            title="Ніхто зараз не стажується"
                            description="Тут з'являються люди на стажерських посадах: скільки днів відмічено і скільки лишилось."
                        />
                    )}
                </div>
            </TabPanel>
        </div>
    );
}
