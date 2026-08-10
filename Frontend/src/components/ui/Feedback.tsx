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

export const FullScreenLoader: React.FC<{ label?: string }> = ({ label = 'Завантаження...' }) => (
    <div className="flex min-h-screen flex-col items-center justify-center gap-5 bg-canvas">
        <Spinner size="lg" label={label} />
        <p className="text-sm font-semibold uppercase tracking-widest text-ink-muted">{label}</p>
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
                className={`block animate-pulse rounded-lg bg-surface-hover ${className || 'h-4 w-full'}`}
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
    <div className="flex flex-col items-center justify-center gap-3 rounded-3xl border border-dashed border-line px-6 py-12 text-center">
        {icon && (
            <span aria-hidden="true" className="text-4xl opacity-60">
                {icon}
            </span>
        )}
        <h3 className="text-base font-black tracking-tight text-ink">{title}</h3>
        {description && (
            <p className="max-w-sm text-sm leading-relaxed text-ink-muted">{description}</p>
        )}
        {action && <div className="mt-2">{action}</div>}
    </div>
);
