import { useSearchParams, useNavigate, Navigate } from 'react-router-dom';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth.ts';
import { useStats } from '@/MobileAuth/hooks/useStats';
import { useMobilePrint } from '@/MobileAuth/hooks/useMobilePrint';
import { AuthForms } from '@/features/auth/components/AuthForms.tsx';
import { Dashboard } from '@/MobileAuth/components/Dashboard';
import { AdminDashboard } from '@/MobileAuth/components/AdminDashboard';
import { PrintModal } from '@/MobileAuth/components/PrintModal';

export default function MobileAuth() {
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');
    const navigate = useNavigate();

    const { status, message, workerNumber, workerName, role, isSubmitting, login, register } = useWorkerAuth(sessionId);
    const { stats, fetchStats } = useStats(workerNumber);
    const printLogic = useMobilePrint(workerNumber, fetchStats);

    if (status === 'checking') return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;
    if (status === 'error') return <div className="error-screen"><div className="error-card-alert"><div className="error-icon">❌</div><h2 className="error-title">Помилка</h2><div className="error-description">{message}</div></div></div>;

    if (status === 'success') {
        if (role === 'super_admin') return <Navigate to="/director" replace />;
        if (role === 'hr') return <Navigate to="/hr-dashboard" replace />;

        return (
            <div className="mobile-container dashboard-view flex-col-gap-15">
                {printLogic.isPrintModalOpen && <PrintModal printStep={printLogic.printStep} setPrintStep={printLogic.setPrintStep} setPrintRole={printLogic.setPrintRole} printAmount={printLogic.printAmount} setPrintAmount={printLogic.setPrintAmount} printStartFrom={printLogic.printStartFrom} setPrintStartFrom={printLogic.setPrintStartFrom} printResultMsg={printLogic.printResultMsg} onPrint={printLogic.executePrint} onClose={printLogic.resetAndClose} />}
                {role === 'sub_admin' && <button className="btn-open-foreman fade-in-up" onClick={() => navigate('/foreman-dashboard')}><span className="text-2xl">📋</span> ВІДКРИТИ ПАНЕЛЬ БРИГАДИРА</button>}
                {role === 'sub_admin' ? (
                    <AdminDashboard workerName={workerName} workerNumber={workerNumber} role={role} onPrintClick={(tc) => { printLogic.setTargetWorkerCode(tc || null); printLogic.setIsPrintModalOpen(true); }} />
                ) : (
                    <Dashboard workerName={workerName} workerNumber={workerNumber} stats={stats} onPrintClick={() => { printLogic.setTargetWorkerCode(null); printLogic.setIsPrintModalOpen(true); }} />
                )}
            </div>
        );
    }

    // 🔥 ФІКС ЦЕНТРУВАННЯ
    return (
        <div className="flex flex-col min-h-screen w-full bg-[#09090b] p-6">
            <div className="w-full max-w-[380px] m-auto">
                <AuthForms isSubmitting={isSubmitting} onLogin={login} onRegister={register} />
            </div>
        </div>
    );
}