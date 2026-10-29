import { forwardRef, type ButtonHTMLAttributes } from 'react';

/**
 * The station's buttons («СК-17»): one family, three tones, two sizes, on the
 * kiosk scale.
 *
 * Solid fill is kept for the two verdicts, «Брак» and «Готово», because at
 * the bench they are told apart by colour before the word is read; everything
 * else — print, reprint, the pick lists, the header — is an outline, so the
 * two filled buttons are the two that cannot be pressed by accident without
 * being seen. No icons: every label already says what the press does.
 *
 * `action` is the actions row's height, `--spacing-st-action` (64–128 px by
 * the screen's short side), the same for every button in the row so a glove
 * meets one edge. `header` is the 44 px of the header line.
 */
export type StationButtonTone = 'danger' | 'success' | 'outline';
export type StationButtonSize = 'action' | 'header';

interface StationButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
    tone?: StationButtonTone;
    size?: StationButtonSize;
    /** The press is on its way: the button holds its label and refuses a second press. */
    isLoading?: boolean;
}

const BASE =
    'inline-flex shrink-0 items-center justify-center rounded-md font-semibold transition-colors active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent';

const SIZES: Record<StationButtonSize, string> = {
    action: 'min-h-st-action px-[3vmin] text-st-header',
    header: 'min-h-11 px-3 text-st-body',
};

// The red carries white text: --color-danger-solid exists for exactly that
// pairing (index.css), where --color-danger is tuned for red text.
const TONES: Record<StationButtonTone, string> = {
    danger: 'bg-danger-solid text-white',
    success: 'bg-success text-on-accent',
    outline:
        'border-2 border-line-strong bg-transparent text-ink hover:bg-surface-hover aria-pressed:border-accent aria-pressed:bg-accent/10',
};

export const StationButton = forwardRef<HTMLButtonElement, StationButtonProps>(
    function StationButton(
        {
            tone = 'outline',
            size = 'action',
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
                className={`${BASE} ${SIZES[size]} ${TONES[tone]} ${className}`}
                {...rest}
            />
        );
    },
);
