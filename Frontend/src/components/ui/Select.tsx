import React, { forwardRef, useId } from 'react';

export interface SelectOption {
    value: string | number;
    label: string;
    disabled?: boolean;
}

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, 'size'> {
    label?: string;
    error?: string | undefined;
    hint?: string;
    options: SelectOption[];
    placeholder?: string;
    selectSize?: 'sm' | 'md' | 'lg';
}

const sizes = {
    sm: 'px-4 py-2.5 text-sm rounded-xl',
    md: 'px-5 py-3.5 text-base rounded-2xl',
    lg: 'px-6 py-4 text-[17px] rounded-[20px]',
};

export const Select = forwardRef<HTMLSelectElement, SelectProps>(
    (
        {
            label,
            error,
            hint,
            options,
            placeholder,
            selectSize = 'md',
            className = '',
            id,
            ...props
        },
        ref,
    ) => {
        const generatedId = useId();
        const selectId = id || generatedId;
        const errorId = `${selectId}-error`;
        const hintId = `${selectId}-hint`;

        return (
            <div className="flex w-full flex-col gap-2">
                {label && (
                    <label
                        htmlFor={selectId}
                        className="pl-2 text-xs font-black uppercase tracking-wider text-ink-muted"
                    >
                        {label}
                    </label>
                )}

                <div className="relative">
                    <select
                        ref={ref}
                        id={selectId}
                        aria-invalid={error ? true : undefined}
                        aria-describedby={error ? errorId : hint ? hintId : undefined}
                        className={[
                            'w-full appearance-none border bg-surface-raised text-ink transition-colors',
                            'disabled:cursor-not-allowed disabled:opacity-50',
                            sizes[selectSize],
                            error ? 'border-danger' : 'border-line focus:border-accent',
                            'pr-11',
                            className,
                        ].join(' ')}
                        {...props}
                    >
                        {placeholder && (
                            <option value="" disabled>
                                {placeholder}
                            </option>
                        )}
                        {options.map((o) => (
                            <option key={o.value} value={o.value} disabled={o.disabled}>
                                {o.label}
                            </option>
                        ))}
                    </select>

                    {/* A custom arrow: the native one stays light in the dark theme
                        and looks out of place. */}
                    <span
                        aria-hidden="true"
                        className="pointer-events-none absolute right-4 top-1/2 -translate-y-1/2 text-ink-subtle"
                    >
                        ▾
                    </span>
                </div>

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

Select.displayName = 'Select';
