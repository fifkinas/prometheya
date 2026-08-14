import React from 'react';

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
    /** raised -- a slightly lighter surface for nested cards. */
    surface?: 'base' | 'raised';
    padding?: 'none' | 'sm' | 'md' | 'lg';
    /** Highlight the border on hover (for clickable cards). */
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
            'rounded-lg border border-line',
            surface === 'raised' ? 'bg-surface-raised' : 'bg-surface',
            paddings[padding],
            interactive
                ? 'transition-[border-color,transform,box-shadow] duration-100 ease-swift hover:border-line-strong hover:-translate-y-px hover:shadow-2'
                : '',
            className,
        ]
            .filter(Boolean)
            .join(' ')}
        {...props}
    >
        {children}
    </div>
);

export const CardHeader: React.FC<{
    title: React.ReactNode;
    subtitle?: React.ReactNode;
    action?: React.ReactNode;
}> = ({ title, subtitle, action }) => (
    <div className="mb-4 flex items-start justify-between gap-4">
        <div className="min-w-0">
            <h3 className="truncate text-base font-semibold tracking-tight text-ink">{title}</h3>
            {subtitle && <p className="mt-0.5 text-sm text-ink-muted">{subtitle}</p>}
        </div>
        {action}
    </div>
);
