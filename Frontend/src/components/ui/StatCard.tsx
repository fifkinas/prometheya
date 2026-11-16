import type { ReactNode } from 'react';

import { Card } from './Card';
import { RollingFigure } from './RollingFigure';

export interface StatCardProps {
    label: string; // sentence case; .overline uppercases
    value: number | string; // a number rolls its changed digits; a string renders as-is
    hint?: ReactNode; // plain text, or a trend Badge (worker cabinet)
    live?: boolean;
    tone?: 'default' | 'success' | 'danger';
    icon?: ReactNode; // 16px lucide, optional
    /** lg — the worker cabinet's hero stat. */
    size?: 'md' | 'lg';
    /**
     * Makes the card an action: it renders a real <button>, not a <div> with a
     * handler, so it is reachable by Tab and announced as pressable. Used by
     * «На зміні» / «Відсутні», which filter the roster to the people behind
     * the number — a figure nobody could open was the original complaint.
     */
    onClick?: () => void;
    /** What the button does, when the label alone does not say it. */
    ariaLabel?: string;
}

const toneClass = {
    default: 'text-ink',
    success: 'text-success',
    danger: 'text-danger',
} as const;

export function StatCard({
    label,
    value,
    hint,
    live = false,
    tone = 'default',
    icon,
    size = 'md',
    onClick,
    ariaLabel,
}: StatCardProps) {
    const body = (
        <>
            <div className="flex items-center justify-between gap-2">
                <span className="overline">{label}</span>
                {live && (
                    <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-success" />
                )}
                {icon}
            </div>
            <span
                className={`${size === 'lg' ? 'text-5xl' : 'text-3xl'} font-semibold tracking-tight tnum ${toneClass[tone]}`}
            >
                {/* «Р-27i» i-3: a figure that changed on screen rolls its digits
                    (320 ms) — it no longer counts up for 600 ms, and a figure
                    that arrives after «…» stands at its value at once. */}
                {typeof value === 'number' ? <RollingFigure value={value} /> : value}
            </span>
            {hint && <span className="text-sm text-ink-muted">{hint}</span>}
        </>
    );

    if (!onClick) {
        return (
            <Card padding="md" className="flex flex-col gap-1">
                {body}
            </Card>
        );
    }

    // The Card treatment on a real <button>, the same pattern the roster's
    // worker cards use. Not <Card onClick>: a div with a handler is invisible
    // to the keyboard and silent to a screen reader.
    return (
        <button
            type="button"
            onClick={onClick}
            aria-label={ariaLabel}
            className="flex cursor-pointer flex-col gap-1 rounded-lg border border-line bg-surface p-5 text-left transition-colors duration-100 ease-swift hover:border-line-strong focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
            {body}
        </button>
    );
}
