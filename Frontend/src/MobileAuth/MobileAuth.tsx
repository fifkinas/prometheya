import { useSearchParams, useNavigate } from 'react-router-dom';
import './MobileAuth.scss';

import { useWorkerAuth } from '@/MobileAuth/hooks/useWorkerAuth';
import { useStats } from '@/MobileAuth/hooks/useStats';
import { useMobilePrint } from '@/MobileAuth/hooks/useMobilePrint';

import { AuthForms } from '@/MobileAuth/components/AuthForms';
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

    if (status === 'checking') {
        return (
            <div className="full-screen-loader">
                <div className="loader-spinner">⏳</div>
                <div className="loader-text">Завантаження...</div>
            </div>
        );
    }

    if (status === 'error') {
        return (
            <div className="error-screen">
                <div className="error-card-alert">
                    <div className="error-icon">❌</div>
                    <h2 className="error-title">Помилка</h2>
                    <div className="error-description">{message}</div>
                </div>
            </div>
        );
    }

    if (status === 'success') {
        return (
            <div className="mobile-container dashboard-view flex-col-gap-15">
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

                {(role === 'super_admin' || role === 'sub_admin') && (
                    <button
                        className="btn-open-foreman fade-in-up"
                        onClick={() => navigate('/foreman-dashboard')}
                    >
                        <span style={{ fontSize: '1.5rem' }}>📋</span> ВІДКРИТИ ПАНЕЛЬ БРИГАДИРА
                    </button>
                )}

                {role === 'super_admin' || role === 'sub_admin' ? (
                    <AdminDashboard
                        workerName={workerName}
                        workerNumber={workerNumber}
                        role={role}
                        onPrintClick={(targetCode) => {
                            printLogic.setTargetWorkerCode(targetCode || null);
                            printLogic.setIsPrintModalOpen(true);
                        }}
                    />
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
        <div className="mobile-container">
            <AuthForms
                isSubmitting={isSubmitting}
                onLogin={login}
                onRegister={register}
            />
        </div>
    );
}