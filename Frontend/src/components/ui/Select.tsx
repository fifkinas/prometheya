import React, { useId } from 'react';

export interface SelectOption {
    value: string | number;
    label: string;
    disabled?: boolean;
}

// ComponentPropsWithRef: since React 19 `ref` is a regular prop, so the
// forwardRef wrapper is gone and the ref rides in through {...props}.
export interface SelectProps extends Omit<React.ComponentPropsWithRef<'select'>, 'size'> {
    label?: string;
    error?: string | undefined;
    hint?: string;
    /** See Input.highlight: «this is the field you were sent here to fill in». */
    highlight?: boolean;
    options: SelectOption[];
    placeholder?: string;
    selectSize?: 'sm' | 'md' | 'lg';
}

const sizes = {
    // The compact field measured 38px, six short of what a finger needs.
    // Only below `md`: on a desktop form the density is the point, and
    // `sm` is what a screen full of fields is built out of.
    sm: 'min-h-11 px-4 py-2.5 text-sm rounded-md md:min-h-0',
    md: 'px-5 py-3.5 text-base rounded-md',
    lg: 'px-6 py-4 text-lg rounded-lg',
};

export function Select({
    label,
    error,
    hint,
    highlight = false,
    options,
    placeholder,
    selectSize = 'md',
    className = '',
    id,
    ...props
}: SelectProps) {
    const generatedId = useId();
    const selectId = id || generatedId;
    const errorId = `${selectId}-error`;
    const hintId = `${selectId}-hint`;

    return (
        // min-w-0: the wrapper is often a flex item, and an <input>/<select>
        // carries an intrinsic width — from the `size` attribute or the widest
        // option — that would otherwise keep it from shrinking at all.
        <div className="flex w-full min-w-0 flex-col gap-2">
            {label && (
                <label htmlFor={selectId} className="pl-2 overline">
                    {label}
                </label>
            )}

            <div className="relative">
                <select
                    id={selectId}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? errorId : hint ? hintId : undefined}
                    className={[
                        'w-full appearance-none border bg-surface-raised text-ink transition-colors',
                        'disabled:cursor-not-allowed disabled:opacity-50',
                        sizes[selectSize],
                        error
                            ? 'border-danger'
                            : highlight
                              ? 'border-warning ring-2 ring-warning/20 focus:border-accent'
                              : 'border-line focus:border-accent',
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
}
