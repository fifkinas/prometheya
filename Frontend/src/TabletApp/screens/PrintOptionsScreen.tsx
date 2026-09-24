import type { useTabletCore } from '@/TabletApp/useTabletCore';
import { ROLE_TRANSLATIONS } from '@/lib/roles';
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
            <h1 className="mb-3 text-center text-3xl sm:text-5xl font-semibold text-ink">
                Параметри друку
            </h1>

            {/* Which series is about to come off the roll. Since «Р-13» the
                tablet answers that from the post and opens here directly, so
                the screen has to SAY the answer — a person who never chose it
                would otherwise find out from the sticker. */}
            <p className="mb-8 sm:mb-12 m-0 text-center text-xl sm:text-2xl text-ink-muted">
                Наклейки: {state.role ? ROLE_TRANSLATIONS[state.role] : 'не обрано'}
            </p>

            <div className="mb-10 flex w-full flex-col items-center gap-5">
                <label
                    htmlFor="print-amount"
                    className="text-xl sm:text-2xl font-semibold text-ink-muted"
                >
                    Кількість наліпок
                </label>
                {/* Two 80px steppers plus a 180px field plus 40px of gaps needed
                    380px — more than a phone has. */}
                <div className="flex w-full items-center justify-center gap-3 sm:gap-5">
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

            <div className="mb-12 flex w-full flex-col items-center gap-5">
                <label
                    htmlFor="print-start"
                    className="text-xl sm:text-2xl font-semibold text-ink-muted"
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
                Змінити роль
            </button>
        </form>
    );
}
