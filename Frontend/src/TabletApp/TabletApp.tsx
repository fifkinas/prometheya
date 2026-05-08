import {useState, useEffect, useRef, useCallback} from 'react';
import {QRCodeSVG} from 'qrcode.react';
import type {ServerMessage, AppStep, Role} from '../types.ts';
import './TabletApp.scss';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;
const FRONTEND_URL = 'http://192.168.0.109:3000';

export default function TabletApp() {
    const [isConnected, setIsConnected] = useState<boolean>(false);
    const [wsSessionId, setWsSessionId] = useState<string>('loading');
    const [currentStep, setCurrentStep] = useState<AppStep>('QR_SCAN');
    const [statusMessage, setStatusMessage] = useState<string>('');
    const [workerId, setWorkerId] = useState<string>('');
    const [role, setRole] = useState<Role>(null);

    // ИСПРАВЛЕНИЕ 1: Разрешаем переменным временно быть пустой строкой, пока человек печатает
    const [amount, setAmount] = useState<number | string>(1);
    const [startFrom, setStartFrom] = useState<number | string>(1);

    const wsRef = useRef<WebSocket | null>(null);
    const inactivityTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const isUnmounted = useRef<boolean>(false);

    const resetToStart = useCallback(() => {
        setCurrentStep('QR_SCAN');
        setWorkerId('');
        setRole(null);
        setAmount(1);
        setStartFrom(1);
        setStatusMessage('');
    }, []);

    const resetInactivityTimer = useCallback(() => {
        if (inactivityTimerRef.current) clearTimeout(inactivityTimerRef.current);
        if (currentStep !== 'QR_SCAN' && currentStep !== 'PRINTING' && currentStep !== 'RESULT') {
            inactivityTimerRef.current = setTimeout(resetToStart, 60000);
        }
    }, [currentStep, resetToStart]);

    useEffect(() => {
        document.addEventListener('click', resetInactivityTimer);
        resetInactivityTimer();
        return () => document.removeEventListener('click', resetInactivityTimer);
    }, [resetInactivityTimer]);

    useEffect(() => {
        isUnmounted.current = false;

        const connectWebSocket = () => {
            if (isUnmounted.current) return;

            const ws = new WebSocket(WS_URL);
            wsRef.current = ws;

            ws.onopen = () => {
                setIsConnected(true);
                ws.send(JSON.stringify({action: 'get_qr'}));
            };

            ws.onmessage = (event) => {
                const data: ServerMessage = JSON.parse(event.data);

                switch (data.type) {
                    case 'ping':
                        ws.send(JSON.stringify({action: 'pong'}));
                        break;
                    case 'new_qr':
                        setWsSessionId(data.session_id);
                        break;
                    case 'auth_success':
                        setWorkerId(data.worker_id);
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
                                ws.send(JSON.stringify({action: 'get_qr'}));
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
                    setTimeout(connectWebSocket, 3000);
                }
            };

            ws.onerror = () => {
                ws.close();
            };
        };

        connectWebSocket();

        return () => {
            isUnmounted.current = true;
            wsRef.current?.close();
        };
    }, [resetToStart]);

    const handlePrint = () => {
        if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN || !workerId || !role) return;
        wsRef.current.send(JSON.stringify({
            action: 'print',
            worker_id: workerId,
            role: role,
            // ИСПРАВЛЕНИЕ 2: Если поле пустое, отправляем 1
            amount: Number(amount) || 1,
            start_from: Number(startFrom) || 1
        }));
    };

    return (
        <div className="app-container">
            {currentStep === 'QR_SCAN' && (
                <div className="screen">
                    {isConnected ? (
                        <>
                            <div className="qr-container">
                                <QRCodeSVG value={`${FRONTEND_URL}/auth?session=${wsSessionId}`} size={300}/>
                            </div>
                            <h2 style={{color: '#aaa'}}>Відскануйте QR-код з телефона</h2>
                        </>
                    ) : (
                        <div className="status-huge-text" style={{color: '#f44336'}}>
                            ОЧІКУВАННЯ СЕРВЕРА...
                        </div>
                    )}
                </div>
            )}

            {currentStep === 'ROLE_SELECT' && (
                <div className="screen">
                    <h1 style={{fontSize: '3rem', marginBottom: '50px'}}>Хто ви сьогодні?</h1>
                    <div className="role-grid">
                        <button className="role-square role-solder" onClick={() => {
                            setRole('solderer');
                            setCurrentStep('AMOUNT_SELECT');
                        }}>Пайщик
                        </button>
                        <button className="role-square role-welder" onClick={() => {
                            setRole('welder');
                            setCurrentStep('AMOUNT_SELECT');
                        }}>Зварщик
                        </button>
                    </div>

                    <button
                      style={{ marginTop: '50px', padding: '15px 40px', fontSize: '1.5rem', backgroundColor: '#b5b5b5', color: '#fff', border: 'none', borderRadius: '10px', cursor: 'pointer' }}
                      onClick={resetToStart}
                      >
                      Назад к QR
                    </button>
                </div>
            )}

            {currentStep === 'AMOUNT_SELECT' && (
                <div className="screen">
                  <h1 style={{ fontSize: '2.5rem', marginBottom: '30px', color: '#aaa' }}>Параметри друку</h1>

                  <div style={{ marginBottom: '30px' }}>
                     <h2 style={{ fontSize: '1.5rem', color: '#fff', marginBottom: '10px' }}>Кількість наліпок:</h2>
                     <div className="amount-wrapper">
                       {/* ИСПРАВЛЕНИЕ 3: Безопасный минус */}
                       <button className="circle-btn" onClick={() => setAmount(a => Math.max(1, (Number(a) || 1) - 1))}>-</button>

                       <input
                           type="number"
                           inputMode="numeric"
                           pattern="[0-9]*"
                           min="1"
                           max="1000"
                           value={amount}
                           onChange={(e) => {
                               const val = e.target.value;
                               // Разрешаем стирать (делать пустым), иначе не больше 1000
                               if (val === '') setAmount('');
                               else setAmount(Math.min(1000, Number(val)));
                           }}
                           onBlur={() => {
                               // Если рабочий убрал клавиатуру и оставил поле пустым - возвращаем 1
                               if (amount === '' || Number(amount) < 1) setAmount(1);
                           }}
                           style={{
                               fontSize: '3rem',
                               width: '120px',
                               textAlign: 'center',
                               backgroundColor: 'transparent',
                               color: '#fff',
                               border: 'none',
                               outline: 'none',
                               margin: '0 20px',
                               fontWeight: 'bold'
                           }}
                       />

                       {/* ИСПРАВЛЕНИЕ 4: Безопасный плюс */}
                       <button className="circle-btn" onClick={() => setAmount(a => Math.min(1000, (Number(a) || 1) + 1))}>+</button>
                     </div>
                  </div>

                  <div style={{ marginBottom: '50px' }}>
                     <h2 style={{ fontSize: '1.5rem', color: '#fff', marginBottom: '10px' }}>Почати з номера:</h2>
                     <input
                        type="number"
                        inputMode="numeric"
                        pattern="[0-9]*"
                        min="1"
                        max="1000"
                        value={startFrom}
                        onChange={(e) => {
                            const val = e.target.value;
                            if (val === '') setStartFrom('');
                            else setStartFrom(Math.min(1000, Number(val)));
                        }}
                        onBlur={() => {
                            if (startFrom === '' || Number(startFrom) < 1) setStartFrom(1);
                        }}
                        style={{ fontSize: '2.5rem', padding: '10px', width: '150px', textAlign: 'center', borderRadius: '10px', border: 'none', backgroundColor: '#222', color: '#fff' }}
                     />
                  </div>

                  <button className="print-btn" onClick={handlePrint} style={{ marginBottom: '20px' }}>РОЗДРУКУВАТИ</button>

                  <div>
                    <button
                      style={{ padding: '15px 40px', fontSize: '1.2rem', backgroundColor: '#333', color: '#fff', border: 'none', borderRadius: '10px', cursor: 'pointer' }}
                      onClick={() => { setCurrentStep('ROLE_SELECT'); setRole(null); setStartFrom(1); setAmount(1); }}
                    >
                      Назад до вибору ролі
                    </button>
                  </div>
                </div>
              )}

            {currentStep === 'PRINTING' && (
                <div className="screen">
                    <div className="status-huge-text" style={{color: '#ffb300'}}>Печатается...</div>
                </div>
            )}

            {currentStep === 'RESULT' && (
                <div className="screen">
                    <div className="status-huge-text"
                         style={{color: statusMessage === 'Готово!' ? '#4caf50' : '#f44336'}}>{statusMessage}</div>
                </div>
            )}
        </div>
    );
}