import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import { CalendarDays } from 'lucide-react';

import { todayKyivISO } from '@/lib/date';
import { dayText, readDay, typeDay, UNREADABLE_DAY } from '@/lib/dayText';

export interface DateFieldProps {
    /** ISO `yyyy-mm-dd`, or null for an empty field. */
    value: string | null;
    onChange: (iso: string | null) => void;
    /** Told false while the text cannot be read, true once it can (or is empty). */
    onValidityChange?: ((valid: boolean) => void) | undefined;
    /** Passed to the browser's picker and used for the year of «дд.мм» only (with `max`) - no past-date verdict. */
    min?: string | undefined;
    /** Passed to the browser's picker only, as `min` is — a typed day past it is the caller's to judge. */
    max?: string | undefined;
    id?: string;
    label?: ReactNode;
    /** The field's name for a screen reader where no visible label is drawn (a filter bar). */
    'aria-label'?: string | undefined;
    disabled?: boolean | undefined;
    required?: boolean | undefined;
    /** «The field you were sent here to fill in» — the `Input` primitive's warning ring. */
    highlight?: boolean | undefined;
    hint?: string | undefined;
    /** The owner's error (a server refusal); the field's own «unreadable» error wins over it. */
    error?: string | undefined;
    onBlur?: (() => void) | undefined;
    /** Overrides for a form whose labels and notes sit above the primitive's 11/12 px. */
    labelClassName?: string;
    noteClassName?: string;
    inputSize?: 'sm' | 'md' | 'lg';
}

const SIZES = {
    sm: 'min-h-11 pl-4 pr-12 py-2.5 text-sm rounded-md md:min-h-0',
    md: 'pl-5 pr-14 py-3.5 text-base rounded-md',
    lg: 'pl-6 pr-14 py-4 text-lg rounded-lg',
};

/** A whole «дд.мм.рррр» — the moment the browser's own field reported its day too. */
const COMPLETE = /^\d{2}\.\d{2}\.\d{4}$/;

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
 *
 * Timing follows the native field it replaces: a day is reported the moment
 * its last digit makes a whole «дд.мм.рррр», and otherwise on leaving or
 * Enter. A caller may refuse a day (a filter that keeps an empty field or a
 * future day out): the value it keeps is drawn back into the text, as the
 * native field redrew its controlled value. `''` reads as an empty field, so a
 * caller that keeps an empty date as `''` can pass it straight through.
 */
export function DateField({
    value,
    onChange,
    onValidityChange,
    min,
    max,
    id,
    label,
    'aria-label': ariaLabel,
    disabled = false,
    required,
    highlight = false,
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
    const current = value || null;
    const [shown, setShown] = useState(current);
    const pickable = canPick() && !disabled;

    // A new value from outside (the offered term, a restored draft, a repeated
    // order) redraws the text and clears the field's own error.
    if (current !== shown) {
        setShown(current);
        setText(dayText(current));
        setUnreadable(false);
    }

    // The day last reported. The caller's answer lands in the same render (an
    // event batches both): a value other than the reported day means the caller
    // refused it, and the text goes back to the day it kept.
    const [reported, setReported] = useState<string | null | undefined>(undefined);
    if (reported !== undefined) {
        setReported(undefined);
        if (reported !== current) setText(dayText(current));
    }
    const report = (iso: string | null) => {
        if (iso === current) return;
        setReported(iso);
        onChange(iso);
    };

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
        const reading = readDay(text, todayKyivISO(), min, max);
        if (reading.kind === 'unreadable') {
            setUnreadable(true);
            return;
        }
        setUnreadable(false);
        const iso = reading.kind === 'day' ? reading.iso : null;
        setText(dayText(iso));
        report(iso);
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
                    aria-label={ariaLabel}
                    disabled={disabled}
                    required={required}
                    aria-invalid={shownError ? true : undefined}
                    aria-describedby={shownError || hint ? noteId : undefined}
                    onChange={(e) => {
                        const after = e.target.value;
                        const caret = e.target.selectionStart ?? after.length;
                        const next = typeDay(text, after, caret >= after.length);
                        setText(next);
                        if (COMPLETE.test(next)) {
                            const reading = readDay(next, todayKyivISO(), min, max);
                            if (reading.kind === 'day') {
                                setUnreadable(false);
                                report(reading.iso);
                            }
                        }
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
                        'placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:opacity-50',
                        SIZES[inputSize],
                        shownError
                            ? 'border-danger'
                            : highlight
                              ? 'border-warning ring-2 ring-warning/20 focus:border-accent'
                              : 'border-line focus:border-accent',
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
                                box.value = current ?? '';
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
                            max={max}
                            defaultValue={current ?? ''}
                            onChange={(e) => {
                                const iso = e.target.value || null;
                                setText(dayText(iso));
                                setUnreadable(false);
                                report(iso);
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
