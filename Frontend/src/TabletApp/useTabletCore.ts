import { useState, useEffect, useRef, useCallback } from 'react';
import { usePersistentState } from '@/hooks/usePersistentState';
import type { ServerMessage, AppStep, Role } from '../types';
import { get, set } from 'idb-keyval';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;

export type ViewMode = 'main' | 'battery' | 'foreman_login' | 'foreman_dashboard';

// Оновлюємо QR помітно раніше, ніж він протермінується на сервері
// (QR_SESSION_TTL = 120 с), із запасом на мережу й перепідключення.
const QR_REFRESH_MS = 90_000;

// 🔥 ГЕЙМІФІКАЦІЯ: Функція вібрації для тактильного відгуку планшета
export const vibrate = (pattern: number | number[] = 50) => {
    if (typeof navigator !== 'undefined' && navigator.vibrate) {
        navigator.vibrate(pattern);
    }
};

export function useTabletCore() {
    // Базові стани екранів
    const [viewMode, setViewMode] = usePersistentState<ViewMode>('tablet_viewMode', 'main');
    const [currentStep, setCurrentStep] = usePersistentState<AppStep>('tablet_currentStep', 'QR_SCAN');

    // Стани робітника (Друк людей)
    const [workerId, setWorkerId] = usePersistentState<string>('tablet_workerId', '');
    const [workerFullName, setWorkerFullName] = usePersistentState<string>('tablet_workerFullName', '');
    const [role, setRole] = usePersistentState<Role>('tablet_role', null);
    const [amount, setAmount] = usePersistentState<string>('tablet_amount', '1');
    const [startFrom, setStartFrom] = usePersistentState<string>('tablet_startFrom', '1');

    // Стани друку батарей
    const [batteryType, setBatteryType] = usePersistentState<'6s3p' | '3s9p'>('tablet_batteryType', '6s3p');
    const [selectedMonth, setSelectedMonth] = usePersistentState<string>('tablet_selectedMonth', '');
    const [selectedYear, setSelectedYear] = usePersistentState<string>('tablet_selectedYear', '');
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

    useEffect(() => {
        if (currentStep === 'PRINTING' || currentStep === 'RESULT') {
            setCurrentStep('QR_SCAN');
        }
    }, []);

    const resetToStart = useCallback(() => {
        setViewMode('main');
        setCurrentStep('QR_SCAN');
        setWorkerId('');
        setRole(null);
        setAmount('1');
        setStartFrom('1');
        setTodayPrints({}); // Очищаємо статистику при скиданні
        setStatusMessage('');
        setBatteryAmount('1');
        setForemanCode('');
    }, []);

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

    // Дефолтні дати для батарей
    useEffect(() => {
        if (!selectedMonth || !selectedYear) {
            const now = new Date();
            setSelectedMonth(String(now.getMonth() + 1).padStart(2, '0'));
            setSelectedYear(String(now.getFullYear()));
        }
    }, []);

    // Офлайн синхронізація
    useEffect(() => {
        const syncPendingShifts = async () => {
            try {
                const queue: any[] = (await get('pending_shifts')) || [];
                if (!Array.isArray(queue) || queue.length === 0) return;

                console.log(`[ОФЛАЙН-СИНХРОНІЗАЦІЯ] Знайдено ${queue.length} збережених звітів. Відправляємо...`);
                const remainingQueue = [];

                for (const payload of queue) {
                    try {
                        const res = await fetch('/api/v1/foreman/sync-shift', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(payload)
                        });

                        if (!res.ok) {
                            remainingQueue.push(payload);
                        } else {
                            console.log('[ОФЛАЙН-СИНХРОНІЗАЦІЯ] ✅ Звіт успішно вивантажено на сервер!');
                        }
                    } catch {
                        remainingQueue.push(payload);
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
    }, [resetToStart]);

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
            start_from: parseInt(startFrom, 10) || 1
        }));
    };

    const handleBatteryPrint = async () => {
        vibrate(50);
        setCurrentStep('PRINTING');
        setStatusMessage('Відправка на принтер батарей...');
        try {
            const res = await fetch('/api/v1/print/battery', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    battery_type: batteryType,
                    date_str: `${selectedMonth}.${selectedYear}`,
                    amount: parseInt(batteryAmount, 10) || 1
                })
            });
            const data = await res.json();
            if (res.ok) {
                setCurrentStep('RESULT');
                setStatusMessage('Готово!');
                setTimeout(resetToStart, 3000);
            } else {
                setCurrentStep('RESULT');
                setStatusMessage(`Помилка: ${data.detail || 'Помилка'}`);
                setTimeout(() => { setCurrentStep('QR_SCAN'); setViewMode('battery'); }, 3000);
            }
        } catch {
            setCurrentStep('RESULT');
            setStatusMessage('Помилка сервера');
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