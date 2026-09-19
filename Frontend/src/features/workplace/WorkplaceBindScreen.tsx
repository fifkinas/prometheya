import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { productionApi } from '@/api/production.api';
import type { BoundWorker, PhoneWorkplace, WorkplaceRef } from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { UnifiedLogin } from '@/features/auth/UnifiedLogin';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { useStationChannel } from '@/hooks/useStationChannel';
import { useAuthStore } from '@/store/useAuthStore';
import { Avatar, Button, Card, EmptyState, FullScreenLoader, useToast } from '@/components/ui';

import { BoundCard } from './BoundCard';
import { OccupiedDialog } from './OccupiedDialog';
import { formatKyivMoment } from './kyivTime';

/**
 * `/w/:code` — what a worker's phone opens by scanning the QR on a table
 * (batch «З», «З-5»).
 *
 * Its own chunk, and only the login pieces it needs: `UnifiedLogin` and
 * `useWorkerAuth` directly, not the MobileAuth bundle, which drags in stats,
 * printing and AdminDashboard for a three-second interaction (plan, «З-5»).
 *
 * Nothing is taken on arrival. The screen reads the table and waits for the
 * button: a phone that scans a code from inside a pocket, or a colleague
 * pointing a camera at the wrong table, must never displace the person who is
 * working there. Whoever holds the table is named on the card and again in the
 * dialog, before «Пересісти сюди» exists anywhere on screen.
 *
 * The name in the dialog is never older than the tap. `displace` releases
 * whoever holds the table when it arrives, not whoever the phone showed, so
 * the table is read again before the dialog opens and again before the
 * displacing `/bind` goes out; if the person changed in between, nothing is
 * sent and the dialog shows the new name (review of «З-5», 11.09.2026).
 *
 * The table is read only once `/auth/check` says the phone is signed in. A 401
 * from `/production/workplace` is not an ordinary answer to the api client —
 * it is taken as a dead session and the app-wide gate sends the phone to `/`,
 * which would throw the table code away before the person could sign in.
 */

const BIND_OFF_LAN =
    'Заводська мережа не бачить цей телефон. Підключіться до заводського Wi-Fi і відскануйте код ще раз.';

/** The poll that stands in for the socket on a phone — see the channel below. */
const REFRESH_MS = 30_000;

/**
 * How long the card stays before the cabinet opens by itself («М-5»).
 *
 * Long enough to read the table's name and to press «Залишитися тут», short
 * enough that nobody standing at a bench thinks the phone has stopped.
 */
const HANDOVER_MS = 1200;

/**
 * The server's own sentence when it sent one, else the contract's sentence for
 * the same refusal. `ApiError` falls back to «API Error: 404» when a proxy
 * answered instead of the backend, and that is not something to show a worker.
 */
function refusalText(error: unknown, fallback: string): string {
    if (error instanceof ApiError) {
        const detail = (error.data as { detail?: unknown } | null)?.detail;
        return typeof detail === 'string' && detail ? detail : fallback;
    }
    return error instanceof Error && error.message ? error.message : fallback;
}

function statusOf(error: unknown): number | null {
    return error instanceof ApiError ? error.status : null;
}

/** A 4xx is the server's answer and asking again changes nothing; the network is worth two more tries. */
function retryTransient(failures: number, error: unknown): boolean {
    const status = statusOf(error);
    if (status !== null && status < 500) return false;
    return failures < 2;
}

export default function WorkplaceBindScreen() {
    const { code = '' } = useParams<{ code: string }>();
    const navigate = useNavigate();
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');
    const queryClient = useQueryClient();
    const toast = useToast();
    const setAuthData = useAuthStore((state) => state.setAuthData);

    const auth = useWorkerAuth(sessionId);
    const signedIn = auth.status === 'success';

    const queryKey = productionKeys.phoneWorkplace(code);
    const workplaceQuery = useQuery({
        queryKey,
        queryFn: () => productionApi.getWorkplaceForPhone(code),
        enabled: signedIn && code !== '',
        retry: retryTransient,
        refetchInterval: REFRESH_MS,
        refetchOnWindowFocus: true,
    });

    // Keeps the card honest when the station displaces this person. On a phone
    // the server refuses the `station:*` subscription — it needs the kiosk
    // cookie, which only a station holds — and the hook takes that refusal
    // silently: the screen then lives on the 30-second poll and the refetch on
    // returning to the tab, both above. Kept anyway, so the day a phone is
    // allowed to listen, this screen already does.
    //
    // Opened only once the table has been read and while the last answer is
    // not the off-LAN 403. Off the plant network /ws closes the handshake
    // before accept(), the hook reconnects every ~3 s, and every attempt fails
    // the same way — a phone on mobile data would knock on /ws for as long as
    // the page stays open.
    const channelOn =
        signedIn &&
        code !== '' &&
        workplaceQuery.data !== undefined &&
        statusOf(workplaceQuery.error) !== 403;
    useStationChannel(`station:${code}`, [queryKey], channelOn);

    /**
     * The worker id the dialog was opened for. Set = the dialog is wanted; the
     * person it shows is always the current read, so a poll that brings back
     * somebody else changes the name in front of the reader, and the dialog
     * then says that the person changed.
     */
    const [dialogSeenId, setDialogSeenId] = useState<number | null>(null);
    /** A re-read of the table before the dialog opens or before `displace` goes out. */
    const [checking, setChecking] = useState(false);
    /** The table the last `/bind` took this person from. Stays until they leave. */
    const [movedFrom, setMovedFrom] = useState<WorkplaceRef | null>(null);
    /**
     * This person's worker id, once a `/bind` has told us. The store holds
     * only the payroll code, and a binding whose `unique_code` is null would
     * otherwise never be recognised as one's own.
     */
    const [selfId, setSelfId] = useState<number | null>(null);
    /**
     * The cabinet is opening, because this phone took the table just now.
     *
     * Armed here and nowhere else. The bound card below is reached by every
     * already-bound person on a plain load, on a focus refetch, on the
     * 30-second poll, and by re-scanning one's own sticker — the server answers
     * `bound` to all of them without a tap. A redirect on that branch would
     * throw a person off this screen every time they looked at it.
     */
    const [handingOver, setHandingOver] = useState(false);

    useEffect(() => {
        if (!handingOver) return;
        const timer = setTimeout(
            () => navigate('/cabinet?from=table', { replace: true }),
            HANDOVER_MS,
        );
        return () => clearTimeout(timer);
    }, [handingOver, navigate]);

    const bindMutation = useMutation({
        /** `false`: take a free table. A number: displace that person, and only them. */
        mutationFn: (displace: false | number) =>
            displace === false
                ? productionApi.bind(code, undefined)
                : productionApi.bind(code, true, displace),
        onSuccess: (result) => {
            if (result.result === 'occupied') {
                // Somebody sat down between the read and the tap. That is an
                // answer, not a refusal: show who, and let the person choose.
                queryClient.setQueryData<PhoneWorkplace>(queryKey, (prev) =>
                    prev
                        ? { ...prev, workplace: result.workplace, occupant: result.occupant }
                        : prev,
                );
                setDialogSeenId(result.occupant?.worker_id ?? null);
                return;
            }
            setDialogSeenId(null);
            setMovedFrom(result.moved_from);
            if (result.binding) {
                setHandingOver(true);
                setSelfId(result.binding.worker_id);
                queryClient.setQueryData<PhoneWorkplace>(queryKey, {
                    workplace: result.workplace,
                    occupant: result.binding,
                    own_binding: null,
                });
            }
            void queryClient.invalidateQueries({ queryKey });
        },
    });

    const releaseMutation = useMutation({
        mutationFn: () => productionApi.release(),
        onSuccess: (result) => {
            // Let go during the hand-off: there is no table to open a cabinet
            // tab for any more, so the phone stays where the person tapped.
            setHandingOver(false);
            setMovedFrom(null);
            if (result.released && result.workplace?.code === code) {
                const workplace = result.workplace;
                queryClient.setQueryData<PhoneWorkplace>(queryKey, (prev) =>
                    prev ? { ...prev, workplace, occupant: null } : prev,
                );
            }
            void queryClient.invalidateQueries({ queryKey });
        },
    });

    /**
     * Who holds the table right now, straight from the server. `null` when the
     * read failed: the reason is then the query's error, which the card and
     * the dialog already show, and nothing is decided on a stale answer.
     * GET /workplace has no rate bucket, so this costs nothing from `/bind`'s.
     */
    const readOccupantNow = async (): Promise<{ occupant: BoundWorker | null } | null> => {
        setChecking(true);
        try {
            const result = await workplaceQuery.refetch();
            if (result.isError || !result.data) return null;
            return { occupant: result.data.occupant };
        } finally {
            setChecking(false);
        }
    };

    const finishManagementLogin = async () => {
        // The same hand-off as MobileAuth: the cookie has just been set, so ask
        // the backend whose it is, and give the answer to the app-wide gates
        // that would otherwise not learn a session appeared without a reload.
        try {
            const session = await foremanApi.checkSession();
            queryClient.setQueryData(authKeys.managementSession(), session);
            if (session.status === 'success' && session.worker_id) {
                setAuthData({
                    workerCode: session.worker_id,
                    workerName: session.full_name ?? session.worker_id,
                    role: session.role ?? null,
                    hasTg: true,
                });
                return;
            }
            toast.error(session.detail || 'Не вдалося перевірити сесію');
        } catch {
            toast.error("Помилка зв'язку з сервером");
        }
    };

    // A plain boolean and not a type guard: a guard's false branch would narrow
    // «somebody else holds it» down to «nobody holds it».
    const isMine = (person: BoundWorker): boolean =>
        (auth.workerNumber !== '' && person.unique_code === auth.workerNumber) ||
        person.worker_id === selfId;

    const loginGate = (label: string) => (
        <div className="bg-canvas">
            <p className="px-4 pt-8 text-center text-xl font-semibold tracking-tight text-ink">
                Увійдіть, щоб зайняти стіл {label}
            </p>
            {/* The camera app opens a sticker in whichever browser it prefers,
                which is often not the one the person signed in with -- the
                cookie is per browser, so the old session is simply not here.
                Without this line the screen reads as «the login was lost»
                (owner, 19.09.2026: Chrome signed in, Samsung Internet asked
                again). */}
            <p className="px-4 pt-2 text-center text-sm text-ink-muted">
                Якщо ви вже входили з цього телефона — відкрийте посилання у тому самому браузері,
                або увійдіть тут ще раз.
            </p>
            <UnifiedLogin
                hasQrSession={auth.hasQrSession}
                sessionId={sessionId}
                onWorkerLogin={auth.login}
                onManagementLogin={() => void finishManagementLogin()}
                isSubmitting={auth.isSubmitting}
            />
        </div>
    );

    if (auth.status === 'checking') return <FullScreenLoader label="Перевіряємо сесію" />;

    if (auth.status === 'error') {
        return (
            <Screen>
                <EmptyState
                    title="Не вдалося перевірити сесію"
                    description={auth.message || "Немає зв'язку із сервером."}
                    action={
                        <Button
                            size="lg"
                            onClick={
                                auth.canRetry ? auth.retryCheck : () => window.location.reload()
                            }
                        >
                            Спробувати ще раз
                        </Button>
                    }
                />
            </Screen>
        );
    }

    // The label is unknown until the table has been read, and the table is
    // not read before sign-in — so the code from the QR stands in for it.
    if (!signedIn) return loginGate(code);

    const { data, error } = workplaceQuery;
    const errorStatus = statusOf(error);

    if (code === '' || errorStatus === 404) {
        return (
            <Screen>
                <EmptyState
                    title="Стіл не знайдено"
                    description={refusalText(
                        error,
                        `Стіл «${code}» не знайдено. Перевірте QR на столі.`,
                    )}
                />
            </Screen>
        );
    }

    // The cookie died between /auth/check and this read. The api client's
    // session gate acts on the same 401; this is what shows until it does.
    if (errorStatus === 401) return loginGate(data?.workplace.label_uk ?? code);

    if (errorStatus === 403) {
        return (
            <Screen>
                <Card padding="lg">
                    <p role="alert" className="text-lg font-semibold leading-relaxed text-ink">
                        {refusalText(error, BIND_OFF_LAN)}
                    </p>
                    <Button
                        size="xl"
                        className="mt-6"
                        onClick={() => void workplaceQuery.refetch()}
                        isLoading={workplaceQuery.isFetching}
                    >
                        Спробувати ще раз
                    </Button>
                </Card>
            </Screen>
        );
    }

    if (!data) {
        if (!error) return <FullScreenLoader />;
        return (
            <Screen>
                <Card padding="lg">
                    <p className="font-mono text-sm text-ink-subtle">{code}</p>
                    <p role="alert" className="mt-2 text-lg font-semibold leading-relaxed text-ink">
                        {refusalText(error, "Немає зв'язку із сервером.")}
                    </p>
                    <Button
                        size="xl"
                        className="mt-6"
                        onClick={() => void workplaceQuery.refetch()}
                        isLoading={workplaceQuery.isFetching}
                    >
                        Спробувати ще раз
                    </Button>
                </Card>
            </Screen>
        );
    }

    const { workplace, occupant, own_binding: ownBinding } = data;
    // A poll that failed while the card is up (a 429, a restart mid-deploy):
    // the card stays, and the reason it may be stale is said under it.
    const staleReason = error ? refusalText(error, "Немає зв'язку із сервером.") : null;

    // The dialog shows the current occupant, never a copy taken when it opened.
    // Once the table is free or turns out to be one's own, the wish to see the
    // dialog is dropped too, so a later poll cannot pop it open by itself.
    const dialogPerson = dialogSeenId !== null && occupant && !isMine(occupant) ? occupant : null;
    if (dialogSeenId !== null && dialogPerson === null) setDialogSeenId(null);

    // One's own binding comes first, even at a table switched off since:
    // leaving must stay possible whatever happened to the table.
    if (occupant && isMine(occupant)) {
        return (
            <Screen>
                <BoundCard
                    workplace={workplace}
                    binding={occupant}
                    movedFrom={movedFrom}
                    isReleasing={releaseMutation.isPending}
                    error={
                        releaseMutation.error
                            ? refusalText(releaseMutation.error, "Немає зв'язку із сервером.")
                            : staleReason
                    }
                    onRelease={() => releaseMutation.mutate()}
                    handingOver={handingOver}
                    onStay={() => setHandingOver(false)}
                    onOpenCabinet={() => navigate('/cabinet?from=table')}
                />
            </Screen>
        );
    }

    const takeTable = async () => {
        bindMutation.reset();
        setDialogSeenId(null);
        // Free as last read: `/bind` without `displace` cannot push anyone off,
        // and a table taken meanwhile comes back as `occupied`.
        if (!occupant) {
            bindMutation.mutate(false);
            return;
        }
        // Occupied as last read, and that read may be half a minute old or
        // older after the tab slept: read again and name whoever sits there now.
        const now = await readOccupantNow();
        if (!now) return;
        if (now.occupant === null) bindMutation.mutate(false);
        else if (!isMine(now.occupant)) setDialogSeenId(now.occupant.worker_id);
    };

    const displaceShown = async (shown: BoundWorker) => {
        bindMutation.reset();
        // The last look before somebody loses the table. The server releases
        // whoever holds it when `displace` arrives, so the phone checks that
        // this is still the person on screen; if not, it sends nothing and the
        // dialog re-renders with the new name and says so.
        const now = await readOccupantNow();
        if (!now) return;
        if (now.occupant === null) {
            setDialogSeenId(null);
            bindMutation.mutate(false);
            return;
        }
        if (isMine(now.occupant) || now.occupant.worker_id !== shown.worker_id) return;
        // The id goes with the request: the server refuses to release anyone
        // else, which closes the gap between this read and the write.
        bindMutation.mutate(shown.worker_id);
    };

    const bindError =
        bindMutation.error && dialogPerson === null
            ? refusalText(bindMutation.error, "Немає зв'язку із сервером.")
            : null;

    return (
        <Screen>
            <Card padding="lg">
                <h1 className="text-3xl font-semibold tracking-tight text-ink">
                    {workplace.label_uk}
                </h1>
                <p className="mt-1 font-mono text-sm text-ink-subtle">{workplace.code}</p>

                {!workplace.is_active ? (
                    // The contract's own sentence for a switched-off table. No
                    // button: `/bind` would refuse it with the same words.
                    <p
                        role="status"
                        className="mt-6 rounded-lg border border-line bg-surface-raised px-4 py-3 text-base text-ink"
                    >
                        Стіл «{workplace.label_uk}» вимкнено. Попросіть керівника зміни увімкнути
                        його.
                    </p>
                ) : (
                    <>
                        {occupant ? (
                            <div className="mt-6 flex items-center gap-3">
                                <Avatar
                                    name={occupant.full_name}
                                    src={workerPhotoUrl(
                                        occupant.worker_id,
                                        'thumb',
                                        occupant.photo_version,
                                    )}
                                    size="md"
                                />
                                <div className="min-w-0">
                                    <p className="text-sm text-ink-muted">Зараз за столом</p>
                                    <p className="font-semibold text-ink">{occupant.full_name}</p>
                                    <p className="text-sm text-ink-muted">
                                        з {formatKyivMoment(occupant.bound_at)}
                                    </p>
                                </div>
                            </div>
                        ) : (
                            <p className="mt-6 text-base text-ink-muted">Стіл вільний.</p>
                        )}

                        {ownBinding && (
                            <p
                                role="status"
                                className="mt-5 rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink-muted"
                            >
                                Зараз ви за столом {ownBinding.label_uk}. Якщо займете цей, той стіл
                                звільниться.
                            </p>
                        )}

                        {(bindError ?? staleReason) && (
                            <p
                                role="alert"
                                className="mt-5 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                            >
                                {bindError ?? staleReason}
                            </p>
                        )}

                        <Button
                            size="xl"
                            className="mt-6"
                            onClick={() => void takeTable()}
                            isLoading={
                                (bindMutation.isPending || checking) && dialogPerson === null
                            }
                        >
                            Зайняти стіл
                        </Button>
                    </>
                )}
            </Card>

            <OccupiedDialog
                occupant={dialogPerson}
                occupantChanged={dialogPerson !== null && dialogPerson.worker_id !== dialogSeenId}
                tableLabel={workplace.label_uk}
                isPending={bindMutation.isPending || checking}
                error={
                    bindMutation.error && dialogPerson !== null
                        ? refusalText(bindMutation.error, "Немає зв'язку із сервером.")
                        : staleReason
                }
                onDisplace={() => {
                    if (dialogPerson) void displaceShown(dialogPerson);
                }}
                onCancel={() => {
                    bindMutation.reset();
                    setDialogSeenId(null);
                }}
            />
        </Screen>
    );
}

/**
 * A phone screen: the card at the top where the thumb starts, a 16px gutter
 * and nothing wider than a phone needs on a desktop either.
 */
function Screen({ children }: { children: ReactNode }) {
    return (
        <div className="min-h-screen bg-canvas px-4 py-6">
            <div className="mx-auto flex w-full max-w-lg flex-col gap-4">{children}</div>
        </div>
    );
}
