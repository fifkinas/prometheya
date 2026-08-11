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
            <div className="flex w-full max-w-[800px] flex-col items-center px-5 py-10">
                <div
                    aria-live="polite"
                    className="animate-pulse text-center text-6xl font-black uppercase tracking-widest text-accent-text"
                >
                    {statusMessage || 'Друкуємо…'}
                </div>
            </div>
        );
    }

    return (
        <div className="flex w-full max-w-[800px] flex-col items-center px-5 py-10">
            <div
                aria-live="assertive"
                className={`text-center text-6xl font-black uppercase tracking-widest ${
                    statusMessage === 'Готово!' ? 'text-success' : 'text-danger'
                }`}
            >
                {statusMessage}
            </div>
        </div>
    );
}
