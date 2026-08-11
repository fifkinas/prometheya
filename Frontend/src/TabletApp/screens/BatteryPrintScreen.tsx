import type { useTabletCore } from '@/TabletApp/useTabletCore';
import { KIOSK_INPUT, ROUND_BUTTON, PRIMARY, SQUARE_BASE } from './kioskStyles';

type TabletCore = ReturnType<typeof useTabletCore>;

interface BatteryPrintScreenProps {
    state: TabletCore['state'];
    actions: TabletCore['actions'];
}

/** Battery-label printing: type, date code and quantity. */
export default function BatteryPrintScreen({ state, actions }: BatteryPrintScreenProps) {
    return (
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
                            {Array.from({ length: 6 }, (_, i) => String(2025 + i)).map((y) => (
                                <option key={y} value={y}>
                                    {y}
                                </option>
                            ))}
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
                                actions.handleNumberInput(e.target.value, actions.setBatteryAmount)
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
    );
}
