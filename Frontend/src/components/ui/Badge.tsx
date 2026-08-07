import React from 'react';

export type BadgeTone = 'neutral' | 'accent' | 'success' | 'danger' | 'warning' | 'info';

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
    tone?: BadgeTone;
    size?: 'sm' | 'md';
}

// Кольорові стани подаємо напівпрозорою заливкою + насиченим текстом:
// суцільний фон на дрібному тексті погано читається в обох темах.
const tones: Record<BadgeTone, string> = {
    neutral: 'bg-surface-hover text-ink-muted border-line',
    accent: 'bg-accent/15 text-accent-text border-accent/30',
    success: 'bg-success/15 text-success border-success/30',
    danger: 'bg-danger/15 text-danger border-danger/30',
    warning: 'bg-warning/15 text-warning border-warning/30',
    info: 'bg-info/15 text-info border-info/30',
};

export const Badge: React.FC<BadgeProps> = ({
    tone = 'neutral',
    size = 'md',
    className = '',
    children,
    ...props
}) => (
    <span
        className={[
            'inline-flex items-center gap-1.5 rounded-full border font-bold uppercase tracking-wide whitespace-nowrap',
            size === 'sm' ? 'px-2 py-0.5 text-[10px]' : 'px-3 py-1 text-xs',
            tones[tone],
            className,
        ].join(' ')}
        {...props}
    >
        {children}
    </span>
);
