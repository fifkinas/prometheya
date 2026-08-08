import { useState, useEffect, useRef, useCallback } from 'react';
import * as Sentry from '@sentry/react';
import { usePersistentState } from '@/hooks/usePersistentState';
import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';
import type { ServerMessage, AppStep, Role, SyncShiftPayload } from '../types';
import { get, set } from 'idb-keyval';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;

export type ViewMode = 'main' | 'battery' | 'foreman_login' | 'foreman_dashboard';

// Оновлюємо QR помітно раніше, ніж він протермінується на сервері
// (QR_SESSION_TTL = 120 с), із запасом на мережу й перепідключення.
const QR_REFRESH_MS = 90_000;

const currentMonth = () => String(new Date().getMonth() + 1).padStart(2, '0');
const currentYear = () => String(new Date().getFullYear());

// 🔥 ГЕЙМІФІКАЦІЯ: Функція вібрації для тактильного відгуку планшета
export const vibrate = (pattern: number | number[] = 50) => {
    if (typeof navigator !== 'undefined' && navigator.vibrate) {
        navigator.vibrate(pattern);
    }
};

export function useTabletCore() {
    // Базові стани екранів
    const [viewMode, setViewMode] = usePersistentState<ViewMode>('tablet_viewMode', 'main');
    // PRINTING and RESULT belong to a print job that did not survive the reload.
    // Restoring them left the wall tablet frozen on a progress screen that would
    // never finish, and the only way out was rebooting it.
    const [currentStep, setCurrentStep] = usePersistentState<AppStep>(
        'tablet_currentStep',
        'QR_SCAN',
        (saved) => (saved === 'PRINTING' || saved === 'RESULT' ? 'QR_SCAN' : saved),
    );

    // Стани робітника (Друк людей)
    const [workerId, setWorkerId] = usePersistentState<string>('tablet_workerId', '');
    const [workerFullName, setWorkerFullName] = usePersistentState<string>('tablet_workerFullName', '');
    // Право друку, видане сервером разом із розблокуванням екрана. Зберігається
    // поруч із workerId, щоб перезавантаження сторінки посеред вибору кількості
    // не викидало працівника назад на QR-код.
    const [printToken, setPrintToken] = usePersistentState<string>('tablet_printToken', '');
    const [role, setRole] = usePersistentState<Role>('tablet_role', null);
    const [amount, setAmount] = usePersistentState<string>('tablet_amount', '1');
    const [startFrom, setStartFrom] = usePersistentState<string>('tablet_startFrom', '1');

    // Стани друку батарей
    const [batteryType, setBatteryType] = usePersistentState<'6s3p' | '3s9p'>('tablet_batteryType', '6s3p');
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
    const [batteryAmount, setBatteryAmount] = usePersistentState<string>('tablet_batteryAmount', '1');

    // Стани Бригадира
    const [foremanCode, setForemanCode] = usePersistentState<string>('tablet_foremanCode', '');

    // Системні стани (не зберігаються в LocalStorage)
    const [isConnected, setIsConnected] = useState<boolean>(false);
    const [wsSessionId, setWsSessionId] = useState<string>('loading');
    const [statusMessage, setStatusMessage] = useState<string>('');
    const [todayPrints, setTodayPrints] = useState<Record<string, number>>({}); // 🔥 СТАТИСТИКА ЗА СЬОГОДНІ

    // Рефи для таймерів та сокета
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
        setTodayPrints({}); // Очищаємо статистику при скиданні
        setStatusMessage('');
        setBatteryAmount('1');
        setForemanCode('');
        // Every dependency here is a useState setter, so listing them costs
        // nothing: their identity is stable and resetToStart keeps the identity
        // the WebSocket effect below depends on.
    }, [
        setViewMode, setCurrentStep, setWorkerId, setPrintToken, setRole,
        setAmount, setStartFrom, setBatteryAmount, setForemanCode,
    ]);

    // Налаштування Viewport — ТІЛЬКИ для кіоску.
    // Заборона зуму тут свідома й локальна: настінний планшет спільний,
    // і випадковий «щипок» лишав би його масштабованим для наступного
    // працівника без очевидного способу повернути як було. На телефоні
    // й комп'ютері (index.html) зум дозволений, як і має бути.
    useEffect(() => {
        const viewportMeta = document.querySelector('meta[name="viewport"]');
        const previousViewport = viewportMeta?.getAttribute('content') ?? null;
        if (viewportMeta) viewportMeta.setAttribute('content', 'width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no');

        const appleCapable = document.createElement('meta');
        appleCapable.name = 'apple-mobile-web-app-capable';
        appleCapable.content = 'yes';
        document.head.appendChild(appleCapable);

        const appleStatus = document.createElement('meta');
        appleStatus.name = 'apple-mobile-web-app-status-bar-style';
        appleStatus.content = 'black-translucent';
        document.head.appendChild(appleStatus);

        return () => {
            // Повертаємо рівно те, що було в index.html, а не власну версію:
            // інакше після виходу з кіоску зум лишався б вимкненим і на
            // решті екранів.
            if (viewportMeta && previousViewport) viewportMeta.setAttribute('content', previousViewport);
            document.head.removeChild(appleCapable);
            document.head.removeChild(appleStatus);
        };
    }, []);

    // Офлайн синхронізація
    useEffect(() => {
        const syncPendingShifts = async () => {
            try {
                const queue: SyncShiftPayload[] = (await get('pending_shifts')) || [];
                if (!Array.isArray(queue) || queue.length === 0) return;

                console.log(`[ОФЛАЙН-СИНХРОНІЗАЦІЯ] Знайдено ${queue.length} збережених звітів. Відправляємо...`);
                const remainingQueue = [];

                for (const payload of queue) {
                    try {
                        await foremanApi.syncShift(payload);
                        console.log('[ОФЛАЙН-СИНХРОНІЗАЦІЯ] ✅ Звіт успішно вивантажено на сервер!');
                    } catch (error) {
                        // Anything that fails goes back in the queue, including
                        // a 403 or a 409 that will fail again on every retry.
                        // A jammed queue is bad; silently discarding a whole
                        // shift of attendance and output — which is what feeds
                        // payroll — is worse. So the report is kept and the
                        // reason is reported instead of swallowed, which is
                        // what the bare `catch` used to do.
                        remainingQueue.push(payload);

                        const reason = error instanceof ApiError
                            ? `${error.status}: ${error.message}`
                            : String(error);
                        console.error('[ОФЛАЙН-СИНХРОНІЗАЦІЯ] Звіт не прийнято, лишається в черзі:', reason);

                        if (error instanceof ApiError && error.status !== 401) {
                            Sentry.captureException(error, { extra: { queueLength: queue.length } });
                        }
                    }
                }

                await set('pending_shifts', remainingQueue);
            } catch (error) {
                console.error("[ОФЛАЙН-СИНХРОНІЗАЦІЯ] Помилка роботи з IndexedDB:", error);
            }
        };

        const intervalId = setInterval(syncPendingShifts, 30000);
        window.addEventListener('online', syncPendingShifts);
        syncPendingShifts();

        return () => {
            clearInterval(intervalId);
            window.removeEventListener('online', syncPendingShifts);
        };
    }, []);

    // Таймер неактивності
    const resetInactivityTimer = useCallback(() => {
        if (inactivityTimerRef.current) clearTimeout(inactivityTimerRef.current);

        if (viewMode !== 'main' || (currentStep !== 'QR_SCAN' && currentStep !== 'PRINTING' && currentStep !== 'RESULT')) {
            inactivityTimerRef.current = setTimeout(resetToStart, 5 * 60 * 1000);
        }
    }, [currentStep, viewMode, resetToStart]);

    useEffect(() => {
        document.addEventListener('click', resetInactivityTimer);
        resetInactivityTimer();
        return () => document.removeEventListener('click', resetInactivityTimer);
    }, [resetInactivityTimer]);

    // WebSocket Підключення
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
                const data: ServerMessage = JSON.parse(event.data);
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
                        setTodayPrints(data.today_prints || {}); // 🔥 Зберігаємо статистику з бекенду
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
                            if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ action: 'get_qr' }));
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

    // Перевипуск QR-коду за таймером.
    // На сервері сесія одноразова й живе QR_SESSION_TTL (120 с за замовчуванням),
    // тому код на екрані треба оновлювати ЗАВЧАСНО. Інакше планшет годинами
    // показував би вже недійсний QR, і працівник отримував би відмову
    // замість входу.
    useEffect(() => {
        if (currentStep !== 'QR_SCAN') return;

        const requestQr = () => {
            const ws = wsRef.current;
            if (ws && ws.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({ action: 'get_qr' }));
            }
        };

        requestQr();
        const intervalId = setInterval(requestQr, QR_REFRESH_MS);
        return () => clearInterval(intervalId);
    }, [currentStep, isConnected]);

    // Екшени
    const handlePrint = () => {
        vibrate(50);
        if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN || !workerId || !role) return;
        wsRef.current.send(JSON.stringify({
            action: 'print',
            worker_id: workerId,
            role: role,
            amount: parseInt(amount, 10) || 1,
            start_from: parseInt(startFrom, 10) || 1,
            print_token: printToken
        }));
    };

    const handleBatteryPrint = async () => {
        vibrate(50);
        setCurrentStep('PRINTING');
        setStatusMessage('Відправка на принтер батарей...');
        try {
            // Друк батарей вимагає сесії керівництва — cookie йде разом із
            // запитом через спільний клієнт. Раніше маршрут був відкритий,
            // і будь-хто в цеховій мережі міг запустити чергу на тисячу етикеток.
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
                // Найчастіша причина відмови — на планшеті просто ніхто не
                // увійшов. Ведемо людину до входу замість сухого «Помилка 401».
                setStatusMessage('Потрібен вхід бригадира');
                setTimeout(() => { setCurrentStep('QR_SCAN'); setViewMode('foreman_login'); }, 2500);
                return;
            }

            setStatusMessage(`Помилка: ${error instanceof Error ? error.message : 'Помилка сервера'}`);
            setTimeout(() => { setCurrentStep('QR_SCAN'); setViewMode('battery'); }, 3000);
        }
    };

    const handleNumberInput = (value: string, setter: (val: string) => void) => {
        const onlyDigits = value.replace(/\D/g, '');
        if (onlyDigits === '') setter('');
        else setter(parseInt(onlyDigits, 10) > 1000 ? '1000' : String(parseInt(onlyDigits, 10)));
    };

    return {
        state: {
            viewMode, isConnected, wsSessionId, currentStep, statusMessage,
            workerFullName, role, amount, startFrom,
            batteryType, selectedMonth, selectedYear, batteryAmount,
            foremanCode
        },
        actions: {
            setViewMode: (mode: ViewMode) => { vibrate(30); setViewMode(mode); },
            setCurrentStep: (step: AppStep) => { vibrate(30); setCurrentStep(step); },

            // 🔥 РОЗУМНИЙ ДРУК: Встановлює роль та автоматично підраховує наступний номер
            setRole: (r: Role) => {
                vibrate(30);
                setRole(r);
                if (r) {
                    const printed = todayPrints[r] || 0;
                    setStartFrom(String(printed + 1));
                }
            },

            setAmount, setStartFrom, setBatteryType, setSelectedMonth, setSelectedYear, setBatteryAmount, setForemanCode, handlePrint, handleBatteryPrint, handleNumberInput, resetToStart
        }
    };
}