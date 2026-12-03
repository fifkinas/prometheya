import { AlertTriangle } from 'lucide-react';

import { stationFitSentence } from './fitWarningText';

interface FitWarningProps {
    /** The server's one sentence («НЛ-3a»); nothing is drawn without it. */
    text: string | null | undefined;
    /** The station's short line on the wall screen; the panel's full sentence elsewhere. */
    size?: 'panel' | 'station';
    className?: string;
}

/**
 * «Увага» above a print button when the name may not fit the roll («НЛ-3a»).
 *
 * The sentence is the server's (`label_render.FIT_WARNING`) — the estimate of
 * the printer's resident face is made there once, for every screen that
 * offers the print. It warns and never holds: the button beside it still
 * prints. The word «Увага» and the triangle carry it, the yellow edge only
 * repeats them, so it never speaks by colour alone.
 *
 * On the station it is one short line without the repair advice, clamped to
 * two lines. Neither it nor the confirm card's check rows above it give way on
 * a short screen («Р-27t»; `RunConfirmCard` names what does).
 */
export default function FitWarning({ text, size = 'panel', className = '' }: FitWarningProps) {
    if (!text) return null;
    if (size === 'station') {
        return (
            <div
                role="note"
                data-testid="fit-warning"
                className={`flex min-h-0 items-center gap-2 overflow-hidden rounded-md border-l-4 border-warning bg-surface-raised px-3 py-[0.6vmin] text-st-body text-ink ${className}`}
            >
                <AlertTriangle aria-hidden="true" className="h-6 w-6 shrink-0 text-warning" />
                <p className="line-clamp-2 min-w-0 font-semibold break-words">
                    {stationFitSentence(text)}
                </p>
            </div>
        );
    }
    return (
        <div
            role="note"
            data-testid="fit-warning"
            className={`flex items-start gap-2 rounded-md border-l-4 border-warning bg-surface-raised px-3 py-2 text-sm text-ink ${className}`}
        >
            <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
            <p className="min-w-0 break-words">
                <span className="font-semibold">Увага. </span>
                {text}
            </p>
        </div>
    );
}
