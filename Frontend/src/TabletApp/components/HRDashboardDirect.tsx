import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Users } from 'lucide-react';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import HRTab from '@/features/control-panel/sections/HRTab';
import PaymentsTab from '@/features/control-panel/sections/PaymentsTab';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import TraineePromotionsPanel, {
    TraineeStagesPanel,
} from '@/features/control-panel/sections/people/TraineePromotionsPanel';
import ArchivedWorkersPanel from '@/features/staff/ArchivedWorkersPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';
import IncompleteWorkersPanel from '@/features/staff/IncompleteWorkersPanel';
import TraineeEmploymentPanel from '@/features/staff/TraineeEmploymentPanel';
import WorkerCardModal from '@/features/staff/WorkerCardModal';
import { Badge, Card, EmptyState, Skeleton, TabPanel, Tabs } from '@/components/ui';
import { staffApi } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { formatStartDate, todayLocalISO } from '@/lib/date';
import { canManageRank, compareWorkers, rankOf } from '@/lib/roles';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

/**
 * The HR page's body: «HR-календар», «Штат», «До заповнення», and
 * «Довідник посад» and «Оплати» for whoever holds their rights. Since «Р-27»
 * pass 3 it is not a page of its own: «Панель» mounts it as «Штат» in «Люди», and
 * `/hr-dashboard` leads there. The session is the panel's; this draws what it
 * is handed.
 *
 * Two sections, not one — «доступ не только к HR-календарь, но и к штату»
 * (owner, 20.08.2026), so the HR manager can add people herself. That was
 * already hers by right: the `hr` role carries `register_workers`.
 *
 * The posts dictionary since 21.08.2026: the owner put it in HR's hands. The
 * bundle a director builds decides who sees it, not the fact that somebody
 * is HR. «Оплати» is the control panel's own section, unchanged, on the screen
 * HR works from: the same right opens both, and the routes behind it are
 * gated on EXPORT_SALARY either way.
 *
 * The ids carry `hr-`: the panel around this body names its own items
 * `staff` and `payments`, and two tabs with one id are one tab to a screen
 * reader.
 */
export type HrTab =
    'hr-calendar' | 'hr-staff' | 'hr-trainees' | 'hr-todo' | 'hr-posts' | 'hr-payments';

interface HRDashboardBodyProps {
    /** The viewer's payroll number, from the session. */
    workerCode: string | null;
    /** The viewer's system role code. */
    viewerRole: string | null;
    rank: number | null;
    permissions: string[];
    mayEndTrial: boolean;
    /**
     * Draw «Оплати» here. False when the panel already opens «Оплати» as an
     * item of «Люди» beside this one: the same table twice is one too many.
     */
    withPayments?: boolean;
    /**
     * «Р-27d» 3d-3: the inner sections this mount draws — each is a tab of
     * «Люди» now («Список», «Явка», «Стажування»). One section draws no strip.
     */
    only?: readonly HrTab[] | undefined;
}

export default function HRDashboardBody({
    workerCode,
    viewerRole: role,
    rank,
    permissions,
    mayEndTrial,
    withPayments = true,
    only,
}: HRDashboardBodyProps) {
    const [stored, setActive] = useState<HrTab>('hr-calendar');

    // Whose card is open. The list used to be inert, with a line at the bottom
    // telling the reader to go and open the calendar instead — a screen
    // pointing at another screen for the one thing it is about.
    const [editingId, setEditingId] = useState<number | null>(null);
    // Which blanks to ring on the card, when it was opened from the
    // «До заповнення» worklist. Cleared with the card, so the next person
    // opened from the staff list has nothing marked.
    const [highlightFields, setHighlightFields] = useState<string[]>([]);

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

    /**
     * The count on the «До заповнення» label.
     *
     * Its own query rather than a number computed from the roster above: two
     * of the six checks — «оформлення» and «працює з» — are only in the roster
     * payload for a holder of `export_salary`, and the photograph is in
     * neither. Counting here from what this screen happens to hold would give
     * a foreman a different number from the list he then opens.
     */
    const incomplete = useQuery({
        queryKey: staffKeys.incompleteWorkers(),
        queryFn: staffApi.getIncompleteWorkers,
    });

    /**
     * The other half of the same badge: paper trainees whose trial days are
     * worked (D2).
     *
     * `enabled` on export_salary because the route is behind it — «оформлення»
     * is an office column, and asking without the right would spend a 403 on
     * every foreman's page load to learn something the session already says.
     */
    const finishedTrainees = useQuery({
        queryKey: staffKeys.finishedTrainees(),
        queryFn: staffApi.getFinishedTrainees,
        enabled: permissions.includes('export_salary'),
    });

    /**
     * The staff list as HR is allowed to know it: who works here, under what
     * number, on what post.
     *
     * **No pay rates.** `/admin/leaderboard` used to send `hourly_rate` and the
     * three piece rates to everyone holding `view_all_logs`, so they sat in
     * this very object whether a screen drew them or not. The server now omits
     * them below full authority — this screen never wanted them either way.
     */
    const staff = useMemo(() => {
        // «Штат» is the staff; the order partner («У-1») is not on it.
        const rows = (dashboardData?.workers ?? []).filter((w) => !w.is_hidden && !w.is_external);
        return [...rows].sort(compareWorkers);
    }, [dashboardData]);

    // The post under every name in «Штат». The roster sends the stored code,
    // and since «Е5» a post typed into «Довідник посад» is an English slug the
    // shipped map cannot name — the dictionary can.
    //
    // The right is passed explicitly although the hook checks it too: this
    // screen opens on `view_all_logs`, so a foreman can be standing here
    // without `register_workers`, and the gate reads better where the session
    // answer is in hand than three files away.
    const specLabel = useSpecLabels({ enabled: permissions.includes('register_workers') });

    if (isDataLoading && !dashboardData) return <Skeleton lines={8} />;

    const editing = staff.find((w) => w.id === editingId) ?? null;
    // The same ladder the backend enforces: an HR manager may edit a worker or
    // a senior and nobody above her. A card that opened and then answered 403
    // would be the screen telling her she has a right she does not have.
    // Since «Л-2d» (fix 8) the rank rides on the answer instead of being looked
    // up from the code: `SYSTEM_ROLE_RANK` has no row for the post bundle a
    // foreman wears, so this screen read him as rank 0 and offered his card to
    // an HR manager the backend then refused. The table is still the fallback
    // for a tablet running yesterday's bundle.
    const viewerRank = rankOf(rank, role);

    // Both worklists in the section, so the badge counts both: a tab saying «3»
    // that opens on four things to do is a tab nobody trusts twice.
    const todoCount = (incomplete.data?.length ?? 0) + (finishedTrainees.data?.length ?? 0);
    const allTabs: { id: HrTab; label: string; badge?: number }[] = [
        // «Р-27», pass 3: inside «Люди › Штат» the inner tabs need words of
        // their own — no Latin «HR», and not the item's own name again.
        { id: 'hr-calendar', label: 'Календар' },
        { id: 'hr-staff', label: 'Список' },
        // «Р-27d» 3d-3: the trial questions and the running stages, out of
        // «Список», behind the right their routes ask for.
        ...(permissions.includes('register_workers')
            ? [{ id: 'hr-trainees' as const, label: 'Стажування' }]
            : []),
        // «До заповнення» — HR's worklist, and the reason the count is on the
        // label: it is the one section you visit BECAUSE it has something in it.
        { id: 'hr-todo', label: 'До заповнення', ...(todoCount ? { badge: todoCount } : {}) },
        ...(permissions.includes('manage_posts')
            ? [{ id: 'hr-posts' as const, label: 'Посади' }]
            : []),
        ...(withPayments && permissions.includes('export_salary')
            ? [{ id: 'hr-payments' as const, label: 'Оплати' }]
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
                    />
                )}
            </TabPanel>

            <TabPanel id="hr-staff" active={active} nested={nested}>
                <div className="animate-fade-in flex min-w-0 flex-col gap-5">
                    <RegisterWorkerPanel canSetEmployment={permissions.includes('export_salary')} />

                    <Card padding="md" className="min-w-0">
                        <h2 className="m-0 mb-5 flex items-center gap-2 text-lg font-semibold tracking-tight text-ink">
                            <Users size={16} aria-hidden="true" />
                            Штат
                            <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                                {staff.length}
                            </span>
                        </h2>

                        {staff.length === 0 ? (
                            <EmptyState
                                title="У списку нікого немає"
                                description="Додайте першого працівника формою вище."
                            />
                        ) : (
                            <div className="-m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
                                {staff.map((person) => {
                                    const card = (
                                        <Card
                                            surface="raised"
                                            padding="sm"
                                            className="flex h-full min-h-[100px] min-w-0 flex-col overflow-hidden"
                                        >
                                            <span className="w-full truncate text-base font-semibold leading-tight text-ink">
                                                {person.full_name}
                                            </span>
                                            <span className="mt-auto flex w-full min-w-0 flex-col items-start gap-2 overflow-hidden pt-3">
                                                <span className="w-full truncate overline">
                                                    {specLabel(person.specialization)}
                                                </span>
                                                <span className="flex flex-wrap items-center gap-1.5">
                                                    <Badge tone="neutral" size="sm">
                                                        № {person.unique_code}
                                                    </Badge>
                                                    {/* «Виден у HR» is the whole
                                                        point of entering somebody
                                                        early: this list is where
                                                        the date is readable, and
                                                        the rosters are where the
                                                        person is not yet. */}
                                                    {person.starts_on && (
                                                        <Badge tone="warning" size="sm">
                                                            з {formatStartDate(person.starts_on)}
                                                        </Badge>
                                                    )}
                                                </span>
                                            </span>
                                        </Card>
                                    );

                                    // A real <button>, not a <div onClick>: the
                                    // card opens the worker card, so it has to
                                    // be reachable with Tab and fired with
                                    // Enter. Cards the ladder puts out of reach
                                    // stay inert rather than offering a button
                                    // the backend would answer with a 403.
                                    //
                                    // Keyed by id: two people share a name often
                                    // enough that ix_workers_full_name_lower is
                                    // deliberately not unique.
                                    return canManageRank(
                                        viewerRank,
                                        rankOf(person.role_rank, person.system_role),
                                    ) ? (
                                        <button
                                            key={person.id}
                                            type="button"
                                            onClick={() => setEditingId(person.id)}
                                            aria-label={`Картка працівника: ${person.full_name}`}
                                            className="min-w-0 cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                        >
                                            {card}
                                        </button>
                                    ) : (
                                        <div key={person.id} className="min-w-0">
                                            {card}
                                        </div>
                                    );
                                })}
                            </div>
                        )}

                        <p className="mt-4 mb-0 text-xs text-ink-subtle">
                            Натисніть на людину, щоб змінити посаду, табельний номер або контакти.
                        </p>
                    </Card>

                    {/* Since batch «Г5» HR holds archive_workers:
                        «ця людина звільнилась» lands on her desk first, and
                        the person she archives has to be somewhere she can
                        bring them back from. Behind the right, not the role —
                        a bundle without it gets no empty section. */}
                    {permissions.includes('archive_workers') && (
                        <ArchivedWorkersPanel title="Архів" />
                    )}
                </div>
            </TabPanel>

            <TabPanel id="hr-trainees" active={active} nested={nested}>
                <div className="animate-fade-in flex min-w-0 flex-col gap-5">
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

            <TabPanel id="hr-todo" active={active} nested={nested}>
                <div className="animate-fade-in flex min-w-0 flex-col gap-5">
                    {/* Above «До заповнення»: a finished trial is a person
                        being paid the wrong rate today, while a missing
                        telephone number waits. The panel draws nothing when
                        nobody's trial has ended, so on the ordinary day this
                        section looks exactly as it did. */}
                    {permissions.includes('export_salary') && (
                        <TraineeEmploymentPanel
                            onOpen={(person) => {
                                setHighlightFields(['employment_kind']);
                                setEditingId(person.id);
                            }}
                        />
                    )}
                    <IncompleteWorkersPanel
                        onOpen={(person) => {
                            setHighlightFields(person.missing);
                            setEditingId(person.id);
                        }}
                    />
                </div>
            </TabPanel>

            {/* canEditBundles={false}: the rights matrix is every permission in
                the system, and it is not what «додати посаду» is about. With
                the flag off the panel never even asks for it. */}
            <TabPanel id="hr-posts" active={active} nested={nested}>
                <div className="animate-fade-in flex min-w-0 flex-col gap-5">
                    <SpecializationsPanel canEditBundles={false} />
                </div>
            </TabPanel>

            {/* The right is read twice on purpose: the section is behind
                export_salary, and `canPay` is the same right the payroll
                workbook is behind — written out here exactly as the control
                panel writes it, so the two usage sites stay comparable. */}
            <TabPanel id="hr-payments" active={active} nested={nested}>
                <div className="animate-fade-in min-w-0">
                    <PaymentsTab
                        canPay={permissions.includes('export_salary')}
                        canOverride={permissions.includes('override_attendance')}
                    />
                </div>
            </TabPanel>

            {editing && (
                <WorkerCardModal
                    worker={editing}
                    highlightFields={highlightFields}
                    canArchive={permissions.includes('archive_workers')}
                    onClose={() => {
                        setEditingId(null);
                        setHighlightFields([]);
                    }}
                />
            )}
        </div>
    );
}
