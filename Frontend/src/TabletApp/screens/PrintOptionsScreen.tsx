import type { useTabletCore } from '@/TabletApp/useTabletCore';
import { ROLE_TRANSLATIONS } from '@/lib/roles';
import { KIOSK_INPUT, ROUND_BUTTON, PRIMARY, SECONDARY } from './kioskStyles';

type TabletCore = ReturnType<typeof useTabletCore>;

interface PrintOptionsScreenProps {
    state: TabletCore['state'];
    actions: TabletCore['actions'];
}

/**
 * Quantity and starting number for the worker's label print.
 *
 * On a landscape screen the two fields stand side by side and so do the two
 * buttons («СК-17»): stacked, the screen was taller than a 1024×768 panel.
 */
export default function PrintOptionsScreen({ state, actions }: PrintOptionsScreenProps) {
    return (
        <form
            className="flex w-full max-w-[1200px] animate-rise flex-col items-center gap-[4vmin]"
            onSubmit={(e) => {
                e.preventDefault();
                actions.handlePrint();
            }}
        >
            <div className="flex flex-col items-center gap-[1.5vmin]">
                <h1 className="text-center text-st-title font-semibold text-ink">
                    Параметри друку
                </h1>

                {/* Which series is about to come off the roll. Since «Р-13» the
                tablet answers that from the post and opens here directly, so
                the screen has to SAY the answer — a person who never chose it
                would otherwise find out from the sticker. */}
                <p className="m-0 text-center text-st-header text-ink-muted">
                    Наклейки: {state.role ? ROLE_TRANSLATIONS[state.role] : 'не обрано'}
                </p>
            </div>

            <div className="flex w-full flex-col items-center gap-[4vmin] landscape:flex-row landscape:items-start landscape:justify-center landscape:gap-[6vmin]">
                <div className="flex min-w-0 flex-col items-center gap-[2vmin]">
                    <label
                        htmlFor="print-amount"
                        className="text-st-header font-semibold text-ink-muted"
                    >
                        Кількість наліпок
                    </label>
                    {/* Two 80px steppers plus a 180px field plus 40px of gaps needed
                    380px — more than a phone has. */}
                    <div className="flex w-full items-center justify-center gap-[2vmin]">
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

                <div className="flex w-full min-w-0 flex-col items-center gap-[2vmin] landscape:w-auto">
                    <label
                        htmlFor="print-start"
                        className="text-st-header font-semibold text-ink-muted"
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
            </div>

            <div className="flex w-full flex-col items-center gap-[2vmin] landscape:flex-row landscape:justify-center landscape:gap-[3vmin]">
                <button type="submit" className={PRIMARY}>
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
            </div>
        </form>
    );
}
