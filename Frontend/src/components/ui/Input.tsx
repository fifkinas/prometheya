import React, { useId } from 'react';

// ComponentPropsWithRef: since React 19 `ref` is a regular prop, so the
// forwardRef wrapper is gone and the ref rides in through {...props}.
export interface InputProps extends React.ComponentPropsWithRef<'input'> {
    label?: string;
    error?: string | undefined;
    /** A hint under the field: format, example and so on. */
    hint?: string;
    /**
     * «This is the field you were sent here to fill in.»
     *
     * Not an error: nothing the person did is wrong, and the empty value is
     * the state the screen is asking them to change. Hence warning and not
     * danger, and hence it yields to `error` — a field that is both missing
     * and mistyped has a mistake to report first.
     */
    highlight?: boolean;
    inputSize?: 'sm' | 'md' | 'lg' | 'xl';
}

export function Input({
    label,
    error,
    hint,
    highlight = false,
    inputSize = 'md',
    className = '',
    id,
    ...props
}: InputProps) {
    const generatedId = useId();
    const inputId = id || generatedId;
    const errorId = `${inputId}-error`;
    const hintId = `${inputId}-hint`;

    const sizes = {
        // The compact field measured 38px, six short of what a finger needs.
        // Only below `md`: on a desktop form the density is the point, and
        // `sm` is what a screen full of fields is built out of.
        sm: 'min-h-11 px-4 py-2.5 text-sm rounded-md md:min-h-0',
        md: 'px-5 py-3.5 text-base rounded-md',
        lg: 'px-6 py-4 text-lg rounded-lg',
        xl: 'px-8 py-5 text-lg rounded-lg',
    };

    return (
        // min-w-0: the wrapper is often a flex item, and an <input>/<select>
        // carries an intrinsic width — from the `size` attribute or the widest
        // option — that would otherwise keep it from shrinking at all.
        <div className="flex w-full min-w-0 flex-col gap-2">
            {label && (
                <label htmlFor={inputId} className="pl-2 overline">
                    {label}
                </label>
            )}

            <input
                id={inputId}
                // aria-invalid + aria-describedby: without them a screen reader sees
                // nothing but a red border, which is to say nothing at all.
                aria-invalid={error ? true : undefined}
                aria-describedby={error ? errorId : hint ? hintId : undefined}
                className={[
                    'w-full border bg-surface-raised text-ink transition-colors',
                    'placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:opacity-50',
                    sizes[inputSize],
                    error
                        ? 'border-danger'
                        : highlight
                          ? 'border-warning ring-2 ring-warning/20 focus:border-accent'
                          : 'border-line focus:border-accent',
                    className,
                ].join(' ')}
                {...props}
            />

            {/* The error prop was accepted and coloured the border, but the text
                    itself was rendered NOWHERE -- the user saw a red field and had
                    no hint at all about what was wrong. */}
            {error ? (
                <p id={errorId} role="alert" className="pl-2 text-xs font-semibold text-danger">
                    {error}
                </p>
            ) : hint ? (
                <p id={hintId} className="pl-2 text-xs text-ink-subtle">
                    {hint}
                </p>
            ) : null}
        </div>
    );
}
