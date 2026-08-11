import { useTabletCore } from '@/TabletApp/useTabletCore';

import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';
import QrScreen from '@/TabletApp/screens/QrScreen';
import BatteryPrintScreen from '@/TabletApp/screens/BatteryPrintScreen';
import RoleSelectScreen from '@/TabletApp/screens/RoleSelectScreen';
import PrintOptionsScreen from '@/TabletApp/screens/PrintOptionsScreen';
import PrintStatusScreen from '@/TabletApp/screens/PrintStatusScreen';
import { NAV_BUTTON } from '@/TabletApp/screens/kioskStyles';

/**
 * The wall kiosk.
 *
 * Rebuilt for Phase 5 onto semantic tokens: TabletApp.scss is gone, and with
 * it a global `body,html,#root { background-color: … !important }` that
 * followed the user onto every other screen in the SPA and pinned it dark.
 *
 * One screen component per state; sizing lives in screens/kioskStyles.ts.
 */
export default function TabletApp() {
    const { state, actions } = useTabletCore();

    return (
        <div className="flex min-h-screen w-full select-none flex-col items-center justify-center bg-canvas p-5">
            {/* Corner navigation. The foreman-panel button is gone by owner
                request: the kiosk main screen shows the QR code; foremen use
                /foreman-dashboard. ForemanLogin below stays reachable through
                the battery-print 401 recovery path only. */}
            {state.viewMode === 'main' && state.currentStep === 'QR_SCAN' && state.isConnected && (
                <button
                    className={`${NAV_BUTTON} right-6 border-accent bg-accent text-on-accent hover:bg-accent-hover hover:text-on-accent`}
                    onClick={() => actions.setViewMode('battery')}
                >
                    Батареї →
                </button>
            )}

            {state.viewMode === 'battery' && state.currentStep === 'QR_SCAN' && (
                <button
                    className={`${NAV_BUTTON} right-6`}
                    onClick={() => actions.setViewMode('main')}
                >
                    ← До QR-коду
                </button>
            )}

            {state.viewMode === 'main' && state.currentStep === 'QR_SCAN' && (
                <QrScreen isConnected={state.isConnected} wsSessionId={state.wsSessionId} />
            )}

            {state.viewMode === 'foreman_login' && (
                <ForemanLogin
                    onLogin={(code) => {
                        actions.setForemanCode(code);
                        actions.setViewMode('foreman_dashboard');
                    }}
                    onBack={() => {
                        actions.setViewMode('main');
                        actions.setForemanCode('');
                    }}
                />
            )}

            {state.viewMode === 'foreman_dashboard' && (
                <ForemanDashboard
                    foremanCode={state.foremanCode}
                    onLogout={() => {
                        actions.setViewMode('main');
                        actions.setForemanCode('');
                    }}
                />
            )}

            {state.viewMode === 'battery' && state.currentStep === 'QR_SCAN' && (
                <BatteryPrintScreen state={state} actions={actions} />
            )}

            {state.viewMode === 'main' && state.currentStep === 'ROLE_SELECT' && (
                <RoleSelectScreen workerFullName={state.workerFullName} actions={actions} />
            )}

            {state.viewMode === 'main' && state.currentStep === 'AMOUNT_INPUT' && (
                <PrintOptionsScreen state={state} actions={actions} />
            )}

            {state.currentStep === 'PRINTING' && (
                <PrintStatusScreen step="PRINTING" statusMessage={state.statusMessage} />
            )}

            {state.currentStep === 'RESULT' && (
                <PrintStatusScreen step="RESULT" statusMessage={state.statusMessage} />
            )}
        </div>
    );
}
