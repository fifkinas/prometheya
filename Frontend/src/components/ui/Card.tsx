import React from 'react';

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
    /** raised — трохи світліша поверхня для вкладених карток. */
    surface?: 'base' | 'raised';
    padding?: 'none' | 'sm' | 'md' | 'lg';
    /** Підсвічувати рамку при наведенні (для клікабельних карток). */
    interactive?: boolean;
}

const paddings = {
    none: '',
    sm: 'p-4',
    md: 'p-5',
    lg: 'p-7',
};

export const Card: React.FC<CardProps> = ({
    surface = 'base',
    padding = 'md',
    interactive = false,
    className = '',
    children,
    ...props
}) => (
    <div
        className={[
            'rounded-3xl border border-line',
            surface === 'raised' ? 'bg-surface-raised' : 'bg-surface',
            paddings[padding],
            interactive ? 'transition-colors hover:border-line-strong hover:bg-surface-hover' : '',
            className,
        ]
            .filter(Boolean)
            .join(' ')}
        {...props}
    >
        {children}
    </div>
);

export const CardHeader: React.FC<{ title: React.ReactNode; subtitle?: React.ReactNode; action?: React.ReactNode }> = ({
    title,
    subtitle,
    action,
}) => (
    <div className="mb-4 flex items-start justify-between gap-4">
        <div className="min-w-0">
            <h3 className="truncate text-base font-black tracking-tight text-ink">{title}</h3>
            {subtitle && <p className="mt-0.5 text-sm text-ink-muted">{subtitle}</p>}
        </div>
        {action}
    </div>
);
