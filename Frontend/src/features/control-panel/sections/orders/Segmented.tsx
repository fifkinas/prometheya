import type { ReactNode } from 'react';

/**
 * One choice of several, drawn as one control («ЗВ-9», variant A of the head):
 * `aria-pressed` buttons in one frame, the chosen one tinted in the accent.
 * Not tabs: nothing here owns a tab panel, the same table below changes.
 */
export function Segmented<T extends string>({
    label,
    options,
    value,
    onChange,
    className = '',
}: {
    label: string;
    options: readonly { id: T; label: ReactNode; count?: number | undefined }[];
    value: T;
    onChange: (next: T) => void;
    className?: string;
}) {
    return (
        <div
            role="group"
            aria-label={label}
            className={`flex max-w-full flex-wrap items-center gap-0.5 rounded-md border border-line bg-surface p-1 ${className}`}
        >
            {options.map((option) => {
                const on = option.id === value;
                return (
                    <button
                        key={option.id}
                        type="button"
                        aria-pressed={on}
                        onClick={() => onChange(option.id)}
                        className={`inline-flex min-h-11 items-center gap-2 rounded-sm px-3 text-sm font-semibold whitespace-nowrap transition-colors duration-100 md:min-h-9 ${
                            on ? 'bg-accent/15 text-accent-text' : 'text-ink-muted hover:text-ink'
                        }`}
                    >
                        {option.label}
                        {option.count !== undefined && ' '}
                        {option.count !== undefined && (
                            <span className={`tabular-nums ${on ? '' : 'text-ink-subtle'}`}>
                                {option.count.toLocaleString('uk-UA')}
                            </span>
                        )}
                    </button>
                );
            })}
        </div>
    );
}
