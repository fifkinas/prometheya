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
 *
 * Since «СК-17» (29.10.2026) the kiosk is exactly one screen: the root is the
 * dynamic viewport's height and clips, every screen is sized on the station
 * scale to fit inside it, and the page neither scrolls nor zooms
 * (`applyKioskViewport`, called by `useTabletCore`, sets the viewport lock and
 * the `html.kiosk` class; `touch-none` here keeps a swipe from dragging it).
 */
export default function TabletApp() {
    const { state, actions } = useTabletCore();

    return (
        <div
            data-testid="kiosk-root"
            className="flex h-dvh w-full select-none flex-col items-center justify-center overflow-hidden overscroll-none touch-none bg-canvas px-[3vmin] py-[2vmin]"
        >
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
