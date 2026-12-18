import { useCallback, useState } from 'react';
import { useSearchParams, useNavigate, Navigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ClipboardCheck, Printer } from 'lucide-react';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { useStats } from '@/MobileAuth/hooks/useStats';
import { useMobilePrint } from '@/MobileAuth/hooks/useMobilePrint';
import NewPhoneScreen from '@/features/auth/NewPhoneScreen';
import { UnifiedLogin } from '@/features/auth/UnifiedLogin';
import { useLeaveNotice } from '@/features/auth/hooks/useLogout';
import { TableSeatScreen } from '@/features/workplace/TableSeatScreen';
import { Dashboard } from '@/MobileAuth/components/Dashboard';
import { AdminDashboard } from '@/MobileAuth/components/AdminDashboard';
import { PrintModal } from '@/MobileAuth/components/PrintModal';
import { foremanApi } from '@/api/foreman.api';
import { homeApi } from '@/api/home.api';
import { authKeys, foremanKeys, homeKeys } from '@/api/queryKeys';
import { HomeCabinet } from '@/MobileAuth/components/HomeCabinet';
import TraineePrintForm from '@/features/staff/TraineePrintForm';
import { useAuthStore } from '@/store/useAuthStore';
import { todayKyivISO } from '@/lib/date';
import {
    Button,
    EmptyState,
    FullScreenLoader,
    Modal,
    ThemeToggleButton,
    useToast,
} from '@/components/ui';

interface MobileAuthProps {
    /**
     * Render the worker cabinet even for a session that would normally be
     * sent to a panel. `/cabinet` is the door back: without it, a director
     * following «Кабінет працівника» would bounce straight off `/` into the
     * control panel again.
     */
    cabinet?: boolean;
}

export default function MobileAuth({ cabinet = false }: MobileAuthProps) {
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');
    const navigate = useNavigate();
    const toast = useToast();
    const queryClient = useQueryClient();
    const setAuthData = useAuthStore((state) => state.setAuthData);
    const leaveNotice = useLeaveNotice();

    // «Вхід для керівництва» and the `managementLogin` flag it toggled are
    // gone. There is one login screen now: it asks for a contact, asks the
    // server which door that opens, and shows the password step by itself when
    // the answer is a management account (owner's decision, 21.08.2026).

    // «Етикетки для стажерів» from the phone. The right comes from the session,
    // not from the role in the store: the director hands this one out from
    // «Системні ролі» now, so a list of roles on the client would be a copy of
    // a rule that changes without a deploy. check-session answers only for
    // people who sign in with a password, which is precisely the group that
    // could hold it — an ordinary worker gets nothing and sees no button.
    const [traineePrintOpen, setTraineePrintOpen] = useState(false);

    /**
     * «Дані за день» — which day the cabinet is showing.
     *
     * Held here rather than inside the Dashboard because it is what `useStats`
     * is keyed by, and the hook is what the print modal refetches through. The
     * default is today, and the picker refuses anything later.
     *
     * Kyiv's today, not the phone's: the server's day is the plant's, and it
     * refuses a date ahead of it. A phone whose clock or timezone ran ahead
     * opened the cabinet on a day that did not exist yet and got a blank
     * «Огляд» for it — see `todayKyivISO`.
     */
    const [statsDay, setStatsDay] = useState<string>(todayKyivISO());

    const {
        status,
        message,
        canRetry,
        retryCheck,
        workerNumber,
        workerId,
        workerName,
        role,
        hasQrSession,
        isSubmitting,
        login,
        seat,
        qrRefusal,
        numberRefusal,
        clearNumberRefusal,
        newPhone,
        finishNewPhone,
        leaveNewPhone,
    } = useWorkerAuth(sessionId);

    /**
     * The scanned code whose seat answer has been read («СК-23»): the screen
     * that says it is shown once, and «Відкрити кабінет» leaves it for good.
     */
    const [seatRead, setSeatRead] = useState<string | null>(null);
    const leaveSeat = useCallback(
        (atTable: boolean) => {
            setSeatRead(sessionId);
            // Seated: the cabinet on its «Стіл» tab, the code out of the
            // address bar. Not seated: the ordinary landing of this session.
            if (atTable) void navigate('/cabinet?from=table', { replace: true });
        },
        [navigate, sessionId],
    );
    const { stats, error: statsError, fetchStats } = useStats(workerNumber, statsDay);
    const printLogic = useMobilePrint(() => {
        void fetchStats();
    });

    const { data: session, isFetched: sessionChecked } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
        enabled: status === 'success',
    });
    const sessionPermissions = session?.status === 'success' ? (session.permissions ?? []) : [];
    const canPrintForTrainees = sessionPermissions.includes('print_trainee_labels');
    /**
     * How far this session prints for other people («Л-1»).
     *
     * The server decides it once, from the right AND the post's trade
     * (`foreman_service.reach_of`), and both print screens read that one
     * answer. Absent — an older bundle, or the error answer — reads as
     * «nobody»: no list is offered and nothing is refused.
     */
    const printReach = session?.status === 'success' ? (session.print_for ?? 'nobody') : 'nobody';
    /**
     * Which screen this phone opens on, decided by the server («Л-2d», fix 7i).
     *
     * Rank plus rights, not a role code: the three `'sub_admin'` literals that
     * used to stand here would have sent the plant's one foreman into a desktop
     * control panel the morning «Л-2c» moves her onto her post's own bundle.
     * Absent — an older server, or the error answer — reads as «cabinet», the
     * screen everybody can open.
     */
    const landing = session?.status === 'success' ? (session.landing ?? 'cabinet') : 'cabinet';
    /**
     * Whether the cabinet is the whole-plant roster instead of the one-person
     * dashboard. The same reach that decides printing decides this: the list is
     * for the person who may print for anybody on it.
     */
    const adminView = session?.status === 'success' ? (session.admin_view ?? false) : false;
    /**
     * The whole-plant roster, and the tab-less screen that goes with it.
     *
     * `/cabinet` wins over it: somebody who followed «Кабінет працівника» asked
     * for their own day and their own labels, not for the plant list. The role
     * literal this replaces could not tell the two apart because no holder of
     * it ever reached `/cabinet`.
     */
    const plantRoster = adminView && !cabinet;
    /** The bundle's own name, for the roster header's badge — see `bundleLabel`. */
    const roleLabel = session?.status === 'success' ? (session.role_label ?? null) : null;

    /**
     * «СК-45», D9: the home cabinet, for a browser with no floor session.
     *
     * Asked only once the floor has said «not signed in», so a phone holding
     * both cookies always opens the floor cabinet, and never with a scanned
     * code in the address: at a table the code is the door, exactly as before,
     * and a home session neither helps nor hinders it. Kept until something
     * asks again (a confirmed login, a read that answered 401, «Вийти»), so the
     * sentence about a session that ended is read once and not refetched away.
     */
    const homeSession = useQuery({
        queryKey: homeKeys.session(),
        queryFn: homeApi.session,
        enabled: status === 'needs_interaction' && !sessionId,
        retry: false,
        staleTime: Infinity,
        refetchOnWindowFocus: false,
    });

    const finishManagementLogin = async () => {
        // The 2FA poll has just set the cookie; ask the backend who it belongs
        // to instead of trusting client state (same rule as ForemanDashboardDirect).
        try {
            const session = await foremanApi.checkSession();
            // Hand the answer to the app-wide overlays instead of making them
            // ask for it again: this login happened without a page load, so
            // nothing else would tell them a session had appeared — and the
            // very next thing that has to happen is the password gate, if the
            // password this person just used was issued by a director.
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

    if (status === 'checking') return <FullScreenLoader label="Перевіряємо сесію" />;

    if (status === 'error') {
        // This used to draw an empty red card with no action at all:
        // the classes error-card-alert / error-icon / error-title existed
        // in no stylesheet, and the only way out of that state was clearing
        // the cookie by hand in the browser.
        //
        // And then it drew the wrong sentence: «QR-код застарів» for a failure
        // that is never about the QR code — see describeSessionFailure. Retry
        // in place rather than reloading `/`: a reload throws away the scanned
        // `?session=`, so the connection coming back would cost a fresh scan.
        return (
            <div className="flex min-h-screen w-full flex-col items-center justify-center gap-6 bg-canvas p-6">
                <EmptyState
                    icon={<AlertTriangle size={40} aria-hidden="true" />}
                    title="Не вдалося перевірити сесію"
                    description={message || "Немає зв'язку із сервером."}
                />
                {canRetry ? (
                    <Button onClick={retryCheck}>Спробувати ще раз</Button>
                ) : (
                    <Button onClick={() => window.location.assign('/')}>Спробувати ще раз</Button>
                )}
                <p className="max-w-[320px] text-center text-sm text-ink-subtle">
                    Якщо не допомогло - перевірте Wi-Fi і покличте бригадира.
                </p>
            </div>
        );
    }

    if (status === 'success' && seat && sessionId && seatRead !== sessionId) {
        // «СК-23»: the table's one code signed this phone in, and either
        // seated it or says why not — before any landing, so a manager
        // sitting down at a bench is told so too.
        return <TableSeatScreen seat={seat} sessionId={sessionId} onOpenCabinet={leaveSeat} />;
    }

    if (status === 'success') {
        // The landing is the server's answer, not a list of role names. A role
        // list here is what stranded «Програміст» — every right there is, and a
        // worker cabinet with no way out (28.08.2026) — and it is the same rule
        // useManagementSession states: re-listing roles on the frontend once
        // locked the director out of /director.
        //
        // The foreman's «stay in the cabinet» arm used to be the literal
        // `role !== 'sub_admin'`; it is now `landing === 'cabinet'`, which the
        // server computes from rank and rights. It answers the same for every
        // shape the plant actually wears — including a foreman whose panel
        // right was ticked on by hand, who keeps the cabinet the literal gave
        // him — and it keeps answering it once that foreman is moved onto a
        // post bundle no literal can name («Л-2c»).
        if (!cabinet) {
            // check-session is already in flight for the trainee-labels
            // button; the landing waits for the same answer instead of
            // guessing from the role and flashing the wrong screen.
            if (!sessionChecked) return <FullScreenLoader label="Перевіряємо сесію" />;
            // «Р-27», pass 3: the control panel and the HR page are one
            // «Панель»; it lands on the section this session opens.
            if (landing === 'control_panel' || landing === 'hr') {
                return <Navigate to="/panel" replace />;
            }
        }

        // The best door this session can open — drawn as a button in the
        // cabinet, so the way back out of «Кабінет працівника» is visible
        // rather than remembered. Null for an ordinary worker.
        const panelAction =
            sessionPermissions.includes('access_control_panel') ||
            sessionPermissions.includes('view_all_logs')
                ? { label: 'Панель', onClick: () => navigate('/panel') }
                : sessionPermissions.includes('view_warehouse')
                  ? { label: 'Склад', onClick: () => navigate('/warehouse') }
                  : sessionPermissions.includes('submit_reports')
                    ? { label: 'Панель бригадира', onClick: () => navigate('/foreman-dashboard') }
                    : null;

        return (
            <div className="min-h-screen w-full bg-canvas">
                <Modal
                    isOpen={traineePrintOpen}
                    onClose={() => setTraineePrintOpen(false)}
                    title="Етикетки для стажерів"
                    description="Для того, хто ще не оформлений - номер вписують від руки."
                    placement="bottom"
                >
                    <TraineePrintForm onPrinted={() => setTraineePrintOpen(false)} />
                </Modal>

                {printLogic.isPrintModalOpen && (
                    <PrintModal
                        printStep={printLogic.printStep}
                        setPrintStep={printLogic.setPrintStep}
                        setPrintRole={printLogic.setPrintRole}
                        printAmount={printLogic.printAmount}
                        setPrintAmount={printLogic.setPrintAmount}
                        printStartFrom={printLogic.printStartFrom}
                        setPrintStartFrom={printLogic.setPrintStartFrom}
                        printResultMsg={printLogic.printResultMsg}
                        targetName={printLogic.targetWorkerName}
                        printFailed={printLogic.printFailed}
                        onPrint={printLogic.executePrint}
                        onClose={printLogic.resetAndClose}
                    />
                )}

                {/* «Етикетки для стажерів» used to float above whichever
                    dashboard was drawn, which put a printing control on the
                    first screenful of a cabinet whose own print button was
                    four screenfuls down. It now travels into the cabinet's
                    «Друк» tab, beside the button it belongs next to. The
                    foreman's admin view has no tabs, so it keeps the standing
                    button — and «admin view» is now the server's word for that
                    screen, not the role code it used to be spelled with. */}
                {canPrintForTrainees && plantRoster && (
                    <div className="px-5 pt-5">
                        <Button
                            size="lg"
                            variant="secondary"
                            onClick={() => setTraineePrintOpen(true)}
                        >
                            <Printer size={16} aria-hidden="true" />
                            Етикетки для стажерів
                        </Button>
                    </div>
                )}

                {plantRoster ? (
                    <div className="flex flex-col gap-4 p-5">
                        <Button
                            size="lg"
                            variant="secondary"
                            onClick={() => navigate('/foreman-dashboard')}
                        >
                            <ClipboardCheck size={16} aria-hidden="true" />
                            Відкрити панель бригадира
                        </Button>
                        <AdminDashboard
                            workerName={workerName}
                            workerNumber={workerNumber}
                            role={role}
                            // The bundle's own name for the header badge: the
                            // local map answers nothing for a post code, and a
                            // blank badge over a name reads as a broken build.
                            roleLabel={roleLabel}
                            permissions={sessionPermissions}
                            // «Л-1d»: the name travels with the code, so the
                            // dialog asks «Яку етикетку друкуємо для {ПІБ}?»
                            // instead of «Хто ви сьогодні?» about a man who is
                            // not holding the phone.
                            onPrintClick={(tc, name) => {
                                printLogic.setTargetWorkerCode(tc || null);
                                printLogic.setTargetWorkerName(tc ? (name ?? null) : null);
                                printLogic.setIsPrintModalOpen(true);
                            }}
                        />
                    </div>
                ) : (
                    <Dashboard
                        workerName={workerName}
                        workerNumber={workerNumber}
                        workerId={workerId}
                        stats={stats}
                        statsError={statsError}
                        onRetryStats={() => void fetchStats()}
                        day={statsDay}
                        onDayChange={setStatsDay}
                        onPrintClick={() => {
                            printLogic.setTargetWorkerCode(null);
                            printLogic.setTargetWorkerName(null);
                            printLogic.setIsPrintModalOpen(true);
                        }}
                        {...(panelAction ? { panelAction } : {})}
                        {...(printReach !== 'nobody'
                            ? {
                                  printForOthers: {
                                      foremanCode: workerNumber,
                                      // Empty for everybody the control is not
                                      // for — the server decides that, exactly
                                      // as it decides the reach above.
                                      assignablePosts:
                                          (session?.status === 'success'
                                              ? session.assignable_posts
                                              : undefined) ?? [],
                                      isPrinting:
                                          printLogic.isPrintModalOpen &&
                                          printLogic.printStep === 'PRINTING',
                                      onPrint: printLogic.printFor,
                                  },
                              }
                            : {})}
                        {...(canPrintForTrainees
                            ? {
                                  traineePrintAction: {
                                      label: 'Етикетки для стажерів',
                                      onClick: () => setTraineePrintOpen(true),
                                  },
                              }
                            : {})}
                    />
                )}
            </div>
        );
    }

    if (!sessionId && homeSession.isPending) {
        return <FullScreenLoader label="Перевіряємо сесію" />;
    }
    if (!sessionId && homeSession.data?.kind === 'home') {
        // Keyed by the session's own end, fixed at login: another session in
        // this tab is another cabinet, mounted fresh, never this one re-labelled.
        return (
            <HomeCabinet key={homeSession.data.check.expires_at} check={homeSession.data.check} />
        );
    }
    // A failure of the home question is not a failure of the login page: the
    // door from the plant still works, so the form is drawn as before.
    const homeNotice =
        !sessionId && homeSession.data?.kind === 'none' ? homeSession.data.notice : null;

    // One screen for everybody who is not signed in — with a scanned code and
    // without one. The «Потрібен QR-код» dead end used to be reached before
    // anybody had typed anything, which is why a promoted manager standing at
    // their own front door was told to go and find a tablet.
    return (
        <div className="relative min-h-screen w-full bg-canvas">
            <div className="absolute top-4 right-4 z-10">
                <ThemeToggleButton />
            </div>
            {newPhone ? (
                <NewPhoneScreen
                    wait={newPhone}
                    onSignedIn={finishNewPhone}
                    onLeave={leaveNewPhone}
                />
            ) : (
                <UnifiedLogin
                    hasQrSession={hasQrSession}
                    sessionId={sessionId}
                    onWorkerLogin={login}
                    onManagementLogin={() => void finishManagementLogin()}
                    isSubmitting={isSubmitting}
                    notice={qrRefusal}
                    numberRefusal={numberRefusal}
                    onNumberEdit={clearNumberRefusal}
                    leaveNotice={leaveNotice}
                    homeNotice={homeNotice}
                />
            )}
        </div>
    );
}
