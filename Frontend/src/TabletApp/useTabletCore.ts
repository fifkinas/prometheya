import { useState, useEffect, useRef, useCallback } from 'react';
import * as Sentry from '@sentry/react';
import { usePersistentState } from '@/hooks/usePersistentState';
import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { log } from '@/lib/log';
import { staffApi } from '@/api/staff.api';
import type { ServerMessage, AppStep, Role, SyncShiftPayload } from '../types';
import { get, set } from 'idb-keyval';
import { applyKioskViewport, requestZoomReset } from './kioskViewport';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;

export type ViewMode = 'main' | 'battery' | 'foreman_login' | 'foreman_dashboard';

// Refresh the QR noticeably before it expires on the server
// (QR_SESSION_TTL = 120 s), leaving room for the network and reconnects.
const QR_REFRESH_MS = 90_000;

const currentMonth = () => String(new Date().getMonth() + 1).padStart(2, '0');
const currentYear = () => String(new Date().getFullYear());

// 🔥 GAMIFICATION: vibration for haptic feedback on the tablet
export const vibrate = (pattern: number | number[] = 50) => {
    if (typeof navigator !== 'undefined' && navigator.vibrate) {
        navigator.vibrate(pattern);
    }
};

export function useTabletCore() {
    // Basic screen state
    const [viewMode, setViewMode] = usePersistentState<ViewMode>('tablet_viewMode', 'main');
    // PRINTING and RESULT belong to a print job that did not survive the reload.
    // Restoring them left the wall tablet frozen on a progress screen that would
    // never finish, and the only way out was rebooting it.
    const [currentStep, setCurrentStep] = usePersistentState<AppStep>(
        'tablet_currentStep',
        'QR_SCAN',
        (saved) => (saved === 'PRINTING' || saved === 'RESULT' ? 'QR_SCAN' : saved),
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

    // Battery printing state
    const [batteryType, setBatteryType] = usePersistentState<'6s3p' | '3s9p'>(
        'tablet_batteryType',
        '6s3p',
    );
    // Default to the current month/year, including when localStorage holds the
    // empty string an older build wrote there.
    const [selectedMonth, setSelectedMonth] = usePersistentState<string>(
        'tablet_selectedMonth',
        currentMonth(),
        (saved) => saved || currentMonth(),
    );
    const [selectedYear, setSelectedYear] = usePersistentState<string>(
        'tablet_selectedYear',
        currentYear(),
        (saved) => saved || currentYear(),
    );
    const [batteryAmount, setBatteryAmount] = usePersistentState<string>(
        'tablet_batteryAmount',
        '1',
    );

    // Foreman state
    const [foremanCode, setForemanCode] = usePersistentState<string>('tablet_foremanCode', '');

    // System state (not persisted to localStorage)
    const [isConnected, setIsConnected] = useState<boolean>(false);
    const [wsSessionId, setWsSessionId] = useState<string>('loading');
    const [statusMessage, setStatusMessage] = useState<string>('');
    const [todayPrints, setTodayPrints] = useState<Record<string, number>>({}); // 🔥 TODAY'S STATISTICS

    // Refs for the timers and the socket
    const wsRef = useRef<WebSocket | null>(null);
    const inactivityTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const isUnmounted = useRef<boolean>(false);

    const resetToStart = useCallback(() => {
        setViewMode('main');
        setCurrentStep('QR_SCAN');
        setWorkerId('');
        setPrintToken('');
        setRole(null);
        setAmount('1');
        setStartFrom('1');
        setTodayPrints({}); // Clear the statistics on reset
        setStatusMessage('');
        setBatteryAmount('1');
        setForemanCode('');
        // The next worker starts at 1x. This is what replaced the zoom lock:
        // whoever zoomed in is not forced to undo it, and the kiosk tidies up
        // when it hands the screen over.
        requestZoomReset();
        // Every dependency here is a useState setter, so listing them costs
        // nothing: their identity is stable and resetToStart keeps the identity
        // the WebSocket effect below depends on.
    }, [
        setViewMode,
        setCurrentStep,
        setWorkerId,
        setPrintToken,
        setRole,
        setAmount,
        setStartFrom,
        setBatteryAmount,
        setForemanCode,
    ]);

    // Viewport and PWA meta tags for the kiosk. Zoom is deliberately NOT locked
    // any more -- see kioskViewport.ts for why the lock was the wrong trade.
    useEffect(applyKioskViewport, []);

    // Offline synchronisation
    useEffect(() => {
        // Mount, the 30 s interval and the `online` listener can all fire while
        // a sync is still running; two concurrent runs would double-submit the
        // same report and last-write-wins the queue rewrite. One in-flight
        // guard covers all three triggers.
        let syncing = false;

        const syncPendingShifts = async () => {
            if (syncing) return;
            syncing = true;
            try {
                const queue: SyncShiftPayload[] = (await get('pending_shifts')) || [];
                if (!Array.isArray(queue) || queue.length === 0) return;

                log.info(`[offline-sync] found ${queue.length} stored report(s), sending...`);
                const remainingQueue = [];

                for (const payload of queue) {
                    try {
                        await foremanApi.syncShift(payload);
                        log.info('[offline-sync] report delivered');
                    } catch (error) {
                        // Anything that fails goes back in the queue, including
                        // a 403 or a 409 that will fail again on every retry.
                        // A jammed queue is bad; silently discarding a whole
                        // shift of attendance and output — which is what feeds
                        // payroll — is worse. So the report is kept and the
                        // reason is reported instead of swallowed, which is
                        // what the bare `catch` used to do.
                        remainingQueue.push(payload);

                        const reason =
                            error instanceof ApiError
                                ? `${error.status}: ${error.message}`
                                : String(error);
                        log.warn('[offline-sync] report refused, kept in the queue:', reason);

                        if (error instanceof ApiError && error.status !== 401) {
                            Sentry.captureException(error, {
                                extra: { queueLength: queue.length },
                            });
                        }
                    }
                }

                await set('pending_shifts', remainingQueue);
            } catch (error) {
                log.error('[offline-sync] IndexedDB failure', error);
            } finally {
                syncing = false;
            }
        };

        const runSync = () => {
            void syncPendingShifts();
        };
        const intervalId = setInterval(runSync, 30000);
        window.addEventListener('online', runSync);
        runSync();

        return () => {
            clearInterval(intervalId);
            window.removeEventListener('online', runSync);
        };
    }, []);

    // Inactivity timer
    const resetInactivityTimer = useCallback(() => {
        if (inactivityTimerRef.current) clearTimeout(inactivityTimerRef.current);

        if (
            viewMode !== 'main' ||
            (currentStep !== 'QR_SCAN' && currentStep !== 'PRINTING' && currentStep !== 'RESULT')
        ) {
            inactivityTimerRef.current = setTimeout(resetToStart, 5 * 60 * 1000);
        }
    }, [currentStep, viewMode, resetToStart]);

    useEffect(() => {
        document.addEventListener('click', resetInactivityTimer);
        resetInactivityTimer();
        return () => document.removeEventListener('click', resetInactivityTimer);
    }, [resetInactivityTimer]);

    // WebSocket connection
    useEffect(() => {
        isUnmounted.current = false;

        const connectWebSocket = () => {
            if (isUnmounted.current) return;
            const ws = new WebSocket(WS_URL);
            wsRef.current = ws;

            ws.onopen = () => {
                setIsConnected(true);
                ws.send(JSON.stringify({ action: 'get_qr' }));
            };

            ws.onmessage = (event) => {
                const data = JSON.parse(event.data as string) as ServerMessage;
                switch (data.type) {
                    case 'ping':
                        ws.send(JSON.stringify({ action: 'pong' }));
                        break;
                    case 'new_qr':
                        setWsSessionId(data.session_id);
                        break;
                    case 'auth_success':
                        vibrate([100, 50, 100]);
                        setWorkerId(data.worker_id);
                        setWorkerFullName(data.worker_full_name);
                        setPrintToken(data.print_token || '');
                        setTodayPrints(data.today_prints || {}); // 🔥 Store the statistics from the backend
                        setCurrentStep('ROLE_SELECT');
                        break;
                    case 'print_processing':
                        setCurrentStep('PRINTING');
                        setStatusMessage('Друк...');
                        break;
                    case 'print_success':
                        vibrate([200]);
                        setCurrentStep('RESULT');
                        setStatusMessage('Готово!');
                        setTimeout(() => {
                            if (ws.readyState === WebSocket.OPEN)
                                ws.send(JSON.stringify({ action: 'get_qr' }));
                            resetToStart();
                        }, 5000);
                        break;
                    case 'print_error':
                        vibrate([50, 100, 50, 100, 50]);
                        setCurrentStep('RESULT');
                        setStatusMessage(`Помилка: ${data.message}`);
                        setTimeout(resetToStart, 5000);
                        break;
                }
            };

            ws.onclose = () => {
                setIsConnected(false);
                if (!isUnmounted.current) {
                    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
                    reconnectTimerRef.current = setTimeout(connectWebSocket, 3000);
                }
            };

            ws.onerror = () => ws.close();
        };

        connectWebSocket();

        return () => {
            isUnmounted.current = true;
            if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
            wsRef.current?.close();
        };
    }, [resetToStart, setCurrentStep, setPrintToken, setWorkerFullName, setWorkerId]);

    // Reissuing the QR code on a timer.
    // On the server the session is single-use and lives for QR_SESSION_TTL (120 s by
    // default), so the code on screen has to be refreshed EARLY. Otherwise the tablet
    // would display an already-invalid QR for hours, and a worker would be turned
    // away instead of signed in.
    useEffect(() => {
        if (currentStep !== 'QR_SCAN') return;

        const requestQr = () => {
            const ws = wsRef.current;
            if (ws?.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({ action: 'get_qr' }));
            }
        };

        requestQr();
        const intervalId = setInterval(requestQr, QR_REFRESH_MS);
        return () => clearInterval(intervalId);
    }, [currentStep, isConnected]);

    // Actions
    const handlePrint = () => {
        vibrate(50);
        if (wsRef.current?.readyState !== WebSocket.OPEN || !workerId || !role) return;
        wsRef.current.send(
            JSON.stringify({
                action: 'print',
                worker_id: workerId,
                role: role,
                amount: parseInt(amount, 10) || 1,
                start_from: parseInt(startFrom, 10) || 1,
                print_token: printToken,
            }),
        );
    };

    const handleBatteryPrint = async () => {
        vibrate(50);
        setCurrentStep('PRINTING');
        setStatusMessage('Відправка на принтер батарей...');
        try {
            // Battery printing requires a management session -- the cookie travels with
            // the request through the shared client. The route used to be open, and
            // anyone on the plant network could start a queue of a thousand labels.
            await staffApi.printBatteryLabels(
                batteryType,
                `${selectedMonth}.${selectedYear}`,
                parseInt(batteryAmount, 10) || 1,
            );
            setCurrentStep('RESULT');
            setStatusMessage('Готово!');
            setTimeout(resetToStart, 3000);
        } catch (error) {
            setCurrentStep('RESULT');

            if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
                // The commonest reason for a refusal is simply that nobody is signed in on
                // the tablet. Lead the person to the login rather than a bare "Error 401".
                setStatusMessage('Потрібен вхід бригадира');
                setTimeout(() => {
                    setCurrentStep('QR_SCAN');
                    setViewMode('foreman_login');
                }, 2500);
                return;
            }

            setStatusMessage(
                `Помилка: ${error instanceof Error ? error.message : 'Помилка сервера'}`,
            );
            setTimeout(() => {
                setCurrentStep('QR_SCAN');
                setViewMode('battery');
            }, 3000);
        }
    };

    const handleNumberInput = (value: string, setter: (val: string) => void) => {
        const onlyDigits = value.replace(/\D/g, '');
        if (onlyDigits === '') setter('');
        else setter(parseInt(onlyDigits, 10) > 1000 ? '1000' : String(parseInt(onlyDigits, 10)));
    };

    return {
        state: {
            viewMode,
            isConnected,
            wsSessionId,
            currentStep,
            statusMessage,
            workerFullName,
            role,
            amount,
            startFrom,
            batteryType,
            selectedMonth,
            selectedYear,
            batteryAmount,
            foremanCode,
        },
        actions: {
            setViewMode: (mode: ViewMode) => {
                vibrate(30);
                setViewMode(mode);
            },
            setCurrentStep: (step: AppStep) => {
                vibrate(30);
                setCurrentStep(step);
            },

            // 🔥 SMART PRINTING: sets the role and works out the next number automatically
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
            setBatteryType,
            setSelectedMonth,
            setSelectedYear,
            setBatteryAmount,
            setForemanCode,
            handlePrint,
            handleBatteryPrint,
            handleNumberInput,
            resetToStart,
        },
    };
}
