import { useState, useEffect, useRef, useCallback } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import type { ServerMessage, AppStep, Role } from '../types.ts';
import './TabletApp.scss';

const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${wsProtocol}//${location.host}/ws`;
const FRONTEND_URL = `${location.protocol}//${location.host}`;

export default function TabletApp() {
	const [isConnected, setIsConnected] = useState<boolean>(false);
	const [wsSessionId, setWsSessionId] = useState<string>('loading');
	const [currentStep, setCurrentStep] = useState<AppStep>('QR_SCAN');
	const [statusMessage, setStatusMessage] = useState<string>('');
	const [workerId, setWorkerId] = useState<string>('');
	const [workerFullName, setWorkerFullName] = useState<string>('');
	const [role, setRole] = useState<Role>(null);

	// Храним числа как строки
	const [amount, setAmount] = useState<string>('1');
	const [startFrom, setStartFrom] = useState<string>('1');

	// Рефы для логики и таймеров
	const wsRef = useRef<WebSocket | null>(null);
	const inactivityTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
	const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
	const isUnmounted = useRef<boolean>(false);

	// Рефы для управления фокусом в киоск-браузере
	const amountInputRef = useRef<HTMLInputElement>(null);
	const startFromInputRef = useRef<HTMLInputElement>(null);

	const resetToStart = useCallback(() => {
		setCurrentStep('QR_SCAN');
		setWorkerId('');
		setRole(null);
		setAmount('1');
		setStartFrom('1');
		setStatusMessage('');
	}, []);

	const resetInactivityTimer = useCallback(() => {
		if (inactivityTimerRef.current) clearTimeout(inactivityTimerRef.current);
		if (currentStep !== 'QR_SCAN' && currentStep !== 'PRINTING' && currentStep !== 'RESULT') {
			inactivityTimerRef.current = setTimeout(resetToStart, 60000);
		}
	}, [currentStep, resetToStart]);

	useEffect(() => {
		// 1. Находим текущий viewport и запрещаем зум
		const viewportMeta = document.querySelector('meta[name="viewport"]');
		if (viewportMeta) {
			viewportMeta.setAttribute('content', 'width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no');
		}

		// 2. Создаем Apple-специфичные теги для полноэкранного режима
		const appleCapable = document.createElement('meta');
		appleCapable.name = 'apple-mobile-web-app-capable';
		appleCapable.content = 'yes';
		document.head.appendChild(appleCapable);

		const appleStatus = document.createElement('meta');
		appleStatus.name = 'apple-mobile-web-app-status-bar-style';
		appleStatus.content = 'black-translucent';
		document.head.appendChild(appleStatus);

		// 3. CLEANUP: Возвращаем всё как было, если мы уходим с этого экрана
		return () => {
			if (viewportMeta) {
				viewportMeta.setAttribute('content', 'width=device-width, initial-scale=1.0'); // Разрешаем зум обратно
			}
			document.head.removeChild(appleCapable);
			document.head.removeChild(appleStatus);
		};
	}, []);

	useEffect(() => {
		document.addEventListener('click', resetInactivityTimer);
		resetInactivityTimer();
		return () => document.removeEventListener('click', resetInactivityTimer);
	}, [resetInactivityTimer]);

	// ИСПРАВЛЕНИЕ: Автоматический вызов клавиатуры для киоска
	useEffect(() => {
		if (currentStep === 'AMOUNT_SELECT') {
			// Задержка в 300мс гарантирует, что DOM отрисовался и планшет готов принять фокус
			const timer = setTimeout(() => {
				amountInputRef.current?.focus();
			}, 300);
			return () => clearTimeout(timer);
		}
	}, [currentStep]);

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
					// ИСПРАВЛЕНИЕ: Очищаем старый таймер перед созданием нового
					if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
					reconnectTimerRef.current = setTimeout(connectWebSocket, 3000);
				}
			};

			ws.onerror = () => {
				ws.close();
			};
		};

		connectWebSocket();

		return () => {
			isUnmounted.current = true;
			if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
			wsRef.current?.close();
		};
	}, [resetToStart]);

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
			{currentStep === 'QR_SCAN' && (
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

			{currentStep === 'ROLE_SELECT' && (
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

			{currentStep === 'AMOUNT_SELECT' && (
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

			{currentStep === 'PRINTING' && (
				<div className="screen">
					<div className="status-huge-text processing">Печатается...</div>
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