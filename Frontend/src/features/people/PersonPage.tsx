import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';

import { peopleApi } from '@/api/people.api';
import { peopleKeys } from '@/api/queryKeys';
import { Button, Card, FullScreenLoader } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import WorkerDossier from '@/features/control-panel/sections/WorkerDossier';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { todayLocalISO } from '@/lib/date';

import { PersonProfile } from './PersonProfile';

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

/**
 * One person as a page («Р-27» pass 3): `/panel/people/:id`.
 *
 * The card at full width on top — the same `PersonProfile` the drawer draws —
 * and today's dossier under it, `WorkerDossier` in its `page` frame: every tab
 * the roster's dialog has, from the same hook, so a right handed out or a day
 * corrected here is the same act as there. Gated as the control panel is
 * (`access_control_panel`); the session moves this route into the panel's own
 * registry when the one panel lands.
 *
 * The dossier needs the person's roster row, which the panel's floor read
 * carries (`useDirectorData`, its 120 s safety net untouched). A viewer whose
 * rights do not bring that row gets the card and one sentence instead.
 */
interface PersonPageProps {
    /** The person, when the panel hands it over instead of the address. */
    workerId?: number | undefined;
    /**
     * Drawn inside the one panel (3a's `PanelApp`, `renderPerson`): the panel
     * draws the frame — height, ground, padding — and the way back is «Люди».
     */
    inPanel?: boolean | undefined;
}

export default function PersonPage({ workerId: given, inPanel = false }: PersonPageProps = {}) {
    const { id } = useParams();
    const workerId = given ?? (id && /^\d+$/.test(id) ? Number(id) : null);
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId: adminCode,
        role,
        rank: viewerRank,
        permissions,
        guards,
    } = useManagementSession('access_control_panel');
    const attDate = todayLocalISO();
    const {
        data,
        isLoading: isDataLoading,
        refetch: loadData,
    } = useDirectorData(adminCode || '', attDate, permissions);

    if (isAuthChecking || !isReady) return <FullScreenLoader label="Відкриваємо картку" />;

    const worker = workerId === null ? null : data?.workers.find((w) => w.id === workerId);
    const can = (right: string) => permissions.includes(right);

    return (
        <div
            className={
                inPanel
                    ? 'flex w-full flex-col gap-4'
                    : 'flex min-h-screen w-full flex-col gap-4 bg-canvas px-4 py-5 sm:px-6'
            }
        >
            <Link
                to={inPanel ? '/panel/people/people' : '/control-panel'}
                className="inline-flex min-h-11 items-center gap-2 self-start rounded-md px-1 text-sm font-semibold text-ink-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:min-h-0"
            >
                <ArrowLeft size={16} aria-hidden="true" />
                {inPanel ? 'Люди' : 'Панель керування'}
            </Link>
            <h1 className="overline m-0 text-ink-subtle">Картка людини</h1>

            {workerId === null ? (
                <Card padding="lg">
                    <p role="alert" className="m-0 text-[15px] font-semibold text-danger">
                        У посиланні немає номера картки — відкрийте людину з панелі.
                    </p>
                </Card>
            ) : (
                // Two columns from 1024 px: the card at the width its lines
                // read at, the dossier — a form with tabs — taking the rest.
                // One column below, the card first.
                <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,560px)_minmax(0,1fr)]">
                    <Card padding="lg">
                        <CardBlock workerId={workerId} />
                    </Card>
                    <Card padding="lg">
                        <h2 className="overline m-0 mb-4 text-ink-subtle">Досьє</h2>
                        {worker ? (
                            <WorkerDossier
                                frame="page"
                                worker={worker}
                                canManageSystem={can('manage_system')}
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
                                // A page has no dialog to close: a save or an
                                // override that would close it reads the
                                // floor again instead.
                                onClose={() => void loadData()}
                                loadData={() => void loadData()}
                                liveAttendance={data?.liveAttendance ?? []}
                                liveShifts={data?.liveShifts ?? []}
                                attDate={attDate}
                            />
                        ) : (
                            <p className="m-0 text-[15px] text-ink-muted">
                                {isDataLoading
                                    ? 'Читаємо досьє…'
                                    : 'Досьє цієї людини немає у вашому списку панелі керування.'}
                            </p>
                        )}
                    </Card>
                </div>
            )}
        </div>
    );
}
