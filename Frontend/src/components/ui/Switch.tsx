import React, { useId } from 'react';

export interface SwitchProps {
    checked: boolean;
    onChange: (checked: boolean) => void;
    label?: React.ReactNode;
    description?: React.ReactNode;
    disabled?: boolean;
    className?: string;
}

/**
 * Toggle switch.
 *
 * Built on a real <input type="checkbox"> rather than a <div> with onClick:
 * that way it works from the keyboard immediately (Tab + Space), is announced by
 * screen readers, and takes part in a form.
 */
export const Switch: React.FC<SwitchProps> = ({
    checked,
    onChange,
    label,
    description,
    disabled = false,
    className = '',
}) => {
    const id = useId();
    const descId = `${id}-desc`;

    return (
        <label
            htmlFor={id}
            className={`flex cursor-pointer items-center justify-between gap-4 ${disabled ? 'cursor-not-allowed opacity-50' : ''} ${className}`}
        >
            {(label || description) && (
                <span className="min-w-0">
                    {label && <span className="block text-sm font-semibold text-ink">{label}</span>}
                    {description && (
                        <span id={descId} className="mt-0.5 block text-xs text-ink-muted">
                            {description}
                        </span>
                    )}
                </span>
            )}

            <span className="relative inline-flex shrink-0">
                <input
                    id={id}
                    type="checkbox"
                    role="switch"
                    checked={checked}
                    disabled={disabled}
                    aria-describedby={description ? descId : undefined}
                    onChange={(e) => onChange(e.target.checked)}
                    className="peer sr-only"
                />
                <span
                    aria-hidden="true"
                    className="block h-7 w-12 rounded-full bg-surface-hover transition-colors peer-checked:bg-accent peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent"
                />
                <span
                    aria-hidden="true"
                    className="pointer-events-none absolute left-1 top-1 h-5 w-5 rounded-full bg-ink shadow transition-transform peer-checked:translate-x-5 peer-checked:bg-on-accent"
                />
            </span>
        </label>
    );
};
