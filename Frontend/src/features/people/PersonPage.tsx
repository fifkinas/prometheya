import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { Link, useLocation, useNavigate } from 'react-router-dom';

import { peopleApi } from '@/api/people.api';
import { peopleKeys, staffKeys } from '@/api/queryKeys';
import { staffApi, type PhotoOnlyPerson } from '@/api/staff.api';
import { Card, FullScreenLoader } from '@/components/ui';
import {
    useDirectorData,
    type DashboardData,
} from '@/features/control-panel/sections/useDirectorData';
import PanelDayControl from '@/features/panel/PanelDayControl';
import { usePanelDay } from '@/features/panel/panelDay';
import { usePanelSession } from '@/features/panel/usePanelSession';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { canManageRank, rankOf } from '@/lib/roles';

import { PersonProfile, ProfileLoadError } from './PersonProfile';
import PersonPageBody from './PersonPageBody';
import PhotoOnlyCard from './PhotoOnlyCard';
import { mayHandOutTableSignIn } from './tableSignIn';
import type { PersonPageState } from './usePersonOpener';

/** The list the page goes back to. */
const PEOPLE_LIST = '/panel/people/list';

/** The person's card, or the server's refusal in its own words (no retry: «Р-27k»). */
function CardBlock({ workerId }: { workerId: number }) {
    const profile = useQuery({
        queryKey: peopleKeys.profile(workerId),
        queryFn: () => peopleApi.profile(workerId),
    });
    if (profile.data) return <PersonProfile data={profile.data} mode="page" />;
    if (profile.isError) {
        return (
            <ProfileLoadError
                error={profile.error}
                onRetry={() => void profile.refetch()}
                retrying={profile.isFetching}
            />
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
 *
 * «Ж-16b» (24.12.2026): a holder of `edit_any_photo` opens a person they may
 * not manage, hidden or of their own rank or above, for the photograph alone
 * (`PhotoOnlyCard`): neither the body nor the card above is mounted, so no
 * tab of such a person is asked for.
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
    // «Р-27m»: the panel's day, not today's — every tab below takes it.
    const { day: attDate } = usePanelDay();
    const {
        data: dayData,
        isLoading: isDataLoading,
        refetch: loadData,
    } = useDirectorData(adminCode || '', attDate, permissions);
    // While a newly chosen day is read, the page keeps the last day it had
    // and says which day that was (`dataDay`): stepping a day must not blank
    // the card. The dossier reseeds its marks when the new day's read lands.
    // Held once per day: the hold only covers the moment a new day loads.
    const [held, setHeld] = useState<{ day: string; data: DashboardData } | null>(null);
    if (dayData && held?.day !== attDate) {
        setHeld({ day: attDate, data: dayData });
    }
    const data = dayData ?? held?.data;
    const dataDay = dayData ? attDate : (held?.day ?? attDate);
    const holdsPhotoRight = permissions.includes('edit_any_photo');
    const photoOnly = useQuery({
        queryKey: staffKeys.photoOnly(),
        queryFn: staffApi.getPhotoOnlyPeople,
        enabled: isReady && holdsPhotoRight,
    });
    const specLabel = useSpecLabels();

    if (isAuthChecking || !isReady) return <FullScreenLoader label="Відкриваємо картку" />;

    const worker = data?.workers.find((w) => w.id === workerId);
    const can = (right: string) => permissions.includes(right);
    // The server's roster rule (`person_profile.subject_for`): no
    // `submit_reports`, no card but one's own.
    const isSelf = String(workerId) === adminCode;
    const readsCards = can('submit_reports') || isSelf;

    // The person as the photo-only card needs them: from its own list for a
    // person the roster hides, the same four fields of the roster row for one
    // it shows. Null for everybody the reader opens as before.
    let forPhoto: PhotoOnlyPerson | null = null;
    if (holdsPhotoRight && !isSelf) {
        forPhoto = photoOnly.data?.find((p) => p.id === workerId) ?? null;
        if (
            !forPhoto &&
            worker &&
            !canManageRank(viewerRank ?? 0, rankOf(worker.role_rank, worker.system_role))
        ) {
            forPhoto = {
                id: worker.id,
                full_name: worker.full_name,
                post_label: worker.specialization ? specLabel(worker.specialization) : null,
                photo_version: worker.photo_version ?? null,
            };
        }
    }
    // Until that list has answered, and when it was refused, nobody the roster
    // hides is drawn as anybody else.
    const photoListPending = holdsPhotoRight && !isSelf && !forPhoto && photoOnly.isPending;
    const photoListFailed =
        holdsPhotoRight &&
        !isSelf &&
        !forPhoto &&
        photoOnly.isError &&
        (!worker || worker.is_hidden);

    return (
        <div className="flex w-full min-w-0 flex-col gap-4">
            <Link
                to={PEOPLE_LIST}
                className="inline-flex min-h-11 items-center gap-2 self-start rounded-md px-1 text-sm font-semibold text-ink-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:min-h-0"
            >
                <ArrowLeft size={16} aria-hidden="true" />
                Люди
            </Link>
            {/* Below 768 px there is no bar: the panel's day is a row here. A
                photograph has no day. */}
            {!forPhoto && (
                <div className="md:hidden">
                    <PanelDayControl row />
                </div>
            )}

            {forPhoto ? (
                <PhotoOnlyCard
                    key={forPhoto.id}
                    person={forPhoto}
                    onChanged={() => void loadData()}
                />
            ) : photoListPending ? (
                <p className="m-0 text-[15px] text-ink-muted">Читаємо дані людини…</p>
            ) : photoListFailed ? (
                <ProfileLoadError
                    error={photoOnly.error}
                    onRetry={() => void photoOnly.refetch()}
                    retrying={photoOnly.isFetching}
                />
            ) : worker ? (
                <PersonPageBody
                    // Remounted per person: the dossier hook snapshots its
                    // subject on mount, and one person's half-typed
                    // correction must not carry over to the next.
                    key={worker.id}
                    worker={worker}
                    canManageSystem={can('manage_system')}
                    // «Ж-14»: the gate of the journal route, said once.
                    canReadJournal={
                        can('view_all_logs') && (can('view_action_logs') || can('view_people_logs'))
                    }
                    canAssignRoles={can('assign_roles')}
                    canOverrideAttendance={can('override_attendance')}
                    canEditContacts={can('register_workers')}
                    canSetTableSignIn={mayHandOutTableSignIn(can)}
                    canSeePay={can('export_salary')}
                    canManageRates={can('manage_pay_rates')}
                    canViewProduction={can('view_production')}
                    canCorrectProduction={can('correct_production')}
                    canArchive={can('archive_workers')}
                    canMerge={can('merge_workers')}
                    // «ДЛ-1c»: a merge started from the duplicate lands on the kept card.
                    onMerged={(keptId) => void navigate(`/panel/people/${String(keptId)}`)}
                    viewerCode={adminCode ?? null}
                    viewerRole={role || ''}
                    viewerRank={viewerRank}
                    stealthGuard={guards?.stealth ?? null}
                    liveAttendance={data?.liveAttendance ?? []}
                    attendanceDay={dataDay}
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
