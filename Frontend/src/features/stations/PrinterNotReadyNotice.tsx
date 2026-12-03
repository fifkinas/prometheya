import type { TablePrinter } from '@/api/production.api';

/**
 * Why the table's printer will not print, whole, in the station body («ПГ-1»,
 * P-168 D2).
 *
 * On 26.11.2026 the a1_1 tablet cut this sentence half-way through its
 * repair: it stood at the foot of a scroll box and the repair was the part
 * that gave way. Here it is its own block that never shrinks:
 * it wraps, it has no line clamp and no fixed height, and it stays for as
 * long as the server says the printer is not ready — a state, not a toast.
 * The print button beside it stays pressable, so the first press after the
 * repair prints.
 *
 * Over an open confirm card («Р-27t», P-178 D2; `st-short`) it folds to the
 * server's one line, `folded` — the cause and the repair — because the
 * three-line block took the card's check rows off the pilot tablet
 * (02.12.2026). The header's strip carries that line, in the height it keeps
 * anyway, and this block then leaves: the errand is said once. While the strip
 * holds something else (a badge, the sticker's word) the line stands here
 * instead, so it is never off the screen. A server without `folded` keeps the
 * long sentence.
 *
 * Nothing is drawn for a printer that is ready or that sent no sentence.
 */
export default function PrinterNotReadyNotice({ printer }: { printer: TablePrinter | null }) {
    if (!printer || printer.state === 'ok' || !printer.detail) return null;
    return (
        <section
            role="status"
            aria-label="Принтер столу не друкує"
            data-testid="printer-not-ready"
            className={`flex shrink-0 flex-col rounded-lg border-2 border-warning bg-surface px-[2.5vmin] py-[1.5vmin] ${
                printer.folded
                    ? 'st-short:py-[0.5vmin] st-short:group-has-data-[printer-folded]/station:hidden'
                    : ''
            }`}
        >
            <p
                className={`break-words text-st-body font-semibold text-ink ${
                    printer.folded ? 'st-short:hidden' : ''
                }`}
            >
                {printer.detail}
            </p>
            {printer.folded && (
                <p className="hidden break-words text-st-body font-semibold text-ink st-short:block">
                    {printer.folded}
                </p>
            )}
        </section>
    );
}
