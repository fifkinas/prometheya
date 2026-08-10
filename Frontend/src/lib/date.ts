/**
 * Today's date as YYYY-MM-DD in the DEVICE's timezone.
 *
 * The factory's tablets and desktops run Europe/Kyiv, so the local date IS the
 * plant's date — mirroring `today_kyiv()` on the backend. The pattern this
 * replaces, `new Date().toISOString().split('T')[0]`, takes the UTC date:
 * between 00:00 and 03:00 Kyiv time that is still *yesterday*, so a shift
 * closed just after midnight carried the wrong `shift_date` and reports opened
 * on the wrong day (ledger A-26).
 */
export function todayLocalISO(): string {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
}
