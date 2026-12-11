import { Moon, Sun } from 'lucide-react';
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
                                ? 'bg-accent/10 text-accent-text ring-1 ring-accent ring-inset'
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

/**
 * The compact variant -- a single button, for the tablet's header.
 *
 * `labelled` turns the same button into a menu row: glyph on the left, the
 * sentence spelled out beside it. A bare moon among «Мій профіль» and «Вийти»
 * is a rebus, and a second control carrying the words would be two tab stops
 * for one action.
 */
export const ThemeToggleButton: React.FC<{ className?: string; labelled?: boolean }> = ({
    className = '',
    labelled = false,
}) => {
    const { resolved, toggle } = useTheme();
    const goingTo = resolved === 'dark' ? 'світлу' : 'темну';
    // 11.12.2026: «Перемкнути на темну тему» wrapped onto two centred lines in
    // the 240 px user menu; «Увімкнути» is shorter and says the same act.
    const sentence = `Увімкнути ${goingTo} тему`;
    const shape = labelled
        ? 'flex min-h-11 w-full items-center gap-3 rounded-md px-3 text-left text-sm font-semibold text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink'
        : 'flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-lg text-ink-muted transition-colors hover:border-line-strong hover:text-ink';

    return (
        <button
            type="button"
            onClick={toggle}
            aria-label={sentence}
            title={sentence}
            className={`${shape} ${className}`}
        >
            {labelled ? (
                // The same 20 px line icons as the menu rows around it.
                resolved === 'dark' ? (
                    <Sun size={20} aria-hidden="true" className="shrink-0" />
                ) : (
                    <Moon size={20} aria-hidden="true" className="shrink-0" />
                )
            ) : (
                <span aria-hidden="true">{resolved === 'dark' ? '☀' : '☾'}</span>
            )}
            {labelled && <span aria-hidden="true">{sentence}</span>}
        </button>
    );
};
