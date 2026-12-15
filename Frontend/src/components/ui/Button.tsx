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
    // without separate dark: classes. «Р-27u» (P-196, the owner's pick «A»,
    // 11.12.2026): `secondary` and `outline` are one look, a tint of the
    // ink with no visible frame. The old outline (grey ink in a hairline
    // of 1,25 : 1) read as a disabled field beside the inputs. The tint
    // works on canvas, surface and raised in both themes; the transparent
    // border keeps every button exactly as wide as before. Text buttons
    // (`ghost`) take full ink: an action is not a caption on a tablet that
    // has no hover. Disabled: a fill fades to half, a text button drops to
    // subtle ink.
    const variants = {
        primary:
            'bg-accent text-on-accent hover:bg-accent-hover disabled:opacity-50 disabled:hover:bg-accent',
        success: 'bg-success text-on-status hover:opacity-90 disabled:opacity-50',
        danger: 'bg-danger-solid text-white hover:opacity-90 disabled:opacity-50',
        secondary:
            'bg-ink/8 text-ink border border-transparent hover:bg-ink/12 disabled:opacity-50 disabled:hover:bg-ink/8',
        outline:
            'bg-ink/8 text-ink border border-transparent hover:bg-ink/12 disabled:opacity-50 disabled:hover:bg-ink/8',
        ghost: 'bg-transparent text-ink hover:bg-ink/8 disabled:text-ink-subtle disabled:hover:bg-transparent',
    };

    // The height is a floor, not a box («Р-27v», 14.12.2026): under a fixed
    // `h-11` a label that wrapped on a phone ran out over both edges of the
    // fill. The one the owner photographed:
    // «Створити стіл і поставити сюди Tab 60 WiFi».
    // `h-fit` and not the default `auto`: an auto height would stretch every
    // button to the tallest neighbour in its row.
    const sizes = {
        // 36px is comfortable under a mouse and six short of what the
        // shop floor promises a finger, so `sm` is only small from `md`
        // up. Every phone-width management screen picks this up at once.
        sm: 'px-4 py-1.5 h-fit min-h-11 md:min-h-9 rounded-md',
        md: 'px-6 py-1.5 h-fit min-h-11 rounded-md',
        lg: 'px-8 py-2 h-fit min-h-14 rounded-lg w-full',
        // Kiosk buttons: a gloved finger has to hit them without aiming.
        xl: 'px-10 py-2 h-fit min-h-[72px] rounded-lg w-full',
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
                    {/* A row of its own, like the button. A plain span is
                        inline, and an icon inside it is a block svg (the
                        preflight), so a busy «Змінити фото» put its camera
                        above the words and grew over the hint below it
                        (15.12.2026). */}
                    <span className="inline-flex items-center gap-2">{children}</span>
                </>
            ) : (
                children
            )}
        </button>
    );
}
