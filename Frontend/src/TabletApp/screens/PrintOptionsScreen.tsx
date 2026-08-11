import type { useTabletCore } from '@/TabletApp/useTabletCore';
import { KIOSK_INPUT, ROUND_BUTTON, PRIMARY, SECONDARY } from './kioskStyles';

type TabletCore = ReturnType<typeof useTabletCore>;

interface PrintOptionsScreenProps {
    state: TabletCore['state'];
    actions: TabletCore['actions'];
}

/** Quantity and starting number for the worker's label print. */
export default function PrintOptionsScreen({ state, actions }: PrintOptionsScreenProps) {
    return (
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
                            actions.setAmount((a) => String(Math.max(1, (parseInt(a) || 1) - 1)))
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
                            actions.setAmount((a) => String(Math.min(1000, (parseInt(a) || 1) + 1)))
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
    );
}
