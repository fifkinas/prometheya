import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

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
import { PlanLine } from './PlanLine';
import { formatKyivMoment } from './kyivTime';
import {
    REFRESH_MS,
    phoneWorkplaceQuery,
    refusalText,
    statusOf,
    useTakeTable,
} from './useTakeTable';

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
 * The name in the dialog is never older than the tap (review of «З-5»,
 * 11.09.2026). That rule lives in `useTakeTable` since «П-10» (26.09.2026),
 * because the cabinet's «Стіл» tab takes tables through it too.
 *
 * The table is read only once `/auth/check` says the phone is signed in. A 401
 * from `/production/workplace` is not an ordinary answer to the api client —
 * it is taken as a dead session and the app-wide gate sends the phone to `/`,
 * which would throw the table code away before the person could sign in.
 */

/**
 * The BIND gate's own sentence («СК-24»), for a proxy that answered without
 * it: the sticker opens a table only to a phone that scanned a screen's code
 * today — the network stopped being the proof when the phones left it.
 */
const FLOOR_PROOF = 'Спочатку відскануйте код зі столу - так завод бачить, що ви тут';

/**
 * How long the card stays before the cabinet opens by itself («М-5»).
 *
 * Long enough to read the table's name and to press «Залишитися тут», short
 * enough that nobody standing at a bench thinks the phone has stopped.
 */
const HANDOVER_MS = 1200;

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
        ...phoneWorkplaceQuery(code),
        enabled: signedIn && code !== '',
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
    // not a 403 (since «СК-24» the floor proof: no table code scanned today).
    // A refused socket reconnects every ~3 s and fails the same way each time
    // — a phone on mobile data would knock on /ws for as long as the page
    // stays open.
    const channelOn =
        signedIn &&
        code !== '' &&
        workplaceQuery.data !== undefined &&
        statusOf(workplaceQuery.error) !== 403;
    useStationChannel(`station:${code}`, [queryKey], channelOn);

    /** The table the last `/bind` took this person from. Stays until they leave. */
    const [movedFrom, setMovedFrom] = useState<WorkplaceRef | null>(null);
    /**
     * This person's worker id, once a `/bind` has told us — the fallback for a
     * store written before it held the id, until `/auth/check` fills it.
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

    // A plain boolean and not a type guard: a guard's false branch would narrow
    // «somebody else holds it» down to «nobody holds it».
    // By the card's id («И-6h»): the occupant arrives without a payroll number.
    // A sitter with no id is masked, so never me: one's own seat is not masked,
    // and a phone that does not know its own card yet holds null as well.
    const isMine = (person: BoundWorker): boolean =>
        person.worker_id !== null && person.worker_id === (auth.workerId ?? selfId);

    const taking = useTakeTable({
        isMine,
        onBound: (result) => {
            setMovedFrom(result.moved_from);
            if (result.binding) {
                setHandingOver(true);
                setSelfId(result.binding.worker_id);
            }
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
                    workerId: session.worker_pk ?? null,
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

    const loginGate = (label: string) => (
        <div className="bg-canvas">
            {/* «СК-23»: the sticker is the fallback, and it cannot sign a
                worker in — only the code on the table's screen can (it is
                the proof the phone stands in the hall). A password account
                still signs in below. */}
            <p className="px-4 pt-8 text-center text-xl font-semibold tracking-tight text-ink">
                Щоб увійти і зайняти стіл {label}, відскануйте код з екрана цього столу
            </p>
            {/* The camera app opens a link in whichever browser it prefers,
                which is often not the one the person signed in with -- the
                cookie is per browser (owner, 19.09.2026: Chrome signed in,
                Samsung Internet asked again). */}
            <p className="px-4 pt-2 text-center text-sm text-ink-muted">
                Код на екрані змінюється сам, тому наклейка на столі вхід не відкриває. Якщо ви вже
                входили з цього телефона - відкрийте посилання у тому самому браузері.
            </p>
            <UnifiedLogin
                hasQrSession={auth.hasQrSession}
                sessionId={sessionId}
                onWorkerLogin={auth.login}
                onManagementLogin={() => void finishManagementLogin()}
                isSubmitting={auth.isSubmitting}
                notice={auth.qrRefusal}
                numberRefusal={auth.numberRefusal}
                onNumberEdit={auth.clearNumberRefusal}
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
                        {refusalText(error, FLOOR_PROOF)}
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

    const { workplace, occupant, own_binding: ownBinding, plan } = data;
    // A poll that failed while the card is up (a 429, a restart mid-deploy):
    // the card stays, and the reason it may be stale is said under it.
    const staleReason = error ? refusalText(error, "Немає зв'язку із сервером.") : null;

    // The dialog shows the current occupant, never a copy taken when it opened
    // (`useTakeTable`, the same cache entry as the card above).
    const dialogPerson = taking.dialogPerson;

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

    const bindError =
        taking.bindError && dialogPerson === null
            ? refusalText(taking.bindError, "Немає зв'язку із сервером.")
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

                        {/* «И-6d»: today's plan for this table — whom the shift
                            lead put here, or the posts it is for. */}
                        {plan && (
                            <div className="mt-5">
                                <PlanLine plan={plan} photos size="phone" />
                            </div>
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
                            onClick={() => void taking.take(code, data)}
                            isLoading={taking.pending && dialogPerson === null}
                        >
                            Зайняти стіл
                        </Button>
                    </>
                )}
            </Card>

            <OccupiedDialog
                occupant={dialogPerson}
                occupantChanged={taking.occupantChanged}
                tableLabel={workplace.label_uk}
                isPending={taking.pending}
                error={
                    taking.bindError && dialogPerson !== null
                        ? refusalText(taking.bindError, "Немає зв'язку із сервером.")
                        : staleReason
                }
                onDisplace={() => void taking.displaceShown()}
                onCancel={taking.cancel}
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
