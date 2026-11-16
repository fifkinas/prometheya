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
                ? // «Р-27i» m6: under a mouse the hover changes colour and nothing else.
                  'transition-colors duration-100 ease-swift hover:border-line-strong'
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
    // Two storeys below `sm`. An action is usually a pair of buttons — «Зберегти»
    // and «Скасувати» alone need ~220px, which a phone cannot spare beside a
    // title. Above `sm` this is the same single row it always was.
    <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="min-w-0">
            <h3 className="truncate text-base font-semibold tracking-tight text-ink">{title}</h3>
            {subtitle && <p className="mt-0.5 text-sm text-ink-muted">{subtitle}</p>}
        </div>
        {action && <div className="flex shrink-0 flex-wrap gap-2">{action}</div>}
    </div>
);
