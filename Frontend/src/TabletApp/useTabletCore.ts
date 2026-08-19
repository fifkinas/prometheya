import { useState, useEffect, useRef, useCallback } from 'react';
import { authApi } from '@/api/authService';
import { usePersistentState } from '@/hooks/usePersistentState';
import type { AppStep, Role } from '../types';
import { applyKioskViewport, requestZoomReset } from './kioskViewport';
import { useKioskSocket } from './useKioskSocket';
import { useOfflineShiftSync } from './useOfflineShiftSync';

// GAMIFICATION: vibration for haptic feedback on the tablet
export const vibrate = (pattern: number | number[] = 50) => {
    if (typeof navigator !== 'undefined' && navigator.vibrate) {
        navigator.vibrate(pattern);
    }
};

export function useTabletCore() {
    // The kiosk carries only the worker QR flow (owner decision D-1/D-2):
    // the battery screen and the tablet-side foreman login are gone, so the
    // step machine below is the whole state. The old 'tablet_viewMode' key
    // may linger in a tablet's localStorage; nothing reads it any more.
    //
    // PRINTING and RESULT belong to a print job that did not survive the reload.
    // Restoring them left the wall tablet frozen on a progress screen that would
    // never finish, and the only way out was rebooting it.
    //
    // KIOSK_LOCKED is dropped too, for a related reason: only the server knows
    // whether this device still holds a kiosk cookie, and it says so on the
    // next connection. Bringing the lock back from localStorage would park an
    // already-unlocked tablet on the password screen with nothing able to move
    // it off.
    const [currentStep, setCurrentStep] = usePersistentState<AppStep>(
        'tablet_currentStep',
        'QR_SCAN',
        (saved) =>
            saved === 'PRINTING' || saved === 'RESULT' || saved === 'KIOSK_LOCKED'
                ? 'QR_SCAN'
                : saved,
    );

    // Worker state (printing for people)
    const [workerId, setWorkerId] = usePersistentState<string>('tablet_workerId', '');
    const [workerFullName, setWorkerFullName] = usePersistentState<string>(
        'tablet_workerFullName',
        '',
    );
    // The print grant issued by the server together with the screen unlock. Stored
    // next to workerId so that reloading the page midway through choosing a quantity
    // does not throw the worker back to the QR code.
    const [printToken, setPrintToken] = usePersistentState<string>('tablet_printToken', '');
    const [role, setRole] = usePersistentState<Role>('tablet_role', null);
    const [amount, setAmount] = usePersistentState<string>('tablet_amount', '1');
    const [startFrom, setStartFrom] = usePersistentState<string>('tablet_startFrom', '1');

    // System state (not persisted to localStorage)
    const [statusMessage, setStatusMessage] = useState<string>('');
    const [todayPrints, setTodayPrints] = useState<Record<string, number>>({}); // TODAY'S STATISTICS

    const inactivityTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const resetToStart = useCallback(() => {
        setCurrentStep('QR_SCAN');
        setWorkerId('');
        setPrintToken('');
        setRole(null);
        setAmount('1');
        setStartFrom('1');
        setTodayPrints({}); // Clear the statistics on reset
        setStatusMessage('');
        // The next worker starts at 1x. This is what replaced the zoom lock:
        // whoever zoomed in is not forced to undo it, and the kiosk tidies up
        // when it hands the screen over.
        requestZoomReset();
        // Every dependency here is a useState setter, so listing them costs
        // nothing: their identity is stable and resetToStart keeps the identity
        // the WebSocket effect below depends on.
    }, [setCurrentStep, setWorkerId, setPrintToken, setRole, setAmount, setStartFrom]);

    // Viewport and PWA meta tags for the kiosk. Zoom is deliberately NOT locked
    // any more -- see kioskViewport.ts for why the lock was the wrong trade.
    useEffect(applyKioskViewport, []);

    useOfflineShiftSync();

    const { isConnected, wsSessionId, send, reconnect } = useKioskSocket(currentStep, {
        onAuthSuccess: (data) => {
            vibrate([100, 50, 100]);
            setWorkerId(data.worker_id);
            setWorkerFullName(data.worker_full_name);
            setPrintToken(data.print_token || '');
            setTodayPrints(data.today_prints || {}); // Store the statistics from the backend
            setCurrentStep('ROLE_SELECT');
        },
        onPrintProcessing: () => {
            setCurrentStep('PRINTING');
            setStatusMessage('Друк…');
        },
        onPrintSuccess: () => {
            vibrate([200]);
            setCurrentStep('RESULT');
            setStatusMessage('Готово!');
        },
        onPrintError: (message) => {
            vibrate([50, 100, 50, 100, 50]);
            setCurrentStep('RESULT');
            setStatusMessage(`Помилка: ${message}`);
        },
        onKioskLocked: () => {
            setCurrentStep('KIOSK_LOCKED');
        },
        resetToStart,
    });

    // Inactivity timer.
    //
    // KIOSK_LOCKED joins the exempt steps: the timer's job is to clear a
    // worker's name off the screen, and a locked kiosk shows nobody's. Left
    // in, it would fire resetToStart every five minutes, which asks for a QR,
    // gets refused, and lands right back on the password screen forever.
    const resetInactivityTimer = useCallback(() => {
        if (inactivityTimerRef.current) clearTimeout(inactivityTimerRef.current);

        if (
            currentStep !== 'QR_SCAN' &&
            currentStep !== 'PRINTING' &&
            currentStep !== 'RESULT' &&
            currentStep !== 'KIOSK_LOCKED'
        ) {
            inactivityTimerRef.current = setTimeout(resetToStart, 5 * 60 * 1000);
        }
    }, [currentStep, resetToStart]);

    useEffect(() => {
        document.addEventListener('click', resetInactivityTimer);
        resetInactivityTimer();
        return () => document.removeEventListener('click', resetInactivityTimer);
    }, [resetInactivityTimer]);

    /**
     * Hand the password to the server and, if it takes it, become a kiosk.
     *
     * Rejects on a wrong password — the unlock screen shows what came back.
     * The reconnect is not optional: the server reads the kiosk cookie once,
     * from the handshake, so the socket that is open right now still holds
     * the answer it got before the cookie existed.
     */
    const unlockKiosk = useCallback(
        async (password: string) => {
            await authApi.unlockKiosk(password);
            vibrate([100, 50, 100]);
            setCurrentStep('QR_SCAN');
            reconnect();
        },
        [reconnect, setCurrentStep],
    );

    // Actions
    const handlePrint = () => {
        vibrate(50);
        if (!workerId || !role) return;
        // send() is a no-op when the socket is not open — the pre-split code
        // returned early on the same condition.
        send({
            action: 'print',
            worker_id: workerId,
            role: role,
            amount: parseInt(amount, 10) || 1,
            start_from: parseInt(startFrom, 10) || 1,
            print_token: printToken,
        });
    };

    const handleNumberInput = (value: string, setter: (val: string) => void) => {
        const onlyDigits = value.replace(/\D/g, '');
        if (onlyDigits === '') setter('');
        else setter(parseInt(onlyDigits, 10) > 1000 ? '1000' : String(parseInt(onlyDigits, 10)));
    };

    return {
        state: {
            isConnected,
            wsSessionId,
            currentStep,
            statusMessage,
            workerFullName,
            role,
            amount,
            startFrom,
        },
        actions: {
            setCurrentStep: (step: AppStep) => {
                vibrate(30);
                setCurrentStep(step);
            },

            // SMART PRINTING: sets the role and works out the next number automatically
            setRole: (r: Role) => {
                vibrate(30);
                setRole(r);
                if (r) {
                    const printed = todayPrints[r] || 0;
                    setStartFrom(String(printed + 1));
                }
            },

            setAmount,
            setStartFrom,
            handlePrint,
            handleNumberInput,
            resetToStart,
            unlockKiosk,
        },
    };
}
