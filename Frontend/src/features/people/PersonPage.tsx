import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { Link, useLocation, useNavigate } from 'react-router-dom';

import { peopleApi } from '@/api/people.api';
import { peopleKeys } from '@/api/queryKeys';
import { Button, Card, FullScreenLoader } from '@/components/ui';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { usePanelSession } from '@/features/panel/usePanelSession';
import { todayLocalISO } from '@/lib/date';

import { PersonProfile } from './PersonProfile';
import PersonPageBody from './PersonPageBody';
import type { PersonPageState } from './usePersonOpener';

/** The list the page goes back to. */
const PEOPLE_LIST = '/panel/people/list';

/** The person's card, or the server's refusal in its own words. */
function CardBlock({ workerId }: { workerId: number }) {
    const profile = useQuery({
        queryKey: peopleKeys.profile(workerId),
        queryFn: () => peopleApi.profile(workerId),
    });
    if (profile.data) return <PersonProfile data={profile.data} mode="page" />;
    if (profile.isError) {
        return (
            <div className="flex flex-col items-start gap-3">
                <p role="alert" className="m-0 text-[15px] font-semibold text-danger">
                    {profile.error.message}
                </p>
                <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void profile.refetch()}
                    isLoading={profile.isFetching}
                >
                    Спробувати ще раз
                </Button>
            </div>
        );
    }
    return <p className="m-0 text-[15px] text-ink-muted">Читаємо картку людини…</p>;
}

/** The blanks «До заповнення» sent this page to, from the navigation's state. */
function highlightFrom(state: unknown): readonly string[] {
    const asked = (state as PersonPageState | null)?.highlight;
    return Array.isArray(asked)
        ? asked.filter((tag): tag is string => typeof tag === 'string')
        : [];
}

/**
 * One person as a page: `/panel/people/<id>`, drawn by the panel inside
 * «Люди» («Р-27» pass 3; the one card since «Р-27d» 3d-1, R4).
 *
 * The back link «Люди», then `PersonPageBody`: the name, and the page's own
 * tab row «Дані · Явка · Виробіток · Сканування · Оплати · Права · Журнал» in
 * place of the section's. The drawer's card (`PersonProfile`) heads «Дані»
 * for a viewer the server reads cards for — the roster rule asks for
 * `submit_reports`, so HR, who has none, gets the tabs alone rather than a
 * refusal at the top of every page.
 *
 * The session is the panel's (`usePanelSession`, no right required): the
 * panel draws this only for a session whose «Люди» opens, the group leader
 * and HR without the door among them. The tabs need the person's roster row,
 * which the floor read carries for every reader of «Люди»
 * (`useDirectorData`, its 120 s safety net untouched); a person the read does
 * not bring gets the card and one sentence instead.
 */
interface PersonPageProps {
    /** The person, as the panel resolved it from the address. */
    workerId: number;
    /** Kept for the panel's call; the page is drawn inside the panel only. */
    inPanel?: boolean | undefined;
}

export default function PersonPage({ workerId }: PersonPageProps) {
    const location = useLocation();
    const navigate = useNavigate();
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId: adminCode,
        role,
        rank: viewerRank,
        permissions,
        guards,
    } = usePanelSession();
    const attDate = todayLocalISO();
    const {
        data,
        isLoading: isDataLoading,
        refetch: loadData,
    } = useDirectorData(adminCode || '', attDate, permissions);

    if (isAuthChecking || !isReady) return <FullScreenLoader label="Відкриваємо картку" />;

    const worker = data?.workers.find((w) => w.id === workerId);
    const can = (right: string) => permissions.includes(right);
    // The server's roster rule (`person_profile.subject_for`): no
    // `submit_reports`, no card but one's own.
    const readsCards = can('submit_reports') || String(workerId) === adminCode;

    return (
        <div className="flex w-full min-w-0 flex-col gap-4">
            <Link
                to={PEOPLE_LIST}
                className="inline-flex min-h-11 items-center gap-2 self-start rounded-md px-1 text-sm font-semibold text-ink-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:min-h-0"
            >
                <ArrowLeft size={16} aria-hidden="true" />
                Люди
            </Link>

            {worker ? (
                <PersonPageBody
                    // Remounted per person: the dossier hook snapshots its
                    // subject on mount, and one person's half-typed
                    // correction must not carry over to the next.
                    key={worker.id}
                    worker={worker}
                    canManageSystem={can('manage_system')}
                    canViewActionLogs={can('view_action_logs')}
                    canAssignRoles={can('assign_roles')}
                    canOverrideAttendance={can('override_attendance')}
                    canEditContacts={can('register_workers')}
                    canSeePay={can('export_salary')}
                    canViewProduction={can('view_production')}
                    canCorrectProduction={can('correct_production')}
                    canArchive={can('archive_workers')}
                    viewerCode={adminCode ?? null}
                    viewerRole={role || ''}
                    viewerRank={viewerRank}
                    stealthGuard={guards?.stealth ?? null}
                    liveAttendance={data?.liveAttendance ?? []}
                    attDate={attDate}
                    loadData={() => void loadData()}
                    // Archived: the person has left the roster, and the list
                    // is where the next one is.
                    onClosed={() => void navigate(PEOPLE_LIST)}
                    highlightFields={highlightFrom(location.state)}
                    profile={readsCards ? <CardBlock workerId={workerId} /> : undefined}
                />
            ) : (
                <div className="flex flex-col gap-4">
                    <h1 className="overline m-0 text-ink-subtle">Картка людини</h1>
                    {readsCards && (
                        <Card padding="lg" className="max-w-[560px]">
                            <CardBlock workerId={workerId} />
                        </Card>
                    )}
                    <p className="m-0 text-[15px] text-ink-muted">
                        {isDataLoading
                            ? 'Читаємо дані людини…'
                            : 'Цієї людини немає у вашому списку «Люди».'}
                    </p>
                </div>
            )}
        </div>
    );
}
