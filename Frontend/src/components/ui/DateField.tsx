import { useEffect, useId, useRef, useState } from 'react';
import { CalendarDays } from 'lucide-react';

import { todayKyivISO } from '@/lib/date';
import { dayText, readDay, typeDay, UNREADABLE_DAY } from '@/lib/dayText';

export interface DateFieldProps {
    /** ISO `yyyy-mm-dd`, or null for an empty field. */
    value: string | null;
    onChange: (iso: string | null) => void;
    /** Told false while the text cannot be read, true once it can (or is empty). */
    onValidityChange?: ((valid: boolean) => void) | undefined;
    /** Passed to the browser's picker and used for the year of «дд.мм» only — no past-date verdict. */
    min?: string | undefined;
    id?: string;
    label?: string;
    hint?: string | undefined;
    /** The owner's error (a server refusal); the field's own «unreadable» error wins over it. */
    error?: string | undefined;
    onBlur?: (() => void) | undefined;
    /** Overrides for a form whose labels and notes sit above the primitive's 11/12 px. */
    labelClassName?: string;
    noteClassName?: string;
    inputSize?: 'sm' | 'md';
}

const SIZES = {
    sm: 'min-h-11 pl-4 pr-12 py-2.5 text-sm rounded-md md:min-h-0',
    md: 'pl-5 pr-14 py-3.5 text-base rounded-md',
};

const canPick = (): boolean =>
    typeof HTMLInputElement !== 'undefined' &&
    typeof (HTMLInputElement.prototype as { showPicker?: unknown }).showPicker === 'function';

/**
 * A date the panel writes as «дд.мм.рррр» in every browser (P-167 D14).
 *
 * The browser's own date field speaks the browser's interface language —
 * `mm/dd/yyyy` in an English Chrome — while the panel's sentences say «10.12»;
 * a term read the other way round is a wrong order in the queue. So the text
 * is the panel's: the dots placed as the digits come, three shapes read on
 * leaving or on Enter, an unreadable text named at the field. The browser
 * still lends its calendar: a hidden `<input type="date">` anchored at the
 * button, opened by `showPicker()` — a picked day cannot be misread, whatever
 * language the month names are in. Where `showPicker` is missing the button is
 * not drawn and the field still types.
 */
export function DateField({
    value,
    onChange,
    onValidityChange,
    min,
    id,
    label,
    hint,
    error,
    onBlur,
    labelClassName = 'pl-2 overline',
    noteClassName = 'pl-2 text-xs',
    inputSize = 'md',
}: DateFieldProps) {
    const generatedId = useId();
    const inputId = id || generatedId;
    const noteId = `${inputId}-note`;
    const picker = useRef<HTMLInputElement>(null);
    const [text, setText] = useState(() => dayText(value));
    const [unreadable, setUnreadable] = useState(false);
    const [shown, setShown] = useState(value);
    const pickable = canPick();

    // A new value from outside (the offered term, a restored draft, a repeated
    // order) redraws the text and clears the field's own error.
    if (value !== shown) {
        setShown(value);
        setText(dayText(value));
        setUnreadable(false);
    }

    const validity = useRef(onValidityChange);
    useEffect(() => {
        validity.current = onValidityChange;
    }, [onValidityChange]);
    const first = useRef(true);
    useEffect(() => {
        if (first.current) {
            first.current = false;
            return;
        }
        validity.current?.(!unreadable);
    }, [unreadable]);

    const read = () => {
        const reading = readDay(text, todayKyivISO(), min);
        if (reading.kind === 'unreadable') {
            setUnreadable(true);
            return;
        }
        setUnreadable(false);
        const iso = reading.kind === 'day' ? reading.iso : null;
        setText(dayText(iso));
        if (iso !== value) onChange(iso);
    };

    const ownError = unreadable ? UNREADABLE_DAY : undefined;
    const shownError = ownError ?? error;

    return (
        <div className="flex w-full min-w-0 flex-col gap-2">
            {label && (
                <label htmlFor={inputId} className={labelClassName}>
                    {label}
                </label>
            )}
            <div className="relative">
                <input
                    id={inputId}
                    type="text"
                    inputMode="numeric"
                    autoComplete="off"
                    placeholder="дд.мм.рррр"
                    value={text}
                    aria-invalid={shownError ? true : undefined}
                    aria-describedby={shownError || hint ? noteId : undefined}
                    onChange={(e) => {
                        const after = e.target.value;
                        const caret = e.target.selectionStart ?? after.length;
                        setText(typeDay(text, after, caret >= after.length));
                    }}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter') read();
                    }}
                    onBlur={() => {
                        read();
                        onBlur?.();
                    }}
                    className={[
                        'w-full border bg-surface-raised text-ink tabular-nums transition-colors',
                        'placeholder:text-ink-subtle',
                        SIZES[inputSize],
                        shownError ? 'border-danger' : 'border-line focus:border-accent',
                    ].join(' ')}
                />
                {pickable && (
                    <>
                        <button
                            type="button"
                            aria-label="Обрати дату в календарі"
                            onClick={() => {
                                const box = picker.current;
                                if (!box) return;
                                box.value = value ?? '';
                                try {
                                    box.showPicker();
                                } catch {
                                    // A browser that refuses the picker here leaves the field to typing.
                                }
                            }}
                            className="absolute inset-y-0 right-0 flex min-h-11 w-11 items-center justify-center rounded-r-md text-ink-muted hover:text-ink focus-visible:text-ink"
                        >
                            <CalendarDays size={18} aria-hidden="true" />
                        </button>
                        <input
                            ref={picker}
                            type="date"
                            tabIndex={-1}
                            aria-hidden="true"
                            min={min}
                            defaultValue={value ?? ''}
                            onChange={(e) => {
                                const iso = e.target.value || null;
                                setText(dayText(iso));
                                setUnreadable(false);
                                if (iso !== value) onChange(iso);
                            }}
                            className="pointer-events-none absolute right-0 bottom-0 h-px w-11 opacity-0"
                        />
                    </>
                )}
            </div>
            {shownError ? (
                <p
                    id={noteId}
                    role="alert"
                    className={`m-0 font-semibold text-danger ${noteClassName}`}
                >
                    {shownError}
                </p>
            ) : hint ? (
                <p id={noteId} className={`m-0 text-ink-subtle ${noteClassName}`}>
                    {hint}
                </p>
            ) : null}
        </div>
    );
}
