import { AlertTriangle } from 'lucide-react';

interface FitWarningProps {
    /** The server's one sentence («НЛ-3a»); nothing is drawn without it. */
    text: string | null | undefined;
    /** The station's type scale on the wall screen; the panel's own elsewhere. */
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
 */
export default function FitWarning({ text, size = 'panel', className = '' }: FitWarningProps) {
    if (!text) return null;
    const station = size === 'station';
    return (
        <div
            role="note"
            data-testid="fit-warning"
            className={`flex items-start gap-2 rounded-md border-l-4 border-warning bg-surface-raised px-3 py-2 text-ink ${
                station ? 'text-st-body' : 'text-sm'
            } ${className}`}
        >
            <AlertTriangle
                aria-hidden="true"
                className={`mt-0.5 shrink-0 text-warning ${station ? 'h-6 w-6' : 'h-4 w-4'}`}
            />
            <p className="min-w-0 break-words">
                <span className="font-semibold">Увага. </span>
                {text}
            </p>
        </div>
    );
}
