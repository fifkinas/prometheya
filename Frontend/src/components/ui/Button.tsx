import React from 'react';

import { Spinner } from './Feedback';

// ComponentPropsWithRef: since React 19 `ref` is a regular prop, so the
// forwardRef wrapper is gone and the ref rides in through {...props}.
export interface ButtonProps extends React.ComponentPropsWithRef<'button'> {
    variant?: 'primary' | 'secondary' | 'danger' | 'success' | 'outline' | 'ghost';
    size?: 'sm' | 'md' | 'lg' | 'xl' | 'icon';
    isLoading?: boolean;
}

export function Button({
    className = '',
    variant = 'primary',
    size = 'md',
    isLoading = false,
    disabled,
    children,
    ...props
}: ButtonProps) {
    // This used to say `focus:outline-none focus:ring-0` -- the primitive
    // extinguished the focus indicator on every button in the application,
    // which made keyboard navigation invisible. Removed; the visible focus
    // ring now comes from :focus-visible in index.css.
    const baseStyles =
        'inline-flex items-center justify-center gap-2 font-semibold transition-[background-color,border-color,color,transform,opacity,box-shadow] duration-200 ease-swift cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';

    // Colours go through semantic tokens, so both themes work
    // without separate dark: classes.
    const variants = {
        primary: 'bg-accent text-on-accent hover:bg-accent-hover active:scale-[0.98]',
        success: 'bg-success text-on-accent hover:opacity-90 active:scale-[0.98]',
        danger: 'bg-danger-solid text-white hover:opacity-90 active:scale-[0.98]',
        secondary:
            'bg-surface-hover text-ink border border-line hover:border-line-strong active:scale-[0.98]',
        outline:
            'bg-transparent text-ink-muted border border-line hover:border-line-strong hover:text-ink active:scale-[0.98]',
        ghost: 'bg-transparent text-ink-muted hover:text-ink hover:bg-surface-hover active:scale-[0.98]',
    };

    const sizes = {
        // 36px is comfortable under a mouse and six short of what the
        // shop floor promises a finger, so `sm` is only small from `md`
        // up. Every phone-width management screen picks this up at once.
        sm: 'px-4 h-11 md:h-9 text-sm rounded-md',
        md: 'px-6 h-11 text-sm rounded-md',
        lg: 'px-8 h-14 text-base rounded-lg w-full',
        // Kiosk buttons: a gloved finger has to hit them without aiming.
        xl: 'px-10 h-[72px] text-lg rounded-lg w-full',
        icon: 'w-11 h-11 rounded-full text-lg',
    };

    return (
        <button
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
}
