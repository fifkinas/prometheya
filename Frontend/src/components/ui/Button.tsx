import React from 'react';

import { Spinner } from './Feedback';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
    variant?: 'primary' | 'secondary' | 'danger' | 'success' | 'outline' | 'ghost';
    size?: 'sm' | 'md' | 'lg' | 'xl' | 'icon';
    isLoading?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
    (
        {
            className = '',
            variant = 'primary',
            size = 'md',
            isLoading = false,
            disabled,
            children,
            ...props
        },
        ref,
    ) => {
        // This used to say `focus:outline-none focus:ring-0` -- the primitive
        // extinguished the focus indicator on every button in the application,
        // which made keyboard navigation invisible. Removed; the visible focus
        // ring now comes from :focus-visible in index.css.
        const baseStyles =
            'inline-flex items-center justify-center gap-2 font-black uppercase tracking-wider transition-all duration-200 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';

        // Colours go through semantic tokens, so both themes work
        // without separate dark: classes.
        const variants = {
            primary: 'bg-accent text-on-accent hover:bg-accent-hover active:scale-[0.98]',
            success: 'bg-success text-on-accent hover:opacity-90 active:scale-[0.98]',
            danger: 'bg-danger-solid text-white hover:opacity-90 active:scale-[0.98]',
            secondary:
                'bg-surface-hover text-ink border border-line hover:border-line-strong active:scale-[0.98]',
            outline:
                'bg-transparent text-ink-muted border border-line hover:border-accent hover:text-accent-text active:scale-[0.98]',
            ghost: 'bg-transparent text-ink-muted hover:text-ink hover:bg-surface-hover active:scale-[0.98]',
        };

        const sizes = {
            sm: 'px-4 h-9 text-sm rounded-xl',
            md: 'px-6 h-11 text-base rounded-2xl',
            lg: 'px-8 h-14 text-lg rounded-[20px] w-full',
            // Kiosk buttons: a gloved finger has to hit them without aiming.
            xl: 'px-10 h-[72px] text-xl rounded-[24px] w-full',
            icon: 'w-11 h-11 rounded-full text-xl',
        };

        return (
            <button
                ref={ref}
                disabled={disabled || isLoading}
                aria-busy={isLoading || undefined}
                className={`${baseStyles} ${variants[variant]} ${sizes[size]} ${className}`}
                {...props}
            >
                {isLoading ? (
                    <>
                        <Spinner size="sm" label="Виконується" />
                        <span>{children}</span>
                    </>
                ) : (
                    children
                )}
            </button>
        );
    },
);

Button.displayName = 'Button';
