import React from 'react';

import { useTheme, type ThemeChoice } from '@/theme/useTheme';

const OPTIONS: { value: ThemeChoice; label: string; icon: string }[] = [
    { value: 'light', label: 'Світла', icon: '☀' },
    { value: 'dark', label: 'Темна', icon: '☾' },
    { value: 'system', label: 'Як у системі', icon: '⌾' },
];

/**
 * A three-position theme switch, for the settings screen.
 *
 * Implemented as a radiogroup rather than a set of buttons: a screen reader
 * announces both the current choice and the number of options, and arrows switch.
 */
export const ThemeToggle: React.FC<{ className?: string }> = ({ className = '' }) => {
    const { choice, setTheme } = useTheme();

    return (
        <div
            role="radiogroup"
            aria-label="Тема оформлення"
            className={`inline-flex gap-1 rounded-md border border-line bg-surface p-1 ${className}`}
        >
            {OPTIONS.map((option) => {
                const selected = choice === option.value;
                return (
                    <button
                        key={option.value}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        onClick={() => setTheme(option.value)}
                        className={[
                            'flex items-center gap-2 rounded-sm px-4 py-2 text-sm font-semibold transition-colors',
                            selected
                                ? 'bg-accent text-on-accent'
                                : 'text-ink-muted hover:bg-surface-hover hover:text-ink',
                        ].join(' ')}
                    >
                        <span aria-hidden="true">{option.icon}</span>
                        {option.label}
                    </button>
                );
            })}
        </div>
    );
};

/** The compact variant -- a single button, for the tablet's header. */
export const ThemeToggleButton: React.FC<{ className?: string }> = ({ className = '' }) => {
    const { resolved, toggle } = useTheme();
    const goingTo = resolved === 'dark' ? 'світлу' : 'темну';

    return (
        <button
            type="button"
            onClick={toggle}
            aria-label={`Перемкнути на ${goingTo} тему`}
            title={`Перемкнути на ${goingTo} тему`}
            className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-lg text-ink-muted transition-colors hover:border-line-strong hover:text-ink ${className}`}
        >
            <span aria-hidden="true">{resolved === 'dark' ? '☀' : '☾'}</span>
        </button>
    );
};
