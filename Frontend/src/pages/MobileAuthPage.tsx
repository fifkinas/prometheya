import { useSearchParams, Navigate } from 'react-router-dom';
import { useWorkerAuth } from '@/features/auth/hooks/useWorkerAuth';
import { useAuthStore } from '@/store/useAuthStore';
import { AuthForms } from '@/features/auth/components/AuthForms';

// Ці компоненти теж згодом переїдуть у свої папки у features/
import { Dashboard } from '@/MobileAuth/components/Dashboard';
import { AdminDashboard } from '@/MobileAuth/components/AdminDashboard';
import { useStats } from '@/MobileAuth/hooks/useStats';
import { useMobilePrint } from '@/MobileAuth/hooks/useMobilePrint';

export default function MobileAuthPage() {
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');

    // 1. Логіка авторизації (хук відповідає лише за процеси)
    const { status, message, isSubmitting, login, register } = useWorkerAuth(sessionId);

    // 2. Глобальний стан (дістаємо дані користувача напряму зі стору!)
    const { workerCode, workerName, role } = useAuthStore();

    // Локальні хуки для інших фіч (поки залишаємо як є)
    const { stats, fetchStats } = useStats(workerCode || '');
    const printLogic = useMobilePrint(workerCode || '', fetchStats);

    if (status === 'checking') {
        return (
            <div className="flex flex-col items-center justify-center min-h-screen bg-[#09090b]">
                <div className="text-6xl animate-spin mb-4">⏳</div>
                <div className="text-[#a1a1aa] text-xl font-bold uppercase tracking-widest">Завантаження...</div>
            </div>
        );
    }

    if (status === 'error') {
        return (
            <div className="flex items-center justify-center min-h-screen bg-[#09090b] p-5">
                <div className="bg-[#18181b] p-8 rounded-2xl border border-[#ef4444] text-center w-full max-w-md">
                    <div className="text-5xl mb-4">❌</div>
                    <h2 className="text-[#ef4444] text-2xl font-black uppercase mb-2">Помилка</h2>
                    <div className="text-[#a1a1aa] text-lg">{message}</div>
                </div>
            </div>
        );
    }

    if (status === 'success') {
        // ТЕЛЕПОРТАЦІЯ ДИРЕКТОРА ТА HR
        if (role === 'super_admin') return <Navigate to="/director" replace />;
        if (role === 'hr') return <Navigate to="/hr-dashboard" replace />;

        return (
            <div className="flex flex-col gap-4 items-center min-h-screen bg-[#09090b] p-6 pb-24 animate-fade-in">
                {/* ... (Тут залишається код відображення PrintModal, Dashboard та AdminDashboard) ... */}
                {role === 'sub_admin' ? (
                    <AdminDashboard
                        workerName={workerName!}
                        workerNumber={workerCode!}
                        role={role}
                        onPrintClick={(targetCode) => {
                            printLogic.setTargetWorkerCode(targetCode || null);
                            printLogic.setIsPrintModalOpen(true);
                        }}
                    />
                ) : (
                    <Dashboard
                        workerName={workerName!}
                        workerNumber={workerCode!}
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
        <div className="flex flex-col items-center justify-center min-h-screen w-full bg-[#09090b] p-6">
            <AuthForms isSubmitting={isSubmitting} onLogin={login} onRegister={register} />
        </div>
    );
}