import { forwardRef, type ButtonHTMLAttributes } from 'react';

import { useScanFlash } from './scanFlashCue';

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
export type StationButtonTone = 'danger' | 'success' | 'outline' | 'primary';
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
    success: 'bg-success text-on-status',
    // «Р-27»: the print button once the card is ticked, S2's orange.
    primary: 'border-2 border-st-accent bg-st-accent text-on-st-accent',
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

interface DefectButtonProps {
    /** «Брак» is open and the next scan names the pack («КЯ-1»): the button is red. */
    armed: boolean;
    onClick: () => void;
}

/**
 * «Брак», the first button of every station's action row («Р-27», pass 1;
 * concept B's big button on the approved picture S2). Outlined at rest and
 * red while armed, with the order of the two steps under the word — press,
 * then scan — so the rule of «КЯ-1» is read where it is obeyed.
 *
 * The press also takes down a refusal still on the glass (`ScanFlash`): the
 * person has seen it and is acting on it.
 */
export function DefectButton({ armed, onClick }: DefectButtonProps) {
    const flash = useScanFlash();
    return (
        <button
            type="button"
            aria-label="Брак"
            data-armed={armed}
            onClick={() => {
                flash(null);
                onClick();
            }}
            className={`flex min-h-st-action min-w-[22vmin] shrink-0 flex-col items-start justify-center rounded-md border-2 px-[3vmin] text-left text-st-header leading-tight font-bold transition-colors active:scale-[0.98] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${
                armed
                    ? 'border-danger-solid bg-danger-solid text-white'
                    : 'border-line-strong bg-surface text-ink hover:bg-surface-hover'
            }`}
        >
            Брак
            <span
                aria-hidden="true"
                className={`mt-[0.2em] text-st-body font-medium ${armed ? 'text-white' : 'text-ink-muted'}`}
            >
                спершу натисніть, потім скануйте
            </span>
        </button>
    );
}
