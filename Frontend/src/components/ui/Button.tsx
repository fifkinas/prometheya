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
    // ring now comes from :focus-visible in index.css. The press is not here
    // («Р-27i» m6): index.css presses every touch target under a finger, and
    // under a mouse a button changes colour and nothing else. `scale` stays
    // in the transition so the release eases back.
    const baseStyles =
        'inline-flex items-center justify-center gap-2 font-semibold transition-[background-color,border-color,color,scale,opacity,box-shadow] duration-200 ease-swift cursor-pointer disabled:cursor-not-allowed';

    // Colours go through semantic tokens, so both themes work
    // without separate dark: classes. Disabled («Р-27f»): a fill fades to
    // half, an unfilled button drops its surface and keeps muted ink, so
    // the label still reads (6:1 and better) instead of fading to a ghost.
    const variants = {
        primary:
            'bg-accent text-on-accent hover:bg-accent-hover disabled:opacity-50 disabled:hover:bg-accent',
        success: 'bg-success text-on-status hover:opacity-90 disabled:opacity-50',
        danger: 'bg-danger-solid text-white hover:opacity-90 disabled:opacity-50',
        secondary:
            'bg-surface-hover text-ink border border-line hover:border-line-strong disabled:bg-transparent disabled:text-ink-muted disabled:hover:border-line',
        outline:
            'bg-transparent text-ink-muted border border-line hover:border-line-strong hover:text-ink disabled:text-ink-subtle disabled:hover:border-line disabled:hover:text-ink-subtle',
        ghost: 'bg-transparent text-ink-muted hover:text-ink hover:bg-surface-hover disabled:text-ink-subtle disabled:hover:bg-transparent disabled:hover:text-ink-subtle',
    };

    const sizes = {
        // 36px is comfortable under a mouse and six short of what the
        // shop floor promises a finger, so `sm` is only small from `md`
        // up. Every phone-width management screen picks this up at once.
        sm: 'px-4 h-11 md:h-9 rounded-md',
        md: 'px-6 h-11 rounded-md',
        lg: 'px-8 h-14 rounded-lg w-full',
        // Kiosk buttons: a gloved finger has to hit them without aiming.
        xl: 'px-10 h-[72px] rounded-lg w-full',
        icon: 'w-11 h-11 rounded-full',
    };

    // «Р-27f»: white on the orange is 3.35 : 1, so a primary label is never
    // under 16 px (600 comes from the base). The other variants keep 14 px.
    const textSizes = {
        sm: variant === 'primary' ? 'text-base' : 'text-sm',
        md: variant === 'primary' ? 'text-base' : 'text-sm',
        lg: 'text-base',
        xl: 'text-lg',
        icon: 'text-lg',
    };

    return (
        <button
            disabled={disabled || isLoading}
            aria-busy={isLoading || undefined}
            className={`${baseStyles} ${variants[variant]} ${sizes[size]} ${textSizes[size]} ${className}`}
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
