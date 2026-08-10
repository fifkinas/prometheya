import React, { forwardRef, useId } from 'react';

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
    label?: string;
    error?: string | undefined;
    /** A hint under the field: format, example and so on. */
    hint?: string;
    inputSize?: 'sm' | 'md' | 'lg' | 'xl';
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
    ({ label, error, hint, inputSize = 'md', className = '', id, ...props }, ref) => {
        const generatedId = useId();
        const inputId = id || generatedId;
        const errorId = `${inputId}-error`;
        const hintId = `${inputId}-hint`;

        const sizes = {
            sm: 'px-4 py-2.5 text-sm rounded-xl',
            md: 'px-5 py-3.5 text-base rounded-2xl',
            lg: 'px-6 py-4 text-[17px] rounded-[20px]',
            xl: 'px-8 py-5 text-[19px] rounded-[24px]',
        };

        return (
            <div className="flex w-full flex-col gap-2">
                {label && (
                    <label
                        htmlFor={inputId}
                        className="pl-2 text-xs font-black uppercase tracking-wider text-ink-muted"
                    >
                        {label}
                    </label>
                )}

                <input
                    ref={ref}
                    id={inputId}
                    // aria-invalid + aria-describedby: without them a screen reader sees
                    // nothing but a red border, which is to say nothing at all.
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? errorId : hint ? hintId : undefined}
                    className={[
                        'w-full border bg-surface-raised text-ink transition-colors',
                        'placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:opacity-50',
                        sizes[inputSize],
                        error ? 'border-danger' : 'border-line focus:border-accent',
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
    },
);

Input.displayName = 'Input';
