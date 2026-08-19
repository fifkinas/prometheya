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
    return toLocalISO(new Date());
}

/**
 * The date `days` days before today, same timezone reasoning as above.
 *
 * Written through Date arithmetic rather than by subtracting from the string:
 * month ends and the DST changeover are exactly the days a period picker is
 * used on, and `setDate(n - days)` is the only form that survives both.
 */
export function daysAgoLocalISO(days: number): string {
    const day = new Date();
    day.setDate(day.getDate() - days);
    return toLocalISO(day);
}

function toLocalISO(day: Date): string {
    const y = day.getFullYear();
    const m = String(day.getMonth() + 1).padStart(2, '0');
    const d = String(day.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
}
