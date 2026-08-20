import { useState } from 'react';
import { AlertTriangle, CalendarDays } from 'lucide-react';
import { useLogout } from '@/features/auth/hooks/useLogout';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import HRTab from '@/features/control-panel/sections/HRTab';
import { FullScreenLoader } from '@/components/ui';
import AppShell from '@/components/layout/AppShell';
import type { NavItem } from '@/components/layout/types';
import { todayLocalISO } from '@/lib/date';
import { systemRoleLabel } from '@/lib/roles';

// A single-screen shell: one section, so the sidebar shows where the user is
// rather than offering navigation. Logout lives in the sidebar footer.
const NAV: NavItem[] = [{ id: 'hr', label: 'HR-календар', icon: CalendarDays }];

export default function HRDashboardDirect() {
    // Gate on the permission the screen actually needs, not a role list —
    // the backend's session answer decides who gets in.
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId: workerCode,
        role,
        permissions,
    } = useManagementSession('view_all_logs');

    const logout = useLogout();

    // Was read-only, so this screen was permanently nailed to today. The
    // calendar owns the control now; the state stays here because the
    // dashboard query is keyed on it.
    const [attDate, setAttDate] = useState<string>(todayLocalISO());
    const {
        data: dashboardData,
        isLoading: isDataLoading,
        isError,
    } = useDirectorData(workerCode ?? null, attDate);

    // While authorisation is being checked or data is loading, show the loader
    if (isAuthChecking || !isReady || (isDataLoading && !dashboardData)) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    const userName =
        dashboardData?.workers.find((w) => w.unique_code === workerCode)?.full_name ?? '';

    return (
        <AppShell
            nav={NAV}
            active="hr"
            onSelect={() => undefined}
            title="HR-календар"
            userName={userName}
            roleLabel={systemRoleLabel(role)}
            onLogout={() => void logout()}
            permissions={permissions}
        >
            {isError && (
                <div className="text-danger mb-5 flex items-center justify-center gap-2 font-semibold">
                    <AlertTriangle size={16} aria-hidden="true" />
                    Втрачено зв'язок із сервером.
                </div>
            )}

            {/* No «Показати чернетки» here: this screen is a fixed HR view with
                no controls of its own, so it reads submitted statements only —
                the same thing the backend returns by default. */}
            {dashboardData && (
                <HRTab
                    data={dashboardData}
                    showDrafts={false}
                    attDate={attDate}
                    setAttDate={setAttDate}
                    canDownload={permissions.includes('download_excel')}
                />
            )}
        </AppShell>
    );
}
