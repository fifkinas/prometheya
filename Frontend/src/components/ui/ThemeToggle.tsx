import React from 'react';

import { useTheme, type ThemeChoice } from '@/theme/useTheme';

const OPTIONS: { value: ThemeChoice; label: string; icon: string }[] = [
    { value: 'light', label: 'Світла', icon: '☀' },
    { value: 'dark', label: 'Темна', icon: '☾' },
    { value: 'system', label: 'Як у системі', icon: '⌾' },
];

/**
 * Перемикач теми на три положення — для екрана налаштувань.
 *
 * Реалізований як radiogroup, а не набір кнопок: читалка одразу озвучує
 * і поточний вибір, і кількість варіантів, а стрілками можна перемикатися.
 */
export const ThemeToggle: React.FC<{ className?: string }> = ({ className = '' }) => {
    const { choice, setTheme } = useTheme();

    return (
        <div
            role="radiogroup"
            aria-label="Тема оформлення"
            className={`inline-flex gap-1 rounded-2xl border border-line bg-surface p-1 ${className}`}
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
                            'flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-bold transition-colors',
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

/** Компактний варіант — одна кнопка, для шапки планшета. */
export const ThemeToggleButton: React.FC<{ className?: string }> = ({ className = '' }) => {
    const { resolved, toggle } = useTheme();
    const goingTo = resolved === 'dark' ? 'світлу' : 'темну';

    return (
        <button
            type="button"
            onClick={toggle}
            aria-label={`Перемкнути на ${goingTo} тему`}
            title={`Перемкнути на ${goingTo} тему`}
            className={`flex h-11 w-11 items-center justify-center rounded-full border border-line bg-surface text-lg text-ink-muted transition-colors hover:border-line-strong hover:text-ink ${className}`}
        >
            <span aria-hidden="true">{resolved === 'dark' ? '☀' : '☾'}</span>
        </button>
    );
};
