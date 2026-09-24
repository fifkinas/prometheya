import { useTabletCore } from '@/TabletApp/useTabletCore';

import KioskUnlockScreen from '@/TabletApp/screens/KioskUnlockScreen';
import QrScreen from '@/TabletApp/screens/QrScreen';
import RoleSelectScreen from '@/TabletApp/screens/RoleSelectScreen';
import PrintOptionsScreen from '@/TabletApp/screens/PrintOptionsScreen';
import PrintStatusScreen from '@/TabletApp/screens/PrintStatusScreen';

/**
 * The wall kiosk.
 *
 * Rebuilt for Phase 5 onto semantic tokens: TabletApp.scss is gone, and with
 * it a global `body,html,#root { background-color: … !important }` that
 * followed the user onto every other screen in the SPA and pinned it dark.
 *
 * One screen component per state; sizing lives in screens/kioskStyles.ts.
 *
 * By owner decision (D-1/D-2, docs/audit-2026-08.md) the kiosk carries ONLY
 * the worker QR flow. Battery labels are printed from PrintPanel inside the
 * foreman and director panels, and foremen sign in via /foreman-dashboard —
 * the tablet-side foreman login and its battery corner button are gone.
 */
export default function TabletApp() {
    const { state, actions } = useTabletCore();

    return (
        <div className="flex min-h-screen w-full select-none flex-col items-center justify-center bg-canvas p-5">
            {state.currentStep === 'KIOSK_LOCKED' && (
                <KioskUnlockScreen onUnlock={actions.unlockKiosk} />
            )}

            {state.currentStep === 'QR_SCAN' && (
                <QrScreen isConnected={state.isConnected} wsSessionId={state.wsSessionId} />
            )}

            {state.currentStep === 'ROLE_SELECT' && (
                <RoleSelectScreen
                    workerFullName={state.workerFullName}
                    suggestedRole={state.suggestedRole}
                    actions={actions}
                />
            )}

            {state.currentStep === 'AMOUNT_INPUT' && (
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
