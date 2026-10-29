interface PrintStatusScreenProps {
    step: 'PRINTING' | 'RESULT';
    statusMessage: string;
}

/**
 * Intermediate screens. aria-live: the worker is looking at the printer,
 * not at the tablet -- the state has to be spoken, not only shown.
 */
export default function PrintStatusScreen({ step, statusMessage }: PrintStatusScreenProps) {
    if (step === 'PRINTING') {
        return (
            <div className="flex w-full max-w-[1200px] flex-col items-center">
                <div
                    aria-live="polite"
                    className="animate-pulse text-center text-st-battery font-semibold text-accent-text"
                >
                    {statusMessage || 'Друкуємо…'}
                </div>
            </div>
        );
    }

    return (
        <div className="flex w-full max-w-[1200px] flex-col items-center">
            <div
                aria-live="assertive"
                className={`text-center text-st-battery font-semibold ${
                    statusMessage === 'Готово!' ? 'text-success' : 'text-danger'
                }`}
            >
                {statusMessage}
            </div>
        </div>
    );
}
