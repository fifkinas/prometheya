import { useState } from 'react';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import { useProtectedRoute } from '@/features/auth/hooks/useProtectedRoute';
import HRTab from '@/TabletApp/components/director/HRTab';
import { Button, FullScreenLoader } from '@/components/ui';
import { todayLocalISO } from '@/lib/date';

export default function HRDashboardDirect() {
    // 1. All the protection in one line: pass the roles allowed in here.
    const { isLoading: isAuthChecking, workerCode } = useProtectedRoute(['hr', 'super_admin']);

    // 2. Take the new sign-out function from the store
    const { clearAuth } = useAuthStore();

    const [attDate] = useState<string>(todayLocalISO());
    const {
        data: dashboardData,
        isLoading: isDataLoading,
        isError,
    } = useDirectorData(workerCode, attDate);

    // While authorisation is being checked or data is loading, show the loader
    if (isAuthChecking || (isDataLoading && !dashboardData)) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    return (
        <div className="min-h-screen w-full overflow-x-hidden bg-canvas px-3 py-3 text-ink md:px-8 md:py-5">
            <header className="mb-4 flex flex-col gap-4 border-b border-line pb-4 md:mb-6 md:flex-row md:items-center md:justify-between">
                <h1 className="m-0 text-center text-2xl font-black uppercase tracking-tight text-success md:text-left">
                    HR-ПАНЕЛЬ
                </h1>
                <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" size="sm" onClick={() => clearAuth()}>
                        🚪 Вийти
                    </Button>
                </div>
            </header>

            {isError && (
                <div className="text-danger text-center mb-5 font-bold">
                    ⚠️ Втрачено зв'язок із сервером.
                </div>
            )}

            {dashboardData && <HRTab data={dashboardData} />}
        </div>
    );
}
