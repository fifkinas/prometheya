import { useSearchParams, useNavigate, Navigate } from 'react-router-dom';
import { AlertTriangle, ClipboardCheck } from 'lucide-react';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { useStats } from '@/MobileAuth/hooks/useStats';
import { useMobilePrint } from '@/MobileAuth/hooks/useMobilePrint';
import { AuthForms } from '@/features/auth/components/AuthForms.tsx';
import { Dashboard } from '@/MobileAuth/components/Dashboard';
import { AdminDashboard } from '@/MobileAuth/components/AdminDashboard';
import { PrintModal } from '@/MobileAuth/components/PrintModal';
import { Button, EmptyState, FullScreenLoader, ThemeToggleButton } from '@/components/ui';

export default function MobileAuth() {
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');
    const navigate = useNavigate();

    const { status, message, workerNumber, workerName, role, isSubmitting, login, register } =
        useWorkerAuth(sessionId);
    const { stats, fetchStats } = useStats(workerNumber);
    const printLogic = useMobilePrint(() => {
        void fetchStats();
    });

    if (status === 'checking') return <FullScreenLoader label="Перевіряємо сесію" />;

    if (status === 'error') {
        // This used to draw an empty red card with no action at all:
        // the classes error-card-alert / error-icon / error-title existed
        // in no stylesheet, and the only way out of that state was clearing
        // the cookie by hand in the browser.
        return (
            <div className="flex min-h-screen w-full flex-col items-center justify-center gap-6 bg-canvas p-6">
                <EmptyState
                    icon={<AlertTriangle size={40} aria-hidden="true" />}
                    title="Не вдалося увійти"
                    description={message || 'QR-код застарів або зв’язок із сервером обірвано.'}
                />
                <Button onClick={() => window.location.assign('/')}>Спробувати ще раз</Button>
                <p className="max-w-[320px] text-center text-sm text-ink-subtle">
                    Якщо не допомогло — відскануйте свіжий QR-код на планшеті.
                </p>
            </div>
        );
    }

    if (status === 'success') {
        if (role === 'super_admin') return <Navigate to="/control-panel" replace />;
        if (role === 'hr') return <Navigate to="/hr-dashboard" replace />;

        return (
            <div className="min-h-screen w-full bg-canvas">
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

                {role === 'sub_admin' ? (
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

    return (
        <div className="flex min-h-screen w-full flex-col bg-canvas p-6">
            <div className="flex justify-end">
                <ThemeToggleButton />
            </div>
            <div className="m-auto w-full max-w-[380px]">
                <AuthForms isSubmitting={isSubmitting} onLogin={login} onRegister={register} />
            </div>
        </div>
    );
}
