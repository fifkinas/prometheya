import { useState, useEffect, useRef, useCallback } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import type { ServerMessage, AppStep, Role } from '../types.ts';
import './TabletApp.scss';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;
const FRONTEND_URL = `${location.protocol}//${location.host}`;

type ViewMode = 'main' | 'battery' | 'foreman_login' | 'foreman_dashboard';

export default function TabletApp() {
    // --- Основные состояния ---
    const [viewMode, setViewMode] = useState<ViewMode>('main');
    const [isConnected, setIsConnected] = useState<boolean>(false);
    const [wsSessionId, setWsSessionId] = useState<string>('loading');
    const [currentStep, setCurrentStep] = useState<AppStep>('QR_SCAN');
    const [statusMessage, setStatusMessage] = useState<string>('');

    // --- Состояния сотрудника ---
    const [workerId, setWorkerId] = useState<string>('');
    const [workerFullName, setWorkerFullName] = useState<string>('');
    const [role, setRole] = useState<Role>(null);
    const [amount, setAmount] = useState<string>('1');
    const [startFrom, setStartFrom] = useState<string>('1');

    // --- Состояния батарей ---
    const [batteryType, setBatteryType] = useState<'6s3p' | '3s9p'>('6s3p');
    const [selectedMonth, setSelectedMonth] = useState<string>('');
    const [selectedYear, setSelectedYear] = useState<string>('');
    const [batteryAmount, setBatteryAmount] = useState<string>('1');

    // --- ДОБАВЛЕНО: Состояния бригадира ---
    const [foremanCode, setForemanCode] = useState<string>('');
    const [workersList, setWorkersList] = useState<any[]>([]);
    const [activeOrders, setActiveOrders] = useState<any[]>([]);
    const [foremanStep, setForemanStep] = useState<'ATTENDANCE' | 'WORK_LOGS'>('ATTENDANCE');

    // --- Рефы ---
    const wsRef = useRef<WebSocket | null>(null);
    const inactivityTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const isUnmounted = useRef<boolean>(false);
    const amountInputRef = useRef<HTMLInputElement>(null);
    const startFromInputRef = useRef<HTMLInputElement>(null);
    const batteryAmountInputRef = useRef<HTMLInputElement>(null);

    const resetToStart = useCallback(() => {
        setViewMode('main');
        setCurrentStep('QR_SCAN');
        setWorkerId('');
        setRole(null);
        setAmount('1');
        setStartFrom('1');
        setStatusMessage('');
        setBatteryAmount('1');
        setForemanCode(''); // Сбрасываем пин-код бригадира
    }, []);

    const resetInactivityTimer = useCallback(() => {
        if (inactivityTimerRef.current) clearTimeout(inactivityTimerRef.current);
        if (currentStep !== 'QR_SCAN' && currentStep !== 'PRINTING' && currentStep !== 'RESULT' && viewMode !== 'foreman_dashboard') {
            inactivityTimerRef.current = setTimeout(resetToStart, 60000);
        }
    }, [currentStep, viewMode, resetToStart]);

    // 1. Аппаратные настройки киоска
    useEffect(() => {
        const viewportMeta = document.querySelector('meta[name="viewport"]');
        if (viewportMeta) {
            viewportMeta.setAttribute('content', 'width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no');
        }
        const appleCapable = document.createElement('meta');
        appleCapable.name = 'apple-mobile-web-app-capable';
        appleCapable.content = 'yes';
        document.head.appendChild(appleCapable);

        const appleStatus = document.createElement('meta');
        appleStatus.name = 'apple-mobile-web-app-status-bar-style';
        appleStatus.content = 'black-translucent';
        document.head.appendChild(appleStatus);

        return () => {
            if (viewportMeta) viewportMeta.setAttribute('content', 'width=device-width, initial-scale=1.0');
            document.head.removeChild(appleCapable);
            document.head.removeChild(appleStatus);
        };
    }, []);

    // 2. Авто-подбор даты для батарей
    useEffect(() => {
        const now = new Date();
        setSelectedMonth(String(now.getMonth() + 1).padStart(2, '0'));
        setSelectedYear(String(now.getFullYear()));
    }, []);

    useEffect(() => {
        document.addEventListener('click', resetInactivityTimer);
        resetInactivityTimer();
        return () => document.removeEventListener('click', resetInactivityTimer);
    }, [resetInactivityTimer]);

    // 3. Автоматический вызов клавиатуры
    useEffect(() => {
        if (currentStep === 'AMOUNT_SELECT') {
            const timer = setTimeout(() => amountInputRef.current?.focus(), 300);
            return () => clearTimeout(timer);
        }
    }, [currentStep]);

    // ДОБАВЛЕНО: Подгрузка данных при входе в панель бригадира
    useEffect(() => {
        if (viewMode === 'foreman_dashboard') {
            // Запрашиваем списки людей и заказов с нашего нового API
            fetch('/api/v1/foreman/workers')
                .then(res => res.json())
                .then(data => setWorkersList(data))
                .catch(err => console.error("Ошибка загрузки рабочих:", err));

            fetch('/api/v1/foreman/orders/active')
                .then(res => res.json())
                .then(data => setActiveOrders(data))
                .catch(err => console.error("Ошибка загрузки заказов:", err));
        }
    }, [viewMode]);

    // 4. WebSocket Логика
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
                        setWorkerId(data.worker_id);
                        setWorkerFullName(data.worker_full_name)
                        setCurrentStep('ROLE_SELECT');
                        break;
                    case 'print_processing':
                        setCurrentStep('PRINTING');
                        setStatusMessage('Печатается...');
                        break;
                    case 'print_success':
                        setCurrentStep('RESULT');
                        setStatusMessage('Готово!');
                        setTimeout(() => {
                            if (ws.readyState === WebSocket.OPEN) {
                                ws.send(JSON.stringify({ action: 'get_qr' }));
                            }
                            resetToStart();
                        }, 5000);
                        break;
                    case 'print_error':
                        setCurrentStep('RESULT');
                        setStatusMessage(`Ошибка: ${data.message}`);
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

    // --- Обработчики печати ---
    const handlePrint = () => {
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
                setStatusMessage(`Ошибка: ${data.detail || 'Помилка'}`);
                setTimeout(() => { setCurrentStep('QR_SCAN'); setViewMode('battery'); }, 3000);
            }
        } catch {
            setCurrentStep('RESULT');
            setStatusMessage('Ошибка сервера');
            setTimeout(() => { setCurrentStep('QR_SCAN'); setViewMode('battery'); }, 3000);
        }
    };

    const handleNumberInput = (value: string, setter: (val: string) => void) => {
        const onlyDigits = value.replace(/\D/g, '');
        if (onlyDigits === '') {
            setter('');
        } else {
            const num = parseInt(onlyDigits, 10);
            setter(num > 1000 ? '1000' : String(num));
        }
    };

    return (
        <div className="app-container">
            {/* ==================================== */}
            {/* УГЛОВЫЕ КНОПКИ НАВИГАЦИИ            */}
            {/* ==================================== */}
            {viewMode === 'main' && currentStep === 'QR_SCAN' && isConnected && (
                <>
                    <button className="nav-top-right-btn battery-link" onClick={() => setViewMode('battery')}>
                        Батареї →
                    </button>
                    {/* ДОБАВЛЕНО: Кнопка входа для бригадира */}
                    <button
                        className="nav-top-right-btn back-link"
                        onClick={() => setViewMode('foreman_login')}
                        style={{ position: 'fixed', top: '30px', left: '30px', right: 'auto' }}
                    >
                        Панель бригадира
                    </button>
                </>
            )}

            {viewMode === 'battery' && currentStep === 'QR_SCAN' && (
                <button className="nav-top-right-btn back-link" onClick={() => setViewMode('main')}>
                    ← До QR-коду
                </button>
            )}

            {/* ==================================== */}
            {/* ГЛАВНЫЙ ЭКРАН (QR)                   */}
            {/* ==================================== */}
            {viewMode === 'main' && currentStep === 'QR_SCAN' && (
                <div className="screen">
                    {isConnected ? (
                        <>
                            <div className="qr-wrapper">
                                <QRCodeSVG value={`${FRONTEND_URL}/auth?session=${wsSessionId}`} size={320} />
                            </div>
                            <h2 className="qr-title">Відскануйте QR-код з телефона</h2>
                        </>
                    ) : (
                        <div className="status-huge-text waiting">
                            ОЧІКУВАННЯ СЕРВЕРА...
                        </div>
                    )}
                </div>
            )}

            {/* ==================================== */}
            {/* ДОБАВЛЕНО: ЭКРАН ВХОДА БРИГАДИРА     */}
            {/* ==================================== */}
            {viewMode === 'foreman_login' && (
                <div className="screen">
                    <h1 className="screen-title">Вхід для бригадира</h1>
                    <div className="print-settings-group">
                        <h2 className="settings-label">Введіть ваш код:</h2>
                        <input
                            className="kiosk-input kiosk-input-small"
                            type="password"
                            inputMode="numeric"
                            pattern="[0-9]*"
                            value={foremanCode}
                            onChange={(e) => handleNumberInput(e.target.value, setForemanCode)}
                            autoFocus
                        />
                    </div>
                    <button className="btn-primary" onClick={() => {
                        if (foremanCode.length > 0) {
                            setViewMode('foreman_dashboard');
                        }
                    }}>
                        УВІЙТИ
                    </button>
                    <button className="btn-secondary" onClick={() => { setViewMode('main'); setForemanCode(''); }}>
                        ← Назад до QR
                    </button>
                </div>
            )}

            {/* ==================================== */}
            {/* ДОБАВЛЕНО: КАРКАС ПАНЕЛИ БРИГАДИРА   */}
            {/* ==================================== */}
            {viewMode === 'foreman_dashboard' && (
                <div className="screen" style={{ maxWidth: '900px' }}>
                    <h1 className="screen-title" style={{ fontSize: '2.5rem', marginBottom: '20px' }}>
                        Панель керування зміною
                    </h1>

                    {/* Переключатель вкладок */}
                    <div className="role-grid battery-grid" style={{ marginBottom: '30px' }}>
                        <button
                            className={`role-square ${foremanStep === 'ATTENDANCE' ? 'role-solder' : 'inactive-square'}`}
                            onClick={() => setForemanStep('ATTENDANCE')}
                            style={{ height: '80px', fontSize: '1.5rem', borderRadius: '20px' }}
                        >
                            1. Явка співробітників
                        </button>
                        <button
                            className={`role-square ${foremanStep === 'WORK_LOGS' ? 'role-welder' : 'inactive-square'}`}
                            onClick={() => setForemanStep('WORK_LOGS')}
                            style={{ height: '80px', fontSize: '1.5rem', borderRadius: '20px' }}
                        >
                            2. Виробіток за день
                        </button>
                    </div>

                    {/* Заглушка для контента (заполним на следующем шаге) */}
                    <div style={{ width: '100%', minHeight: '300px', background: '#18181b', borderRadius: '20px', border: '1px solid #27272a', display: 'flex', alignItems: 'center', justifyContent: 'center', marginBottom: '30px' }}>
                      <span style={{ color: '#71717a', fontSize: '1.5rem' }}>
                          {foremanStep === 'ATTENDANCE'
                              ? `Тут буде список з ${workersList.length} робітників з тумблерами присутності`
                              : `Тут буде форма додавання логів для ${activeOrders.length} активних замовлень`}
                      </span>
                    </div>

                    <button className="btn-secondary" onClick={() => { setViewMode('main'); setForemanCode(''); }}>
                        Завершити роботу (Вихід)
                    </button>
                </div>
            )}

            {/* ==================================== */}
            {/* ЭКРАН БАТАРЕЙ                        */}
            {/* ==================================== */}
            {viewMode === 'battery' && currentStep === 'QR_SCAN' && (
                <div className="screen battery-screen">
                    {/* ... (весь твой оригинальный код экрана батарей остался нетронутым) ... */}
                    <h1 className="screen-title">Друк батарей</h1>

                    <div className="role-grid battery-grid">
                        <button className={`role-square ${batteryType === '6s3p' ? 'role-solder' : 'inactive-square'}`}
                                onClick={() => setBatteryType('6s3p')}>
                            6S3P
                        </button>
                        <button className={`role-square ${batteryType === '3s9p' ? 'role-welder' : 'inactive-square'}`}
                                onClick={() => setBatteryType('3s9p')}>
                            3S9P
                        </button>
                    </div>

                    <div className="battery-controls-wrapper">
                        <div className="print-settings-group">
                            <div className="settings-label">Дата (Місяць / Рік)</div>
                            <div className="date-selects">
                                <select className="kiosk-input" value={selectedMonth} onChange={(e) => setSelectedMonth(e.target.value)}>
                                    {Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, '0')).map(m => <option key={m} value={m}>{m}</option>)}
                                </select>
                                <select className="kiosk-input" value={selectedYear} onChange={(e) => setSelectedYear(e.target.value)}>
                                    {Array.from({ length: 6 }, (_, i) => String(2025 + i)).map(y => <option key={y} value={y}>{y}</option>)}
                                </select>
                            </div>
                        </div>

                        <div className="print-settings-group">
                            <div className="settings-label">Кількість (шт):</div>
                            <div className="amount-controls">
                                <button className="circle-btn-large" onClick={() => setBatteryAmount(a => String(Math.max(1, (parseInt(a)||1)-1)))}>-</button>
                                <input
                                    ref={batteryAmountInputRef}
                                    className="kiosk-input"
                                    type="tel"
                                    inputMode="numeric"
                                    pattern="[0-9]*"
                                    value={batteryAmount}
                                    onChange={(e) => handleNumberInput(e.target.value, setBatteryAmount)}
                                    onBlur={() => {if(!batteryAmount) setBatteryAmount('1');}}
                                />
                                <button className="circle-btn-large" onClick={() => setBatteryAmount(a => String(Math.min(1000, (parseInt(a)||1)+1)))}>+</button>
                            </div>
                        </div>
                    </div>

                    <button className="btn-primary" onClick={handleBatteryPrint}>
                        ДРУКУВАТИ БАТАРЕЇ
                    </button>
                </div>
            )}

            {/* ==================================== */}
            {/* ОРИГИНАЛЬНЫЕ ЭКРАНЫ ДЛЯ ЛЮДЕЙ        */}
            {/* ==================================== */}
            {viewMode === 'main' && currentStep === 'ROLE_SELECT' && (
                <div className="screen">
                    <h1 className="screen-title">
                        {workerFullName ? `Хто ви сьогодні ${workerFullName}?` : 'Хто ви сьогодні?'}
                    </h1>
                    <div className="role-grid">
                        <button className="role-square role-solder" onClick={() => {
                            setRole('solderer');
                            setCurrentStep('AMOUNT_SELECT');
                        }}>
                            Пайщик
                        </button>
                        <button className="role-square role-welder" onClick={() => {
                            setRole('welder');
                            setCurrentStep('AMOUNT_SELECT');
                        }}>
                            Зварщик
                        </button>
                    </div>

                    <button className="btn-secondary" onClick={resetToStart}>
                        Назад до QR
                    </button>
                </div>
            )}

            {viewMode === 'main' && currentStep === 'AMOUNT_SELECT' && (
                <div className="screen">
                    <h1 className="screen-title" style={{ fontSize: '2.5rem', marginBottom: '40px' }}>
                        Параметри друку
                    </h1>

                    <div className="print-settings-group">
                        <h2 className="settings-label">Кількість наліпок:</h2>
                        <div className="amount-controls">
                            <button className="circle-btn-large" onClick={() => setAmount(a => String(Math.max(1, (parseInt(a) || 1) - 1)))}>-</button>

                            <input
                                ref={amountInputRef}
                                className="kiosk-input"
                                type="tel"
                                inputMode="numeric"
                                pattern="[0-9]*"
                                value={amount}
                                onChange={(e) => handleNumberInput(e.target.value, setAmount)}
                                onBlur={() => { if (amount === '' || parseInt(amount) < 1) setAmount('1'); }}
                                onClick={(e) => e.currentTarget.focus()}
                            />

                            <button className="circle-btn-large" onClick={() => setAmount(a => String(Math.min(1000, (parseInt(a) || 1) + 1)))}>+</button>
                        </div>
                    </div>

                    <div className="print-settings-group" style={{ marginBottom: '50px' }}>
                        <h2 className="settings-label">Почати з номера:</h2>
                        <input
                            ref={startFromInputRef}
                            className="kiosk-input kiosk-input-small"
                            type="tel"
                            inputMode="numeric"
                            pattern="[0-9]*"
                            value={startFrom}
                            onChange={(e) => handleNumberInput(e.target.value, setStartFrom)}
                            onBlur={() => { if (startFrom === '' || parseInt(startFrom) < 1) setStartFrom('1'); }}
                            onClick={(e) => e.currentTarget.focus()}
                        />
                    </div>

                    <button className="btn-primary" onClick={handlePrint}>
                        РОЗДРУКУВАТИ
                    </button>

                    <button className="btn-secondary" onClick={() => { setCurrentStep('ROLE_SELECT'); setRole(null); setStartFrom('1'); setAmount('1'); }}>
                        Назад до вибору ролі
                    </button>
                </div>
            )}

            {/* ==================================== */}
            {/* СТАТУСЫ (ОБЩИЕ ДЛЯ ОБОИХ РЕЖИМОВ)    */}
            {/* ==================================== */}
            {currentStep === 'PRINTING' && (
                <div className="screen">
                    <div className="status-huge-text processing">{statusMessage || 'Печатается...'}</div>
                </div>
            )}

            {currentStep === 'RESULT' && (
                <div className="screen">
                    <div className={`status-huge-text ${statusMessage === 'Готово!' ? 'success' : 'error'}`}>
                        {statusMessage}
                    </div>
                </div>
            )}
        </div>
    );
}