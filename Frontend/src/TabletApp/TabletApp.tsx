import { QRCodeSVG } from 'qrcode.react';
import { useTabletCore } from '@/TabletApp/useTabletCore';

import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';

/**
 * The wall kiosk.
 *
 * Rebuilt for Phase 5 onto semantic tokens: TabletApp.scss is gone, and with
 * it a global `body,html,#root { background-color: … !important }` that
 * followed the user onto every other screen in the SPA and pinned it dark.
 *
 * Sizing here is deliberately larger than anywhere else — this screen is read
 * from across an aisle and pressed with a work glove.
 */

const FRONTEND_URL = `${location.protocol}//${location.host}`;

const NAV_BUTTON =
    'absolute top-6 z-50 rounded-2xl border-2 border-line-strong bg-surface px-8 py-4 text-xl font-bold uppercase text-ink transition-colors hover:border-accent hover:text-accent-text active:scale-[0.96]';

const KIOSK_INPUT =
    'w-[180px] rounded-2xl border-2 border-line-strong bg-surface px-3 py-4 text-center text-6xl font-extrabold tabular-nums text-ink caret-accent transition-colors focus:border-accent';

const ROUND_BUTTON =
    'h-20 w-20 shrink-0 rounded-full border-2 border-line-strong bg-surface text-4xl font-black text-ink transition-colors hover:border-accent hover:text-accent-text active:scale-95';

const PRIMARY =
    'w-full max-w-[400px] rounded-2xl bg-accent px-6 py-6 text-2xl font-black uppercase tracking-widest text-on-accent transition-colors hover:bg-accent-hover active:scale-[0.97] disabled:opacity-50';

const SECONDARY =
    'w-full max-w-[400px] rounded-2xl border-2 border-line-strong bg-surface px-6 py-5 text-xl font-bold uppercase tracking-wide text-ink-muted transition-colors hover:border-accent hover:text-accent-text active:scale-[0.97]';

const SQUARE_BASE =
    'flex flex-1 items-center justify-center rounded-3xl border-2 text-4xl font-black uppercase transition-transform active:scale-95';

export default function TabletApp() {
    const { state, actions } = useTabletCore();

    return (
        <div className="flex min-h-screen w-full select-none flex-col items-center justify-center bg-canvas p-5">
            {/* Corner navigation. The foreman-panel button is gone by owner
                request: the kiosk main screen shows the QR code; foremen use
                /foreman-dashboard. ForemanLogin below stays reachable through
                the battery-print 401 recovery path only. */}
            {state.viewMode === 'main' && state.currentStep === 'QR_SCAN' && state.isConnected && (
                <button
                    className={`${NAV_BUTTON} right-6 border-accent bg-accent text-on-accent hover:bg-accent-hover hover:text-on-accent`}
                    onClick={() => actions.setViewMode('battery')}
                >
                    Батареї →
                </button>
            )}

            {state.viewMode === 'battery' && state.currentStep === 'QR_SCAN' && (
                <button
                    className={`${NAV_BUTTON} right-6`}
                    onClick={() => actions.setViewMode('main')}
                >
                    ← До QR-коду
                </button>
            )}

            {/* Main screen (QR) */}
            {state.viewMode === 'main' && state.currentStep === 'QR_SCAN' && (
                <div className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10">
                    {state.isConnected ? (
                        <>
                            {/* The white background here is not a theme choice but a scanner
                                requirement: a QR code only reads dark-on-light. */}
                            <div className="mb-10 rounded-3xl bg-white p-8 shadow-2xl">
                                <QRCodeSVG
                                    value={`${FRONTEND_URL}/?session=${state.wsSessionId}`}
                                    size={320}
                                />
                            </div>
                            <h2 className="text-center text-4xl font-bold tracking-wide text-ink-muted">
                                Відскануйте QR-код з телефона
                            </h2>
                        </>
                    ) : (
                        <div className="animate-pulse text-center text-6xl font-black uppercase tracking-widest text-danger">
                            Очікування сервера…
                        </div>
                    )}
                </div>
            )}

            {/* Foreman modules */}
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
                    onLogout={() => {
                        actions.setViewMode('main');
                        actions.setForemanCode('');
                    }}
                />
            )}

            {/* Battery screen */}
            {state.viewMode === 'battery' && state.currentStep === 'QR_SCAN' && (
                <div className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10">
                    <h1 className="mb-10 text-center text-5xl font-black uppercase tracking-wider text-ink">
                        Друк батарей
                    </h1>

                    <div className="mb-10 flex w-full justify-center gap-6">
                        {(['6s3p', '3s9p'] as const).map((type) => (
                            <button
                                key={type}
                                aria-pressed={state.batteryType === type}
                                className={`${SQUARE_BASE} h-[120px] ${
                                    state.batteryType === type
                                        ? 'border-accent bg-accent text-on-accent'
                                        : 'border-line-strong bg-surface text-ink-muted'
                                }`}
                                onClick={() => actions.setBatteryType(type)}
                            >
                                {type.toUpperCase()}
                            </button>
                        ))}
                    </div>

                    <div className="mb-10 flex w-full flex-col items-end justify-center gap-10 sm:flex-row">
                        <div className="flex flex-col items-center gap-4">
                            <span className="text-xl font-bold uppercase tracking-wide text-ink-muted">
                                Дата (місяць / рік)
                            </span>
                            <div className="flex gap-4">
                                <select
                                    aria-label="Місяць"
                                    className={`${KIOSK_INPUT} w-auto min-w-[110px] px-5 py-4 text-4xl`}
                                    value={state.selectedMonth}
                                    onChange={(e) => actions.setSelectedMonth(e.target.value)}
                                >
                                    {Array.from({ length: 12 }, (_, i) =>
                                        String(i + 1).padStart(2, '0'),
                                    ).map((m) => (
                                        <option key={m} value={m}>
                                            {m}
                                        </option>
                                    ))}
                                </select>
                                <select
                                    aria-label="Рік"
                                    className={`${KIOSK_INPUT} w-auto min-w-[110px] px-5 py-4 text-4xl`}
                                    value={state.selectedYear}
                                    onChange={(e) => actions.setSelectedYear(e.target.value)}
                                >
                                    {Array.from({ length: 6 }, (_, i) => String(2025 + i)).map(
                                        (y) => (
                                            <option key={y} value={y}>
                                                {y}
                                            </option>
                                        ),
                                    )}
                                </select>
                            </div>
                        </div>

                        <div className="flex flex-col items-center gap-4">
                            <span className="text-xl font-bold uppercase tracking-wide text-ink-muted">
                                Кількість (шт)
                            </span>
                            <div className="flex items-center gap-4">
                                <button
                                    aria-label="Зменшити кількість"
                                    className={ROUND_BUTTON}
                                    onClick={() =>
                                        actions.setBatteryAmount((a) =>
                                            String(Math.max(1, (parseInt(a) || 1) - 1)),
                                        )
                                    }
                                >
                                    −
                                </button>
                                <input
                                    aria-label="Кількість етикеток батарей"
                                    className={KIOSK_INPUT}
                                    type="tel"
                                    inputMode="numeric"
                                    value={state.batteryAmount}
                                    onChange={(e) =>
                                        actions.handleNumberInput(
                                            e.target.value,
                                            actions.setBatteryAmount,
                                        )
                                    }
                                    onBlur={() => {
                                        if (!state.batteryAmount) actions.setBatteryAmount('1');
                                    }}
                                />
                                <button
                                    aria-label="Збільшити кількість"
                                    className={ROUND_BUTTON}
                                    onClick={() =>
                                        actions.setBatteryAmount((a) =>
                                            String(Math.min(1000, (parseInt(a) || 1) + 1)),
                                        )
                                    }
                                >
                                    +
                                </button>
                            </div>
                        </div>
                    </div>

                    <button className={PRIMARY} onClick={actions.handleBatteryPrint}>
                        Друкувати батареї
                    </button>
                </div>
            )}

            {/* Role selection */}
            {state.viewMode === 'main' && state.currentStep === 'ROLE_SELECT' && (
                <div className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10">
                    <h1 className="mb-14 text-center text-5xl font-black uppercase tracking-wider text-ink">
                        {state.workerFullName
                            ? `Хто ви сьогодні, ${state.workerFullName}?`
                            : 'Хто ви сьогодні?'}
                    </h1>

                    <div className="mb-14 flex w-full justify-center gap-8">
                        <button
                            className={`${SQUARE_BASE} aspect-square max-w-[300px] border-accent bg-accent text-on-accent`}
                            onClick={() => {
                                actions.setRole('solderer');
                                actions.setCurrentStep('AMOUNT_INPUT');
                            }}
                        >
                            Пайщик
                        </button>
                        <button
                            className={`${SQUARE_BASE} aspect-square max-w-[300px] border-accent bg-surface text-accent-text`}
                            onClick={() => {
                                actions.setRole('welder');
                                actions.setCurrentStep('AMOUNT_INPUT');
                            }}
                        >
                            Зварщик
                        </button>
                    </div>

                    <button className={SECONDARY} onClick={actions.resetToStart}>
                        Назад до QR
                    </button>
                </div>
            )}

            {/* Print options */}
            {state.viewMode === 'main' && state.currentStep === 'AMOUNT_INPUT' && (
                <form
                    className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10"
                    onSubmit={(e) => {
                        e.preventDefault();
                        actions.handlePrint();
                    }}
                >
                    <h1 className="mb-12 text-center text-5xl font-black uppercase tracking-wider text-ink">
                        Параметри друку
                    </h1>

                    <div className="mb-10 flex flex-col items-center gap-5">
                        <label
                            htmlFor="print-amount"
                            className="text-2xl font-bold uppercase tracking-wide text-ink-muted"
                        >
                            Кількість наліпок
                        </label>
                        <div className="flex items-center gap-5">
                            <button
                                type="button"
                                aria-label="Зменшити кількість"
                                className={ROUND_BUTTON}
                                onClick={() =>
                                    actions.setAmount((a) =>
                                        String(Math.max(1, (parseInt(a) || 1) - 1)),
                                    )
                                }
                            >
                                −
                            </button>
                            <input
                                id="print-amount"
                                className={KIOSK_INPUT}
                                type="tel"
                                inputMode="numeric"
                                value={state.amount}
                                onChange={(e) =>
                                    actions.handleNumberInput(e.target.value, actions.setAmount)
                                }
                                onBlur={() => {
                                    if (state.amount === '' || parseInt(state.amount) < 1)
                                        actions.setAmount('1');
                                }}
                                autoFocus
                            />
                            <button
                                type="button"
                                aria-label="Збільшити кількість"
                                className={ROUND_BUTTON}
                                onClick={() =>
                                    actions.setAmount((a) =>
                                        String(Math.min(1000, (parseInt(a) || 1) + 1)),
                                    )
                                }
                            >
                                +
                            </button>
                        </div>
                    </div>

                    <div className="mb-12 flex flex-col items-center gap-5">
                        <label
                            htmlFor="print-start"
                            className="text-2xl font-bold uppercase tracking-wide text-ink-muted"
                        >
                            Почати з номера
                        </label>
                        <input
                            id="print-start"
                            className={KIOSK_INPUT}
                            type="tel"
                            inputMode="numeric"
                            value={state.startFrom}
                            onChange={(e) =>
                                actions.handleNumberInput(e.target.value, actions.setStartFrom)
                            }
                            onBlur={() => {
                                if (state.startFrom === '' || parseInt(state.startFrom) < 1)
                                    actions.setStartFrom('1');
                            }}
                        />
                    </div>

                    <button type="submit" className={`${PRIMARY} mb-5`}>
                        Роздрукувати
                    </button>

                    <button
                        type="button"
                        className={SECONDARY}
                        onClick={() => {
                            actions.setCurrentStep('ROLE_SELECT');
                            actions.setRole(null);
                            actions.setStartFrom('1');
                            actions.setAmount('1');
                        }}
                    >
                        Назад до вибору ролі
                    </button>
                </form>
            )}

            {/* Intermediate screens. aria-live: the worker is looking at the printer,
                not at the tablet -- the state has to be spoken, not only shown. */}
            {state.currentStep === 'PRINTING' && (
                <div className="flex w-full max-w-[800px] flex-col items-center px-5 py-10">
                    <div
                        aria-live="polite"
                        className="animate-pulse text-center text-6xl font-black uppercase tracking-widest text-accent-text"
                    >
                        {state.statusMessage || 'Друкуємо…'}
                    </div>
                </div>
            )}

            {state.currentStep === 'RESULT' && (
                <div className="flex w-full max-w-[800px] flex-col items-center px-5 py-10">
                    <div
                        aria-live="assertive"
                        className={`text-center text-6xl font-black uppercase tracking-widest ${
                            state.statusMessage === 'Готово!' ? 'text-success' : 'text-danger'
                        }`}
                    >
                        {state.statusMessage}
                    </div>
                </div>
            )}
        </div>
    );
}
