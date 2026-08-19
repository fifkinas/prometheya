import React from 'react';

/* Small state components: loading, empty, skeleton.
   Each screen used to draw its own -- mostly a spinning emoji and the
   text "Завантаження..." at a different size every time. */

export interface SpinnerProps {
    size?: 'sm' | 'md' | 'lg';
    label?: string;
    className?: string;
}

const spinnerSizes = {
    sm: 'h-4 w-4 border-2',
    md: 'h-6 w-6 border-2',
    lg: 'h-10 w-10 border-[3px]',
};

export const Spinner: React.FC<SpinnerProps> = ({
    size = 'md',
    label = 'Завантаження',
    className = '',
}) => (
    <span
        role="status"
        aria-live="polite"
        className={`inline-flex items-center gap-3 ${className}`}
    >
        <span
            aria-hidden="true"
            className={`animate-spin rounded-full border-line border-t-accent ${spinnerSizes[size]}`}
        />
        <span className="sr-only">{label}</span>
    </span>
);

export const FullScreenLoader: React.FC<{ label?: string }> = ({ label = 'Завантаження…' }) => (
    <div className="flex min-h-screen flex-col items-center justify-center gap-5 bg-canvas">
        <Spinner size="lg" label={label} />
        <p className="overline">{label}</p>
    </div>
);

export interface BlockingOverlayProps {
    /** What the application is busy doing, in one line. */
    label: string;
    /** Optional second line: why the wait is happening at all. */
    hint?: string;
}

/**
 * A curtain over the whole screen for the seconds when the application sits
 * between two valid states and a click would land nowhere useful.
 *
 * Built for changing your own role: the server swaps the session cookie inside
 * that response, so every cached query belongs to the previous session and has
 * to be dropped and asked again. Until this existed the panels simply emptied
 * while the old cookie was being refused, which reads as the system breaking
 * rather than as work in progress (owner report, 19.08.2026).
 *
 * Stacked above the modal layer deliberately: it is normally raised from inside
 * a dialog, and a curtain the dialog covers explains nothing.
 */
export const BlockingOverlay: React.FC<BlockingOverlayProps> = ({ label, hint }) => (
    <div
        role="alertdialog"
        aria-modal="true"
        aria-label={label}
        className="fixed inset-0 z-[1000001] flex items-center justify-center bg-[var(--p-overlay)] px-6"
    >
        <div className="flex flex-col items-center gap-4 rounded-lg border border-line bg-surface px-8 py-7 text-center">
            {/* Decorative here, unlike everywhere else Spinner is used: the
                overlay already carries `label` as its accessible name and shows
                it below, so the spinner's own sr-only copy would read the same
                sentence to a screen reader a second time. */}
            <span aria-hidden="true">
                <Spinner size="lg" label={label} />
            </span>
            <p className="text-base font-semibold tracking-tight text-ink">{label}</p>
            {hint && <p className="max-w-xs text-sm leading-relaxed text-ink-muted">{hint}</p>}
        </div>
    </div>
);

export interface SkeletonProps {
    className?: string;
    /** How many placeholder rows to draw. */
    lines?: number;
}

export const Skeleton: React.FC<SkeletonProps> = ({ className = '', lines = 1 }) => (
    <span aria-hidden="true" className="block space-y-2">
        {Array.from({ length: lines }).map((_, i) => (
            <span
                key={i}
                className={`block animate-pulse rounded-md bg-surface-hover ${className || 'h-4 w-full'}`}
            />
        ))}
    </span>
);

export interface EmptyStateProps {
    icon?: React.ReactNode;
    title: string;
    description?: React.ReactNode;
    action?: React.ReactNode;
}

export const EmptyState: React.FC<EmptyStateProps> = ({ icon, title, description, action }) => (
    <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-line px-6 py-12 text-center">
        {icon && (
            <span aria-hidden="true" className="text-4xl opacity-60">
                {icon}
            </span>
        )}
        <h3 className="text-base font-semibold tracking-tight text-ink">{title}</h3>
        {description && (
            <p className="max-w-sm text-sm leading-relaxed text-ink-muted">{description}</p>
        )}
        {action && <div className="mt-2">{action}</div>}
    </div>
);
