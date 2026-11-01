/**
 * The kiosk identity a PC page beats under, as a person reads it («СК-29»).
 *
 * The server keeps it on the page's line (`station_pages`, `kid`) and a move
 * or «Закріпити» from «Пристрої» goes only to a beat under the identity the
 * admin saw. The row on «Пристрої» and the corner of the PC's own screen
 * print the same words, so the admin compares the two before pressing.
 */

/** How many characters of the identity are printed: enough to tell PCs apart. */
export const KIOSK_ID_SHOWN = 6;

/** A cookie minted before the `tid` claim: its identity is a hash, not a code anybody reads. */
const LEGACY_PREFIX = 'legacy-';

/** The words for an identity; null when there is none (no kiosk cookie). */
export function kioskIdText(kioskId: string | null | undefined): string | null {
    if (!kioskId) return null;
    if (kioskId.startsWith(LEGACY_PREFIX)) return 'Пристрій: старий кук';
    return `Пристрій ${kioskId.slice(0, KIOSK_ID_SHOWN)}`;
}

/** The row's line on «Пристрої», which also names a page beating with no cookie. */
export function kioskIdLine(kioskId: string | null): string {
    return kioskIdText(kioskId) ?? 'Пристрій: без кука';
}
