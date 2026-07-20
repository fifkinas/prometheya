import { QRCodeSVG } from 'qrcode.react';
import { useTabletCore } from '@/TabletApp/useTabletCore';
import '@/TabletApp/TabletApp.scss';

import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';

// Выносим константу, чтобы не вычислять в рендере
const FRONTEND_URL = `${location.protocol}//${location.host}`;

export default function TabletApp() {
    const { state, actions } = useTabletCore();

    return (
        <div className="app-container">

            {/* ==================================== */}
            {/* УГЛОВЫЕ КНОПКИ НАВИГАЦИИ            */}
            {/* ==================================== */}
            {state.viewMode === 'main' && state.currentStep === 'QR_SCAN' && state.isConnected && (
                <>
                    <button className="nav-top-right-btn battery-link" onClick={() => actions.setViewMode('battery')}>
                        Батареї →
                    </button>
                    <button className="nav-top-left-btn" onClick={() => actions.setViewMode('foreman_login')}>
                        Панель бригадира
                    </button>
                </>
            )}

            {state.viewMode === 'battery' && state.currentStep === 'QR_SCAN' && (
                <button className="nav-top-right-btn back-link" onClick={() => actions.setViewMode('main')}>
                    ← До QR-коду
                </button>
            )}

            {/* ==================================== */}
            {/* ГЛАВНЫЙ ЭКРАН (QR)                   */}
            {/* ==================================== */}
            {state.viewMode === 'main' && state.currentStep === 'QR_SCAN' && (
                <div className="screen">
                    {state.isConnected ? (
                        <>
                            <div className="qr-wrapper">
                                {/* 🔥 ЗМІНЕНО ПОСИЛАННЯ В QR-КОДІ: тепер веде на головну сторінку */}
                                <QRCodeSVG value={`${FRONTEND_URL}/?session=${state.wsSessionId}`} size={320} />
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
            {/* МОДУЛИ БРИГАДИРА                     */}
            {/* ==================================== */}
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
                    workersList={[]} // Оптимизация: Дашборд загрузит их сам
                    activeOrders={[]}
                    onLogout={() => {
                        actions.setViewMode('main');
                        actions.setForemanCode('');
                    }}
                />
            )}

            {/* ==================================== */}
            {/* ЭКРАН БАТАРЕЙ                        */}
            {/* ==================================== */}
            {state.viewMode === 'battery' && state.currentStep === 'QR_SCAN' && (
                <div className="screen battery-screen">
                    <h1 className="screen-title">Друк батарей</h1>

                    <div className="role-grid battery-grid">
                        <button className={`role-square ${state.batteryType === '6s3p' ? 'role-solder' : 'inactive-square'}`}
                                onClick={() => actions.setBatteryType('6s3p')}>
                            6S3P
                        </button>
                        <button className={`role-square ${state.batteryType === '3s9p' ? 'role-welder' : 'inactive-square'}`}
                                onClick={() => actions.setBatteryType('3s9p')}>
                            3S9P
                        </button>
                    </div>

                    <div className="battery-controls-wrapper">
                        <div className="print-settings-group">
                            <div className="settings-label">Дата (Місяць / Рік)</div>
                            <div className="date-selects">
                                <select className="kiosk-input" value={state.selectedMonth} onChange={(e) => actions.setSelectedMonth(e.target.value)}>
                                    {Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, '0')).map(m => <option key={m} value={m}>{m}</option>)}
                                </select>
                                <select className="kiosk-input" value={state.selectedYear} onChange={(e) => actions.setSelectedYear(e.target.value)}>
                                    {Array.from({ length: 6 }, (_, i) => String(2025 + i)).map(y => <option key={y} value={y}>{y}</option>)}
                                </select>
                            </div>
                        </div>

                        <div className="print-settings-group mt-20">
                            <div className="settings-label">Кількість (шт):</div>
                            <div className="amount-controls">
                                <button className="circle-btn-large" onClick={() => actions.setBatteryAmount(a => String(Math.max(1, (parseInt(a)||1)-1)))}>-</button>
                                <input
                                    className="kiosk-input"
                                    type="tel"
                                    inputMode="numeric"
                                    value={state.batteryAmount}
                                    onChange={(e) => actions.handleNumberInput(e.target.value, actions.setBatteryAmount)}
                                    onBlur={() => {if(!state.batteryAmount) actions.setBatteryAmount('1');}}
                                />
                                <button className="circle-btn-large" onClick={() => actions.setBatteryAmount(a => String(Math.min(1000, (parseInt(a)||1)+1)))}>+</button>
                            </div>
                        </div>
                    </div>

                    <button className="btn-primary mt-30" onClick={actions.handleBatteryPrint}>
                        ДРУКУВАТИ БАТАРЕЇ
                    </button>
                </div>
            )}

            {/* ==================================== */}
            {/* ЭКРАНЫ ДЛЯ ЛЮДЕЙ (ПАЙЩИК / СВАРЩИК)  */}
            {/* ==================================== */}
            {state.viewMode === 'main' && state.currentStep === 'ROLE_SELECT' && (
                <div className="screen">
                    <h1 className="screen-title">
                        {state.workerFullName ? `Хто ви сьогодні ${state.workerFullName}?` : 'Хто ви сьогодні?'}
                    </h1>
                    <div className="role-grid">
                        <button className="role-square role-solder" onClick={() => {
                            actions.setRole('solderer');
                            actions.setCurrentStep('AMOUNT_SELECT');
                        }}>
                            Пайщик
                        </button>
                        <button className="role-square role-welder" onClick={() => {
                            actions.setRole('welder');
                            actions.setCurrentStep('AMOUNT_SELECT');
                        }}>
                            Зварщик
                        </button>
                    </div>

                    <button className="btn-secondary" onClick={actions.resetToStart}>
                        Назад до QR
                    </button>
                </div>
            )}

            {state.viewMode === 'main' && state.currentStep === 'AMOUNT_SELECT' && (
                <div className="screen">
                    <h1 className="screen-title">Параметри друку</h1>

                    <div className="print-settings-group">
                        <h2 className="settings-label">Кількість наліпок:</h2>
                        <div className="amount-controls">
                            <button className="circle-btn-large" onClick={() => actions.setAmount(a => String(Math.max(1, (parseInt(a) || 1) - 1)))}>-</button>
                            <input
                                className="kiosk-input"
                                type="tel"
                                inputMode="numeric"
                                value={state.amount}
                                onChange={(e) => actions.handleNumberInput(e.target.value, actions.setAmount)}
                                onBlur={() => { if (state.amount === '' || parseInt(state.amount) < 1) actions.setAmount('1'); }}
                                autoFocus
                            />
                            <button className="circle-btn-large" onClick={() => actions.setAmount(a => String(Math.min(1000, (parseInt(a) || 1) + 1)))}>+</button>
                        </div>
                    </div>

                    <div className="print-settings-group mb-30">
                        <h2 className="settings-label">Почати з номера:</h2>
                        <input
                            className="kiosk-input kiosk-input-small"
                            type="tel"
                            inputMode="numeric"
                            value={state.startFrom}
                            onChange={(e) => actions.handleNumberInput(e.target.value, actions.setStartFrom)}
                            onBlur={() => { if (state.startFrom === '' || parseInt(state.startFrom) < 1) actions.setStartFrom('1'); }}
                        />
                    </div>

                    <button className="btn-primary" onClick={actions.handlePrint}>
                        РОЗДРУКУВАТИ
                    </button>

                    <button className="btn-secondary" onClick={() => { actions.setCurrentStep('ROLE_SELECT'); actions.setRole(null); actions.setStartFrom('1'); actions.setAmount('1'); }}>
                        Назад до вибору ролі
                    </button>
                </div>
            )}

            {/* ==================================== */}
            {/* ЭКРАНЫ РЕЗУЛЬТАТА И ОЖИДАНИЯ         */}
            {/* ==================================== */}
            {state.currentStep === 'PRINTING' && (
                <div className="screen">
                    <div className="status-huge-text processing">{state.statusMessage || 'Печатается...'}</div>
                </div>
            )}

            {state.currentStep === 'RESULT' && (
                <div className="screen">
                    <div className={`status-huge-text ${state.statusMessage === 'Готово!' ? 'success' : 'error'}`}>
                        {state.statusMessage}
                    </div>
                </div>
            )}
        </div>
    );
}