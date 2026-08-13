import { useState } from 'react';
import { AlertTriangle, LogOut } from 'lucide-react';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import HRTab from '@/features/control-panel/sections/HRTab';
import { Button, FullScreenLoader } from '@/components/ui';
import { todayLocalISO } from '@/lib/date';

export default function HRDashboardDirect() {
    // Gate on the permission the screen actually needs, not a role list —
    // the backend's session answer decides who gets in.
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId: workerCode,
    } = useManagementSession('view_all_logs');

    // 2. Take the new sign-out function from the store
    const { clearAuth } = useAuthStore();

    const [attDate] = useState<string>(todayLocalISO());
    const {
        data: dashboardData,
        isLoading: isDataLoading,
        isError,
    } = useDirectorData(workerCode ?? null, attDate);

    // While authorisation is being checked or data is loading, show the loader
    if (isAuthChecking || !isReady || (isDataLoading && !dashboardData)) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    return (
        <div className="min-h-screen w-full overflow-x-hidden bg-canvas px-3 py-3 text-ink md:px-8 md:py-5">
            <header className="mb-4 flex flex-col gap-4 border-b border-line pb-4 md:mb-6 md:flex-row md:items-center md:justify-between">
                <h1 className="m-0 text-center text-2xl font-semibold tracking-tight text-success md:text-left">
                    HR-панель
                </h1>
                <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" size="sm" onClick={() => clearAuth()}>
                        <LogOut size={16} aria-hidden="true" />
                        Вийти
                    </Button>
                </div>
            </header>

            {isError && (
                <div className="text-danger mb-5 flex items-center justify-center gap-2 font-semibold">
                    <AlertTriangle size={16} aria-hidden="true" />
                    Втрачено зв'язок із сервером.
                </div>
            )}

            {dashboardData && <HRTab data={dashboardData} />}
        </div>
    );
}
