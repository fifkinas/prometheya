import { useState } from 'react';
import { useSearchParams, useNavigate, Navigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ClipboardCheck, KeyRound, Printer, QrCode } from 'lucide-react';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { useStats } from '@/MobileAuth/hooks/useStats';
import { useMobilePrint } from '@/MobileAuth/hooks/useMobilePrint';
import { AuthForms } from '@/features/auth/components/AuthForms.tsx';
import { Dashboard } from '@/MobileAuth/components/Dashboard';
import { AdminDashboard } from '@/MobileAuth/components/AdminDashboard';
import { PrintModal } from '@/MobileAuth/components/PrintModal';
import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import { foremanApi } from '@/api/foreman.api';
import { authKeys, foremanKeys } from '@/api/queryKeys';
import TraineePrintForm from '@/features/staff/TraineePrintForm';
import { useAuthStore } from '@/store/useAuthStore';
import {
    Button,
    EmptyState,
    FullScreenLoader,
    Modal,
    ThemeToggleButton,
    useToast,
} from '@/components/ui';

export default function MobileAuth() {
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');
    const navigate = useNavigate();
    const toast = useToast();
    const queryClient = useQueryClient();
    const setAuthData = useAuthStore((state) => state.setAuthData);

    // The password + Telegram flow for management and seniors — reachable from
    // the root page at all times (owner requirement: «керівництво» signs in
    // from anywhere without a QR code; workers keep the QR-only path).
    const [managementLogin, setManagementLogin] = useState(false);

    // «Етикетки для стажерів» from the phone. The right comes from the session,
    // not from the role in the store: the director hands this one out from
    // «Системні ролі» now, so a list of roles on the client would be a copy of
    // a rule that changes without a deploy. check-session answers only for
    // people who sign in with a password, which is precisely the group that
    // could hold it — an ordinary worker gets nothing and sees no button.
    const [traineePrintOpen, setTraineePrintOpen] = useState(false);

    const {
        status,
        message,
        canRetry,
        retryCheck,
        workerNumber,
        workerName,
        role,
        hasQrSession,
        isSubmitting,
        login,
    } = useWorkerAuth(sessionId, {
        // Promoted while signed out: the phone number they typed belongs to a
        // management account now, and the QR door is shut to it. Opening the
        // password form for them is the difference between an explanation
        // nobody can act on and one extra field.
        onManagementAccount: () => {
            toast.error('Ваш обліковий запис тепер керівний — увійдіть за паролем.', 6000);
            setManagementLogin(true);
        },
    });
    const { stats, fetchStats } = useStats(workerNumber);
    const printLogic = useMobilePrint(() => {
        void fetchStats();
    });

    const { data: session } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
        enabled: status === 'success',
    });
    const canPrintForTrainees =
        session?.status === 'success' &&
        (session.permissions ?? []).includes('print_trainee_labels');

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
                    workerName: session.full_name ?? session.worker_id,
                    role: session.role ?? null,
                    hasTg: true,
                });
                setManagementLogin(false);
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
                    Якщо не допомогло — перевірте Wi-Fi і покличте бригадира.
                </p>
            </div>
        );
    }

    if (status === 'success') {
        // The director works in the control panel like the super_admin; the
        // shift supervisor gets the sub_admin view below. Before these branches
        // existed, both roles fell through to the plain worker dashboard.
        if (role === 'super_admin' || role === 'director') {
            return <Navigate to="/control-panel" replace />;
        }
        if (role === 'hr') return <Navigate to="/hr-dashboard" replace />;

        return (
            <div className="min-h-screen w-full bg-canvas">
                <Modal
                    isOpen={traineePrintOpen}
                    onClose={() => setTraineePrintOpen(false)}
                    title="Етикетки для стажерів"
                    description="Для того, хто ще не оформлений — номер вписують від руки."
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
                        onPrint={printLogic.executePrint}
                        onClose={printLogic.resetAndClose}
                    />
                )}

                {canPrintForTrainees && (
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

                {role === 'sub_admin' || role === 'shift_supervisor' ? (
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
                            onPrintClick={(tc) => {
                                printLogic.setTargetWorkerCode(tc || null);
                                printLogic.setIsPrintModalOpen(true);
                            }}
                        />
                    </div>
                ) : (
                    <Dashboard
                        workerName={workerName}
                        workerNumber={workerNumber}
                        stats={stats}
                        onPrintClick={() => {
                            printLogic.setTargetWorkerCode(null);
                            printLogic.setIsPrintModalOpen(true);
                        }}
                    />
                )}
            </div>
        );
    }

    if (managementLogin) {
        return (
            <ForemanLogin
                title="Вхід для керівництва"
                onLogin={() => void finishManagementLogin()}
                onBack={() => setManagementLogin(false)}
            />
        );
    }

    // No QR session, no form. Every submit without one is refused for the
    // same reason, and that is how a worker whose session had expired went
    // round in circles: the phone's home-screen icon opens `/` with no
    // `?session=` at all, so there was never a code to send with the form
    // (owner report, 19.08.2026). The instruction is the honest screen here.
    if (!hasQrSession) {
        return (
            <div className="flex min-h-screen w-full flex-col bg-canvas p-6">
                <div className="flex justify-end">
                    <ThemeToggleButton />
                </div>
                <div className="m-auto flex w-full max-w-[380px] flex-col items-center gap-6">
                    <EmptyState
                        icon={<QrCode size={40} aria-hidden="true" />}
                        title="Потрібен QR-код"
                        description="Підійдіть до планшета в цеху й наведіть камеру на QR-код — після цього ви увійдете в систему."
                    />
                    <Button onClick={() => window.location.reload()}>Оновити</Button>
                    <p className="max-w-[320px] text-center text-sm text-ink-subtle">
                        Код на планшеті оновлюється сам — скануйте той, що зараз на екрані.
                    </p>
                    <Button
                        variant="ghost"
                        onClick={() => setManagementLogin(true)}
                        className="text-sm"
                    >
                        <KeyRound size={16} aria-hidden="true" />
                        Вхід для керівництва
                    </Button>
                </div>
            </div>
        );
    }

    return (
        <div className="flex min-h-screen w-full flex-col bg-canvas p-6">
            <div className="flex justify-end">
                <ThemeToggleButton />
            </div>
            <div className="m-auto w-full max-w-[380px]">
                <AuthForms isSubmitting={isSubmitting} onLogin={login} />
                <div className="mt-8 flex justify-center">
                    <Button
                        variant="ghost"
                        onClick={() => setManagementLogin(true)}
                        className="text-sm"
                    >
                        <KeyRound size={16} aria-hidden="true" />
                        Вхід для керівництва
                    </Button>
                </div>
            </div>
        </div>
    );
}
