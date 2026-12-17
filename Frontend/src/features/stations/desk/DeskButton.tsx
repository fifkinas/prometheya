import { forwardRef, type ButtonHTMLAttributes } from 'react';

/**
 * «Р-27w-1» (P-217 W3): the desk's one button, in the four looks of the
 * pictures. `go` is the single filled press of a screen (the print, the
 * next step), `bad` the defect's red; `quiet` and `off` are never filled,
 * so a screen never offers two presses of the same weight.
 *
 * `main` is the 64 px action of the bottom row; `small` the 48 px press of a
 * header or a list's head.
 */
export type DeskTone = 'quiet' | 'go' | 'bad' | 'off';
export type DeskSize = 'main' | 'small';

interface DeskButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
    tone?: DeskTone;
    size?: DeskSize;
    isLoading?: boolean;
}

const BASE =
    'inline-flex shrink-0 items-center justify-center rounded-xl whitespace-nowrap transition-colors active:scale-[0.98] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-not-allowed';

const SIZES: Record<DeskSize, string> = {
    main: 'min-h-dk-action px-[3.66vmin]',
    small: 'min-h-dk-target px-[3vmin] text-dk-body font-semibold',
};

const TONES: Record<DeskTone, Record<DeskSize, string>> = {
    quiet: {
        main: 'bg-surface-hover text-dk-label font-semibold text-ink hover:bg-surface-raised',
        small: 'bg-surface-hover text-ink hover:bg-surface-raised',
    },
    go: {
        main: 'flex-1 bg-st-accent text-dk-head font-bold text-on-st-accent',
        small: 'bg-st-accent text-on-st-accent',
    },
    bad: {
        main: 'flex-1 bg-danger-solid text-dk-head font-bold text-white',
        small: 'bg-danger-solid text-white',
    },
    off: {
        main: 'flex-1 bg-surface text-dk-head font-semibold text-ink-muted',
        small: 'bg-surface text-ink-muted',
    },
};

export const DeskButton = forwardRef<HTMLButtonElement, DeskButtonProps>(function DeskButton(
    {
        tone = 'quiet',
        size = 'main',
        isLoading = false,
        className = '',
        disabled,
        type = 'button',
        ...rest
    },
    ref,
) {
    return (
        <button
            ref={ref}
            type={type}
            disabled={disabled === true || isLoading}
            aria-busy={isLoading || undefined}
            data-filled={tone === 'go' || tone === 'bad' ? '' : undefined}
            className={`${BASE} ${SIZES[size]} ${TONES[tone][size]} ${className}`}
            {...rest}
        />
    );
});
